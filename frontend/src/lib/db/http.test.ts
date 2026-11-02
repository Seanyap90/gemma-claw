/* HttpStore (P3-3 store cutover, NITRO-CKO-BACKLOG.md). Mocks fetch the same
   way lib/cko/client.test.ts does, and separately runs the shared Repo
   behavior suite (db.test.ts's fixtures) against a mocked HttpStore to prove
   Repo needs no call-site changes -- the acceptance test the design proposal
   is built against. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Repo, COLLECTIONS } from "./index";
import { httpStore } from "./http";
import { memoryStore } from "./memory";
import { clearCkoConfig } from "../cko/config";
import type { ChatTurn, Flashcard, Note } from "../types";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function jsonResponseWithEtag(body: unknown, etag: string, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ETag: etag },
  });
}

const localStorageBacking = new Map<string, string>();
const localStorageStub = {
  getItem: (k: string) => localStorageBacking.get(k) ?? null,
  setItem: (k: string, v: string) => void localStorageBacking.set(k, v),
  removeItem: (k: string) => void localStorageBacking.delete(k),
};

beforeEach(() => {
  localStorageBacking.clear();
  vi.stubGlobal("localStorage", localStorageStub);
});

afterEach(() => {
  clearCkoConfig();
  vi.unstubAllGlobals();
});

function makeNote(overrides: Partial<Note> = {}): Note {
  const now = Date.now();
  return {
    id: overrides.id ?? "note-1",
    title: "Photosynthesis",
    sourceKind: "text",
    sourceText: "Photosynthesis converts light energy into chemical energy.",
    blocks: [],
    createdAt: now,
    updatedAt: now,
    lastOpenedAt: now,
    ...overrides,
  };
}

function makeCard(overrides: Partial<Flashcard> = {}): Flashcard {
  return {
    id: overrides.id ?? "card-1",
    noteId: overrides.noteId ?? "note-1",
    front: "What is photosynthesis?",
    back: "The process by which plants convert light into chemical energy.",
    topic: "biology",
    due: Date.now(),
    stability: 0,
    difficulty: 0,
    reps: 0,
    lapses: 0,
    state: "new",
    ...overrides,
  };
}

function makeChatTurn(overrides: Partial<ChatTurn> = {}): ChatTurn {
  return {
    id: overrides.id ?? "chat-1",
    noteId: overrides.noteId ?? "note-1",
    role: "user",
    content: "Explain photosynthesis simply.",
    at: Date.now(),
    ...overrides,
  };
}

describe("httpStore -- route mapping", () => {
  it("get() fetches GET /artifacts/notes/{id}", async () => {
    const note = makeNote();
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(note));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    const got = await store.get<Note>(COLLECTIONS.notes, "note-1");

    expect(got).toEqual(note);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/artifacts/notes/note-1");
    expect(init.method ?? "GET").toBe("GET");
  });

  it("get() resolves to undefined on a 404, not a thrown error", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ error: "not found" }, 404));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    await expect(store.get<Note>(COLLECTIONS.notes, "missing")).resolves.toBeUndefined();
  });

  it("get() propagates a non-404 failure (§7.4: an outage must not read as empty)", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ error: "boom" }, 500));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    await expect(store.get<Note>(COLLECTIONS.notes, "note-1")).rejects.toThrow();
  });

  it("get() propagates a network failure the same way", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new TypeError("network down"));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    await expect(store.get<Note>(COLLECTIONS.notes, "note-1")).rejects.toThrow();
  });

  describe("P3-3b's client half -- If-Match on note writes", () => {
    it("a put() with no prior get() sends no If-Match (new-note insert)", async () => {
      const note = makeNote();
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok" }));
      vi.stubGlobal("fetch", fetchMock);

      const store = await httpStore(memoryStore());
      await store.put(COLLECTIONS.notes, note);

      const [, init] = fetchMock.mock.calls[0];
      expect((init.headers as Record<string, string> | undefined)?.["If-Match"]).toBeUndefined();
    });

    it("a get() caches the ETag, and the next put() for that id sends it as If-Match", async () => {
      const note = makeNote();
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(jsonResponseWithEtag(note, '"etag-1"'))
        .mockResolvedValueOnce(jsonResponse({ status: "ok" }));
      vi.stubGlobal("fetch", fetchMock);

      const store = await httpStore(memoryStore());
      await store.get<Note>(COLLECTIONS.notes, note.id);
      await store.put(COLLECTIONS.notes, note);

      const [, putInit] = fetchMock.mock.calls[1];
      expect((putInit.headers as Record<string, string>)["If-Match"]).toBe('"etag-1"');
    });

    it("a successful put() updates the cached ETag for the next write", async () => {
      const note = makeNote();
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(jsonResponseWithEtag(note, '"etag-1"'))
        .mockResolvedValueOnce(jsonResponseWithEtag({ status: "ok" }, '"etag-2"'))
        .mockResolvedValueOnce(jsonResponse({ status: "ok" }));
      vi.stubGlobal("fetch", fetchMock);

      const store = await httpStore(memoryStore());
      await store.get<Note>(COLLECTIONS.notes, note.id);
      await store.put(COLLECTIONS.notes, note);
      await store.put(COLLECTIONS.notes, note);

      const [, secondPutInit] = fetchMock.mock.calls[2];
      expect((secondPutInit.headers as Record<string, string>)["If-Match"]).toBe('"etag-2"');
    });

    it("a 412 rejects the write instead of silently overwriting", async () => {
      const note = makeNote();
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(jsonResponseWithEtag(note, '"stale-etag"'))
        .mockResolvedValueOnce(jsonResponse({ error: "precondition failed" }, 412))
        // The post-412 refresh re-GETs the note.
        .mockResolvedValueOnce(jsonResponseWithEtag(note, '"fresh-etag"'));
      vi.stubGlobal("fetch", fetchMock);

      const store = await httpStore(memoryStore());
      await store.get<Note>(COLLECTIONS.notes, note.id);
      await expect(store.put(COLLECTIONS.notes, note)).rejects.toThrow();
    });

    it("after a 412, the cache is refreshed so the next write uses the current ETag", async () => {
      const note = makeNote();
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(jsonResponseWithEtag(note, '"stale-etag"')) // initial get()
        .mockResolvedValueOnce(jsonResponse({ error: "precondition failed" }, 412)) // failed put()
        .mockResolvedValueOnce(jsonResponseWithEtag(note, '"fresh-etag"')) // internal refresh get()
        .mockResolvedValueOnce(jsonResponse({ status: "ok" })); // retried put()
      vi.stubGlobal("fetch", fetchMock);

      const store = await httpStore(memoryStore());
      await store.get<Note>(COLLECTIONS.notes, note.id);
      await store.put(COLLECTIONS.notes, note).catch(() => {});
      await store.put(COLLECTIONS.notes, note);

      const [, retriedPutInit] = fetchMock.mock.calls[3];
      expect((retriedPutInit.headers as Record<string, string>)["If-Match"]).toBe('"fresh-etag"');
    });
  });

  it("put() PUTs to /artifacts/notes/{id} and resolves to the value written", async () => {
    const note = makeNote();
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok" }));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    const put = await store.put(COLLECTIONS.notes, note);

    expect(put).toEqual(note);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/artifacts/notes/note-1");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body as string)).toEqual(note);
  });

  it("put() for a flashcard hits the /artifacts/cards route, not /artifacts/flashcards", async () => {
    const card = makeCard();
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(card));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    await store.put(COLLECTIONS.flashcards, card);

    const [url] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/artifacts/cards/card-1");
  });

  it("delete() DELETEs /artifacts/chat/{id}", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok" }));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    await store.delete(COLLECTIONS.chat, "chat-1");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/artifacts/chat/chat-1");
    expect(init.method).toBe("DELETE");
  });

  it("clearChatForNote() is one DELETE on the note's chat route", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok", turns_deleted: 2 }));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    await store.clearChatForNote!("note a/b");

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/artifacts/notes/note%20a%2Fb/chat");
    expect(init.method).toBe("DELETE");
  });

  it("Repo.clearChat over httpStore never falls back to per-turn deletes", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok", turns_deleted: 2 }));
    vi.stubGlobal("fetch", fetchMock);

    await new Repo(await httpStore(memoryStore())).clearChat("note-a");

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/cko/artifacts/notes/note-a/chat"]);
  });

  it("a failed clear rejects, including an older server that has no such route", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ error: "Method Not Allowed" }), { status: 405 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const repo = new Repo(await httpStore(memoryStore()));

    await expect(repo.clearChat("note-a")).rejects.toThrow("Method Not Allowed");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("all() for notes lists via GET /artifacts/notes", async () => {
    const notes = [makeNote({ id: "n1" }), makeNote({ id: "n2" })];
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ notes }));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    const got = await store.all<Note>(COLLECTIONS.notes);

    expect(got).toEqual(notes);
    expect(fetchMock.mock.calls[0][0]).toBe("/cko/artifacts/notes");
  });

  it("all() for flashcards falls back to /artifacts/export (no list-everything route)", async () => {
    const cards = [makeCard({ id: "c1" })];
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ kind: "knowledgeos-artifacts-snapshot", version: 1, notes: [], folders: [], cards, chat: [] }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    const got = await store.all<Flashcard>(COLLECTIONS.flashcards);

    expect(got).toEqual(cards);
    expect(fetchMock.mock.calls[0][0]).toBe("/cko/artifacts/export");
  });

  it("where({noteId}) on flashcards hits the note-scoped list route", async () => {
    const cards = [makeCard({ id: "c1", noteId: "note-a" })];
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ cards }));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    const got = await store.where<Flashcard>(COLLECTIONS.flashcards, { noteId: "note-a" });

    expect(got).toEqual(cards);
    expect(fetchMock.mock.calls[0][0]).toBe("/cko/artifacts/notes/note-a/cards");
  });

  it("where({noteId}) on chat hits the note-scoped list route", async () => {
    const chat = [makeChatTurn({ id: "t1", noteId: "note-a" })];
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ chat }));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    const got = await store.where<ChatTurn>(COLLECTIONS.chat, { noteId: "note-a" });

    expect(got).toEqual(chat);
    expect(fetchMock.mock.calls[0][0]).toBe("/cko/artifacts/notes/note-a/chat");
  });

  it("where() with an unsupported match shape falls back to a client-side filter", async () => {
    const cards = [makeCard({ id: "c1", topic: "biology" }), makeCard({ id: "c2", topic: "physics" })];
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ kind: "knowledgeos-artifacts-snapshot", version: 1, notes: [], folders: [], cards, chat: [] }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    const got = await store.where<Flashcard>(COLLECTIONS.flashcards, { topic: "biology" });

    expect(got.map((c) => c.id)).toEqual(["c1"]);
  });

  it("clear() DELETEs /artifacts/{collection}", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok" }));
    vi.stubGlobal("fetch", fetchMock);

    const store = await httpStore(memoryStore());
    await store.clear(COLLECTIONS.folders);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/artifacts/folders");
    expect(init.method).toBe("DELETE");
  });

  describe("jobs never leave the browser", () => {
    it("get/put/delete/all/where/clear on jobs never call fetch", async () => {
      const fetchMock = vi.fn();
      vi.stubGlobal("fetch", fetchMock);

      const local = memoryStore();
      const store = await httpStore(local);

      await store.put(COLLECTIONS.jobs, {
        id: "job-1",
        label: "ingest",
        stage: "ingest",
        status: "queued",
        progress: 0,
        message: "",
        createdAt: 0,
        updatedAt: 0,
      });
      await store.get(COLLECTIONS.jobs, "job-1");
      await store.all(COLLECTIONS.jobs);
      await store.where(COLLECTIONS.jobs, { status: "queued" });
      await store.delete(COLLECTIONS.jobs, "job-1");
      await store.clear(COLLECTIONS.jobs);

      expect(fetchMock).not.toHaveBeenCalled();
    });

    it("a job put through HttpStore is readable back from the same local store", async () => {
      const fetchMock = vi.fn();
      vi.stubGlobal("fetch", fetchMock);

      const local = memoryStore();
      const store = await httpStore(local);
      const job = {
        id: "job-1",
        label: "ingest",
        stage: "ingest" as const,
        status: "running" as const,
        progress: 0.5,
        message: "working",
        createdAt: 0,
        updatedAt: 0,
      };
      await store.put(COLLECTIONS.jobs, job);

      expect(await local.get(COLLECTIONS.jobs, "job-1")).toEqual(job);
    });
  });
});

describe("Repo over httpStore -- the P3-3 acceptance bar (no call-site changes)", () => {
  it("puts and gets a note", async () => {
    const note = makeNote();
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === "PUT") return jsonResponse({ status: "ok" });
      return jsonResponse(note);
    });
    vi.stubGlobal("fetch", fetchMock);

    const repo = new Repo(await httpStore(memoryStore()));
    const put = await repo.putNote(note);
    expect(put).toEqual(note);

    const fetched = await repo.getNote(note.id);
    expect(fetched).toEqual(note);
  });

  it("putCards + cardsFor filters by noteId and excludes retired cards", async () => {
    const cardA = makeCard({ id: "a-1", noteId: "note-a" });
    const retired = makeCard({ id: "a-2", noteId: "note-a", retiredAt: Date.now() });
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PUT") return jsonResponse({ status: "ok" });
      if (url === "/cko/artifacts/notes/note-a/cards") return jsonResponse({ cards: [cardA, retired] });
      throw new Error(`unexpected fetch: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const repo = new Repo(await httpStore(memoryStore()));
    await repo.putCards([cardA, retired]);

    const forA = await repo.cardsFor("note-a");
    expect(forA.map((c) => c.id)).toEqual(["a-1"]);
  });
});
