/* P3-3c: offline write buffering (NITRO-CKO-BACKLOG.md). Each test gets a
   fresh module instance (vi.resetModules) since timers/generations/
   statusCallbacks are module-level singletons -- otherwise tests would
   observe each other's queued retries. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Repo } from "./index";
import { memoryStore } from "./memory";
import type { Note } from "../types";

function makeNote(overrides: Partial<Note> = {}): Note {
  const now = Date.now();
  return {
    id: overrides.id ?? "note-1",
    title: "Photosynthesis",
    sourceKind: "text",
    sourceText: "",
    blocks: [],
    createdAt: now,
    updatedAt: now,
    lastOpenedAt: now,
    ...overrides,
  };
}

/* vi.resetModules() gives the dynamically-imported offlineQueue.ts (and
   everything it imports, including CkoError) a fresh module registry entry
   -- a CkoError built from a statically-imported class reference would fail
   `instanceof` against it. Re-import CkoError from the same reset registry
   alongside offlineQueue itself so both sides agree on the class. */
async function freshModule(store = memoryStore()) {
  vi.resetModules();
  const mod = await import("./offlineQueue");
  const { CkoError } = await import("../cko/client");
  mod.__setLocalQueueStoreForTests(store);
  return { ...mod, CkoError };
}

describe("offlineQueue (P3-3c)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("a save that succeeds immediately reports 'saved' and queues nothing", async () => {
    const { queueNoteSave, subscribeQueueStatus } = await freshModule();
    const repo = new Repo(memoryStore());
    const putSpy = vi.spyOn(repo, "putNote").mockResolvedValue(makeNote());
    const statuses: string[] = [];
    subscribeQueueStatus("note-1", (s) => statuses.push(s));

    queueNoteSave(repo, makeNote());
    await vi.runAllTimersAsync();

    expect(putSpy).toHaveBeenCalledTimes(1);
    expect(statuses).toEqual(["saved"]);
  });

  it("a failed save reports 'queued', persists to the local queue, and retries with backoff until it lands", async () => {
    const { queueNoteSave, subscribeQueueStatus } = await freshModule();
    const repo = new Repo(memoryStore());
    const putSpy = vi
      .spyOn(repo, "putNote")
      .mockRejectedValueOnce(new TypeError("network down"))
      .mockRejectedValueOnce(new TypeError("network down"))
      .mockResolvedValueOnce(makeNote());
    const statuses: string[] = [];
    subscribeQueueStatus("note-1", (s) => statuses.push(s));

    queueNoteSave(repo, makeNote());
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses).toEqual(["queued"]);

    await vi.advanceTimersByTimeAsync(1000); // first backoff (1s)
    expect(statuses).toEqual(["queued", "queued"]);

    await vi.advanceTimersByTimeAsync(2000); // second backoff (2s)
    expect(statuses).toEqual(["queued", "queued", "saved"]);
    expect(putSpy).toHaveBeenCalledTimes(3);
  });

  it("a 412 reports 'conflict', is not retried, and is dropped from the queue", async () => {
    const { queueNoteSave, subscribeQueueStatus, CkoError } = await freshModule();
    const repo = new Repo(memoryStore());
    const putSpy = vi
      .spyOn(repo, "putNote")
      .mockRejectedValueOnce(new CkoError("the note has changed", { status: 412 }));
    const statuses: Array<[string, string | undefined]> = [];
    subscribeQueueStatus("note-1", (s, d) => statuses.push([s, d]));

    queueNoteSave(repo, makeNote());
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses).toEqual([["conflict", expect.stringContaining("changed elsewhere")]]);

    // No retry should ever fire, however long we wait.
    await vi.advanceTimersByTimeAsync(60_000);
    expect(putSpy).toHaveBeenCalledTimes(1);
  });

  it("a newer edit supersedes an older queued one -- only the latest payload is ever sent", async () => {
    const { queueNoteSave, subscribeQueueStatus } = await freshModule();
    const repo = new Repo(memoryStore());
    const putSpy = vi.spyOn(repo, "putNote").mockResolvedValue(makeNote());
    const statuses: string[] = [];
    subscribeQueueStatus("note-1", (s) => statuses.push(s));

    // First attempt fails and is queued for retry...
    putSpy.mockRejectedValueOnce(new TypeError("network down"));
    queueNoteSave(repo, makeNote({ title: "first edit" }));
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses).toEqual(["queued"]);

    // ...then a newer edit arrives before the retry fires. It must cancel
    // the old retry and be the only payload that ever reaches putNote again.
    queueNoteSave(repo, makeNote({ title: "second edit" }));
    await vi.runAllTimersAsync();

    expect(statuses.at(-1)).toBe("saved");
    const titles = putSpy.mock.calls.map(([n]) => n.title);
    expect(titles).toEqual(["first edit", "second edit"]);
  });

  it("subscribeQueueStatus immediately reports 'queued' if a write is already buffered", async () => {
    const { queueNoteSave, subscribeQueueStatus } = await freshModule();
    const repo = new Repo(memoryStore());
    vi.spyOn(repo, "putNote").mockRejectedValue(new TypeError("network down"));

    queueNoteSave(repo, makeNote());
    await vi.advanceTimersByTimeAsync(0);

    const statuses: string[] = [];
    subscribeQueueStatus("note-1", (s) => statuses.push(s));
    // The lookup is async (reads the local store) -- flush microtasks.
    await vi.advanceTimersByTimeAsync(0);
    expect(statuses).toEqual(["queued"]);
  });

  it("resumePendingNoteWrites retries a write left over from a previous session", async () => {
    // The underlying store survives a real reload (it's IndexedDB); a
    // shared memoryStore() instance stands in for that here, independent
    // of the module reset below.
    const sharedLocal = memoryStore();
    const mod1 = await freshModule(sharedLocal);
    const repo1 = new Repo(memoryStore());
    vi.spyOn(repo1, "putNote").mockRejectedValueOnce(new TypeError("network down"));
    mod1.queueNoteSave(repo1, makeNote({ title: "queued before reload" }));
    await vi.advanceTimersByTimeAsync(0);

    // Simulate a reload: a brand-new module instance (fresh timers/
    // generations/subscribers), pointed at the same underlying store.
    const mod2 = await freshModule(sharedLocal);
    const repo2 = new Repo(memoryStore());
    const putSpy2 = vi.spyOn(repo2, "putNote").mockResolvedValue(makeNote());
    const statuses: string[] = [];
    mod2.subscribeQueueStatus("note-1", (s) => statuses.push(s));

    await mod2.resumePendingNoteWrites(repo2);
    await vi.runAllTimersAsync();

    expect(putSpy2).toHaveBeenCalledTimes(1);
    expect(putSpy2.mock.calls[0][0].title).toBe("queued before reload");
    expect(statuses).toContain("saved");
  });
});
