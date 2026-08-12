import { describe, expect, it } from "vitest";
import { Repo, COLLECTIONS } from "./index";
import { memoryStore } from "./memory";
import type { ChatTurn, Flashcard, Note } from "../types";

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

describe("Repo over memoryStore", () => {
  it("puts and gets a note", async () => {
    const repo = new Repo(memoryStore());
    const note = makeNote();

    const put = await repo.putNote(note);
    expect(put).toEqual(note);

    const fetched = await repo.getNote(note.id);
    expect(fetched).toEqual(note);
  });

  it("listNotes sorts by lastOpenedAt descending", async () => {
    const repo = new Repo(memoryStore());
    const oldest = makeNote({ id: "n-old", lastOpenedAt: 100 });
    const newest = makeNote({ id: "n-new", lastOpenedAt: 300 });
    const middle = makeNote({ id: "n-mid", lastOpenedAt: 200 });

    await repo.putNote(oldest);
    await repo.putNote(newest);
    await repo.putNote(middle);

    const notes = await repo.listNotes();
    expect(notes.map((n) => n.id)).toEqual(["n-new", "n-mid", "n-old"]);
  });

  it("putCards + cardsFor filters by noteId", async () => {
    const repo = new Repo(memoryStore());
    const cardA1 = makeCard({ id: "a-1", noteId: "note-a" });
    const cardA2 = makeCard({ id: "a-2", noteId: "note-a" });
    const cardB1 = makeCard({ id: "b-1", noteId: "note-b" });

    await repo.putCards([cardA1, cardA2, cardB1]);

    const forA = await repo.cardsFor("note-a");
    expect(forA.map((c) => c.id).sort()).toEqual(["a-1", "a-2"]);

    const forB = await repo.cardsFor("note-b");
    expect(forB.map((c) => c.id)).toEqual(["b-1"]);
  });

  it("cardsFor excludes retired cards (P3-3e)", async () => {
    const repo = new Repo(memoryStore());
    const active = makeCard({ id: "active", noteId: "note-a" });
    const retired = makeCard({ id: "retired", noteId: "note-a", retiredAt: Date.now() });

    await repo.putCards([active, retired]);

    const forA = await repo.cardsFor("note-a");
    expect(forA.map((c) => c.id)).toEqual(["active"]);
  });

  it("allCards includes retired cards -- a retired card must survive export/import", async () => {
    const repo = new Repo(memoryStore());
    const active = makeCard({ id: "active", noteId: "note-a" });
    const retired = makeCard({ id: "retired", noteId: "note-a", retiredAt: 12345 });

    await repo.putCards([active, retired]);

    const all = await repo.allCards();
    expect(all.map((c) => c.id).sort()).toEqual(["active", "retired"]);
    expect(all.find((c) => c.id === "retired")?.retiredAt).toBe(12345);
  });

  it("a re-matched (un-retired) card reappears in cardsFor", async () => {
    const repo = new Repo(memoryStore());
    const card = makeCard({ id: "c1", noteId: "note-a", retiredAt: Date.now() });
    await repo.putCards([card]);
    expect(await repo.cardsFor("note-a")).toEqual([]);

    await repo.putCard({ ...card, retiredAt: undefined });
    const forA = await repo.cardsFor("note-a");
    expect(forA.map((c) => c.id)).toEqual(["c1"]);
  });

  it("deleteNote cascades to flashcards and chat for that note", async () => {
    const repo = new Repo(memoryStore());
    const targetId = "note-target";
    const otherId = "note-other";

    await repo.putNote(makeNote({ id: targetId }));
    await repo.putNote(makeNote({ id: otherId }));

    await repo.putCards([
      makeCard({ id: "card-target", noteId: targetId }),
      makeCard({ id: "card-other", noteId: otherId }),
    ]);
    await repo.putChat(makeChatTurn({ id: "chat-target", noteId: targetId }));
    await repo.putChat(makeChatTurn({ id: "chat-other", noteId: otherId }));

    await repo.deleteNote(targetId);

    expect(await repo.getNote(targetId)).toBeUndefined();
    expect(await repo.getNote(otherId)).toBeDefined();

    expect(await repo.cardsFor(targetId)).toEqual([]);
    expect((await repo.cardsFor(otherId)).map((c) => c.id)).toEqual(["card-other"]);

    expect(await repo.chatFor(targetId)).toEqual([]);
    expect((await repo.chatFor(otherId)).map((t) => t.id)).toEqual(["chat-other"]);
  });

  it("where() performs a shallow equality match", async () => {
    const store = memoryStore();
    await store.put(COLLECTIONS.flashcards, makeCard({ id: "c-1", noteId: "n-1", topic: "biology" }));
    await store.put(COLLECTIONS.flashcards, makeCard({ id: "c-2", noteId: "n-1", topic: "chemistry" }));
    await store.put(COLLECTIONS.flashcards, makeCard({ id: "c-3", noteId: "n-2", topic: "biology" }));

    const byNote = await store.where<Flashcard>(COLLECTIONS.flashcards, { noteId: "n-1" });
    expect(byNote.map((c) => c.id).sort()).toEqual(["c-1", "c-2"]);

    const byTopic = await store.where<Flashcard>(COLLECTIONS.flashcards, { topic: "biology" });
    expect(byTopic.map((c) => c.id).sort()).toEqual(["c-1", "c-3"]);

    const byBoth = await store.where<Flashcard>(COLLECTIONS.flashcards, {
      noteId: "n-1",
      topic: "chemistry",
    });
    expect(byBoth.map((c) => c.id)).toEqual(["c-2"]);
  });

  it("clear() empties a collection", async () => {
    const store = memoryStore();
    await store.put(COLLECTIONS.notes, makeNote({ id: "n-1" }));
    await store.put(COLLECTIONS.notes, makeNote({ id: "n-2" }));

    expect(await store.all(COLLECTIONS.notes)).toHaveLength(2);

    await store.clear(COLLECTIONS.notes);

    expect(await store.all(COLLECTIONS.notes)).toEqual([]);
  });

  it("put/get deep-clone so callers cannot mutate stored state", async () => {
    const store = memoryStore();
    const note = makeNote({ id: "n-mut" });

    const putResult = await store.put(COLLECTIONS.notes, note);
    putResult.title = "mutated after put";
    note.title = "mutated original";

    const fetched = await store.get<Note>(COLLECTIONS.notes, "n-mut");
    expect(fetched?.title).toBe("Photosynthesis");
  });
});
