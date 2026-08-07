import { describe, expect, it } from "vitest";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import type { ChatTurn, Flashcard, Folder, Note } from "../types";
import {
  ARTIFACTS_SNAPSHOT_KIND,
  ARTIFACTS_SNAPSHOT_VERSION,
  buildSnapshot,
  countsOf,
  isArtifactsSnapshot,
  restoreSnapshot,
} from "./snapshot";

/* A library shaped to hit every fidelity trap the rollback path has (P3-1,
   NITRO-CKO-BACKLOG.md). Each field here is one that a careless
   serialize/deserialize silently loses:

     - FSRS scheduling on a card reviewed 5x   (P3-1's stated acceptance bar)
     - chunkIndex: 0                           (falsy, but a real chunk)
     - verbatim: false                         (meaningful, not "absent")
     - checked: false on a todo                (user state, I-NC10)
     - genHash/stableKey ABSENT                (I-NC18: absence = user-authored,
                                                and must survive AS absence)
     - framePath: null                         (distinct from absent)
     - block ORDER across a normalizing store  (blocks become rows server-side)
*/
function seededLibrary() {
  const folder: Folder = { id: "fold-1", name: "Biology", createdAt: 1_700_000_000_000 };

  const note: Note = {
    id: "note-1",
    title: "Photosynthesis",
    sourceKind: "youtube",
    sourceText: "",
    sourceId: "abc123XYZ_-",
    sourceMeta: { url: "https://youtu.be/abc123XYZ_-", visualStatus: "complete" },
    folderId: "fold-1",
    blocks: [
      { id: "b1", type: "heading1", text: "Overview" },
      {
        id: "b2",
        type: "paragraph",
        text: "Grounded, verbatim from the very first chunk.",
        sourceId: "abc123XYZ_-",
        contentType: "transcript",
        chunkIndex: 0, // falsy on purpose
        verbatim: true,
      },
      {
        id: "b3",
        type: "paragraph",
        text: "Synthesized, so provenance says so explicitly.",
        sourceId: "abc123XYZ_-",
        verbatim: false, // false, not absent
      },
      { id: "b4", type: "todo", text: "Revise the light reactions", checked: false },
      { id: "b5", type: "todo", text: "Re-watch the Calvin cycle", checked: true },
      { id: "b6", type: "code", text: "print('hi')", language: "python" },
      {
        id: "b7",
        type: "table",
        text: "",
        rows: [
          ["Input", "Output"],
          ["CO2", "Glucose"],
        ],
      },
      { id: "b8", type: "frame", text: "[03:45]", framePath: "frames/abc123XYZ_-/f_007.jpg" },
      // No genHash / stableKey anywhere: I-NC18's user-authored signal.
    ],
    createdAt: 1_700_000_100_000,
    updatedAt: 1_700_000_200_000,
    lastOpenedAt: 1_700_000_300_000,
  };

  const plainNote: Note = {
    id: "note-2",
    title: "Hand-written",
    sourceKind: "blank",
    sourceText: "",
    blocks: [{ id: "b9", type: "paragraph", text: "Mine, not generated." }],
    createdAt: 1_700_000_400_000,
    updatedAt: 1_700_000_400_000,
    lastOpenedAt: 1_700_000_400_000,
  };

  /* The acceptance bar: "a library containing >=1 card with >=5 reviews". */
  const reviewedCard: Flashcard = {
    id: "card-1",
    noteId: "note-1",
    front: "What drives photosynthesis?",
    back: "Light",
    topic: "Light",
    due: 1_800_000_000_000,
    stability: 37.4219,
    difficulty: 5.1234,
    reps: 5,
    lapses: 1,
    lastReview: 1_799_000_000_000,
    state: "review",
    sourceId: "abc123XYZ_-",
    contentType: "transcript",
    chunkIndex: 0,
    framePath: null, // null, not absent: matched a chunk that carries no frame
    verbatim: true,
  };

  const newCard: Flashcard = {
    id: "card-2",
    noteId: "note-1",
    front: "Which pigment absorbs light?",
    back: "Chlorophyll",
    topic: "Pigments",
    due: 1_700_000_500_000,
    stability: 0,
    difficulty: 0,
    reps: 0,
    lapses: 0,
    state: "new",
    // no provenance at all -- valid absent state (I-NC6)
  };

  const chat: ChatTurn[] = [
    { id: "t1", noteId: "note-1", role: "user", content: "Why blue and red?", at: 1_700_000_600_000 },
    { id: "t2", noteId: "note-1", role: "assistant", content: "Chlorophyll absorbs there.", at: 1_700_000_600_500 },
  ];

  return { folder, note, plainNote, reviewedCard, newCard, chat };
}

async function seedRepo(): Promise<Repo> {
  const repo = new Repo(memoryStore());
  const lib = seededLibrary();
  await repo.putFolder(lib.folder);
  await repo.putNote(lib.note);
  await repo.putNote(lib.plainNote);
  await repo.putCards([lib.reviewedCard, lib.newCard]);
  for (const t of lib.chat) await repo.putChat(t);
  return repo;
}

describe("artifacts snapshot (P3-1, NITRO-CKO-BACKLOG.md)", () => {
  it("builds a snapshot covering every library collection", async () => {
    const snapshot = await buildSnapshot(await seedRepo());
    expect(snapshot.kind).toBe(ARTIFACTS_SNAPSHOT_KIND);
    expect(snapshot.version).toBe(ARTIFACTS_SNAPSHOT_VERSION);
    expect(countsOf(snapshot)).toEqual({
      notes: 2,
      blocks: 9,
      cards: 2,
      chat: 2,
      folders: 1,
    });
  });

  it("does not mutate the local store while building (dual-read window stays intact)", async () => {
    const repo = await seedRepo();
    await buildSnapshot(repo);
    expect(await repo.listNotes()).toHaveLength(2);
    expect(await repo.allCards()).toHaveLength(2);
    expect(await repo.allChat()).toHaveLength(2);
    expect(await repo.listFolders()).toHaveLength(1);
  });

  it("round-trips a library through snapshot -> empty store -> library, field for field", async () => {
    const source = await seedRepo();
    const snapshot = await buildSnapshot(source);

    const target = new Repo(memoryStore());
    await restoreSnapshot(target, snapshot);

    const before = await buildSnapshot(source);
    const after = await buildSnapshot(target);
    // createdAt is the snapshot's own timestamp, not library data.
    expect({ ...after, createdAt: 0 }).toEqual({ ...before, createdAt: 0 });
  });

  it("preserves FSRS scheduling on a card with 5 reviews (the P3-1 acceptance bar)", async () => {
    const target = new Repo(memoryStore());
    await restoreSnapshot(target, await buildSnapshot(await seedRepo()));

    const card = (await target.allCards()).find((c) => c.id === "card-1")!;
    expect(card).toMatchObject({
      due: 1_800_000_000_000,
      stability: 37.4219,
      difficulty: 5.1234,
      reps: 5,
      lapses: 1,
      lastReview: 1_799_000_000_000,
      state: "review",
    });
    // null framePath is a distinct, meaningful value -- not "absent".
    expect(card.framePath).toBeNull();
    expect(card.verbatim).toBe(true);
    expect(card.chunkIndex).toBe(0);
  });

  it("preserves block order and the absent/false distinction across the round trip", async () => {
    const target = new Repo(memoryStore());
    await restoreSnapshot(target, await buildSnapshot(await seedRepo()));

    const note = (await target.listNotes()).find((n) => n.id === "note-1")!;
    expect(note.blocks.map((b) => b.id)).toEqual([
      "b1", "b2", "b3", "b4", "b5", "b6", "b7", "b8",
    ]);

    const verbatimBlock = note.blocks.find((b) => b.id === "b2")!;
    expect(verbatimBlock.chunkIndex).toBe(0); // falsy but present
    expect(verbatimBlock.verbatim).toBe(true);

    const synthesized = note.blocks.find((b) => b.id === "b3")!;
    expect(synthesized.verbatim).toBe(false); // false, never collapsed to absent

    const unchecked = note.blocks.find((b) => b.id === "b4")!;
    expect(unchecked.checked).toBe(false); // user state (I-NC10)

    // I-NC18: no merge key means user-authored, and must survive AS absence.
    for (const b of note.blocks) {
      expect(b).not.toHaveProperty("genHash");
      expect(b).not.toHaveProperty("stableKey");
    }

    expect(note.blocks.find((b) => b.id === "b7")!.rows).toEqual([
      ["Input", "Output"],
      ["CO2", "Glucose"],
    ]);
    expect(note.blocks.find((b) => b.id === "b8")!.framePath).toBe(
      "frames/abc123XYZ_-/f_007.jpg",
    );
  });

  it("restoring replaces rather than merges, and leaves jobs alone", async () => {
    const target = new Repo(memoryStore());
    await target.putNote({
      id: "stale-note",
      title: "Should not survive a rollback",
      sourceKind: "blank",
      sourceText: "",
      blocks: [],
      createdAt: 1,
      updatedAt: 1,
      lastOpenedAt: 1,
    });
    await target.putJob({
      id: "job-1",
      label: "in flight",
      stage: "notes",
      status: "running",
      progress: 0.5,
      message: "…",
      createdAt: 1,
      updatedAt: 1,
    });

    await restoreSnapshot(target, await buildSnapshot(await seedRepo()));

    const ids = (await target.listNotes()).map((n) => n.id);
    expect(ids).not.toContain("stale-note");
    expect(ids.sort()).toEqual(["note-1", "note-2"]);
    // SPEC §2.4: a Job is ephemeral pipeline state, never part of a snapshot,
    // so a rollback neither carries nor clears it.
    expect(await target.listJobs()).toHaveLength(1);
  });

  it("rejects a file that isn't a snapshot instead of clobbering the library", async () => {
    const repo = await seedRepo();
    expect(isArtifactsSnapshot({ kind: "something-else", version: 1 })).toBe(false);
    expect(isArtifactsSnapshot(null)).toBe(false);
    // A future version is refused too: a v2 field this build can't model would
    // be silently dropped on restore, which is exactly the failure a rollback
    // path must not have.
    expect(
      isArtifactsSnapshot({
        kind: ARTIFACTS_SNAPSHOT_KIND,
        version: 2,
        notes: [], folders: [], cards: [], chat: [],
      }),
    ).toBe(false);

    await expect(
      restoreSnapshot(repo, { kind: "nope" } as never),
    ).rejects.toThrow(/not a valid/i);
    expect(await repo.listNotes()).toHaveLength(2); // untouched
  });
});
