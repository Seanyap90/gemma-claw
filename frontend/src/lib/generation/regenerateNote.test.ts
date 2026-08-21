import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import { uuid, now } from "../ids";
import type { Block, Flashcard, Note, CapabilityRun } from "../types";
import { genHashFor } from "./identity";
import { regenerateNote } from "./regenerateNote";
import * as client from "../cko/client";
import * as embedFrames from "../cko/embedFrames";
import type {
  Engine,
  EngineCapabilities,
  CompletionOptions,
  StructuredOptions,
  TranscriptResult,
} from "../engine/types";
import type { CkoSource } from "../cko/client";

class FakeEngine implements Engine {
  readonly mode = "cloud" as const;
  capabilities(): EngineCapabilities {
    return { chat: true, transcription: true, tts: true, embeddings: true };
  }
  async complete(_opts: CompletionOptions): Promise<string> {
    return "# Overview\n\nRegenerated body.";
  }
  async structured<T>(opts: StructuredOptions<T>): Promise<T> {
    if (opts.schemaName === "topics") return { topics: ["General"] } as T;
    return { cards: [{ front: "New Q?", back: "New A.", topic: "General" }] } as T;
  }
  async transcribe(): Promise<TranscriptResult> {
    throw new Error("not used");
  }
  async tts(): Promise<Blob> {
    throw new Error("not used");
  }
  async embed(): Promise<number[][]> {
    throw new Error("not used");
  }
  async validate(): Promise<void> {}
}

function makeNote(over: Partial<Note> = {}): Note {
  const t = now();
  return {
    id: over.id ?? "note-1",
    title: "t",
    sourceKind: "youtube",
    sourceText: "",
    sourceId: "src-1",
    blocks: [],
    createdAt: t,
    updatedAt: t,
    lastOpenedAt: t,
    ...over,
  };
}

function block(over: Partial<Block> = {}): Block {
  return { id: uuid(), type: "paragraph", text: "Original text.", ...over };
}

function ckoSource(over: Partial<CkoSource> = {}): CkoSource {
  return {
    source_id: "src-1",
    manifest: { source_id: "src-1", source_type: "youtube_video", title: "t" },
    corrections: { count: 0, active: 0, proposed: 0 },
    visual_status: "complete",
    etag: '"etag-2"',
    etag_parts: { manifest_digest: "m", corrections_digest: "c", sidecar_digest: "s", generation: 1 },
    ...over,
  };
}

function fakeCapRun(over: Partial<CapabilityRun> = {}): CapabilityRun {
  return {
    run_id: "run-1",
    manifest_name: "generate_notes",
    manifest_version: 1,
    source_id: "src-1",
    state: "succeeded",
    stages: [],
    output: { markdown: "# Overview\n\nRegenerated body." },
    error: null,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    ...over,
  };
}

function fakeCardCapRun(): CapabilityRun {
  return fakeCapRun({
    run_id: "run-cards-1",
    manifest_name: "generate_flashcards",
    output: { cards: [{ front: "New Q?", back: "New A.", topic: "General" }] },
  });
}

describe("regenerateNote", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(ckoSource());
    vi.spyOn(client, "ckoRunCapability").mockResolvedValue({ run_id: "run-1" });
    vi.spyOn(client, "ckoPollCapabilityRun").mockResolvedValue(fakeCapRun());
    vi.spyOn(embedFrames, "embedFramesAndProvenance").mockImplementation(async (_sid, blocks) => blocks);
  });
  afterEach(() => vi.restoreAllMocks());

  it("throws for a non-CKO note (no sourceId)", async () => {
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    await expect(
      regenerateNote(repo, engine, makeNote({ sourceId: undefined })),
    ).rejects.toThrow(/no source/i);
  });

  it("a generated-untouched block is replaced by the fresh regeneration", async () => {
    const oldBlock = block({ text: "Old body." });
    oldBlock.genHash = genHashFor(oldBlock);
    const note = makeNote({ blocks: [oldBlock] });
    const repo = new Repo(memoryStore());
    await repo.putNote(note);
    const engine = new FakeEngine();

    const result = await regenerateNote(repo, engine, note);

    expect(result.needsConfirmation).toBe(false);
    expect(result.note.blocks.some((b) => b.text === "Old body.")).toBe(false);
    expect(result.note.blocks.some((b) => b.text.includes("Regenerated body"))).toBe(true);
  });

  it("a hand-edited block needs confirmation and is left untouched until confirmed", async () => {
    const oldBlock = block({ text: "Edited by the user." });
    oldBlock.genHash = genHashFor(block({ text: "Original text." }));
    const note = makeNote({ blocks: [oldBlock] });
    const repo = new Repo(memoryStore());
    await repo.putNote(note);
    const engine = new FakeEngine();

    const first = await regenerateNote(repo, engine, note);
    expect(first.needsConfirmation).toBe(true);
    expect(first.note.blocks).toEqual([oldBlock]);

    const second = await regenerateNote(repo, engine, note, { confirmed: true });
    expect(second.needsConfirmation).toBe(false);
    expect(second.note.blocks.some((b) => b.text === "Edited by the user.")).toBe(true);
  });

  it("a user-authored block (no genHash) never needs confirmation and always survives", async () => {
    const handWritten = block({ text: "Purely hand-written.", genHash: undefined });
    const note = makeNote({ blocks: [handWritten] });
    const repo = new Repo(memoryStore());
    await repo.putNote(note);
    const engine = new FakeEngine();

    const result = await regenerateNote(repo, engine, note);
    expect(result.needsConfirmation).toBe(false);
    expect(result.note.blocks.some((b) => b.text === "Purely hand-written.")).toBe(true);
  });

  it("stamps the note with the fresh sourceStamp on success", async () => {
    const note = makeNote({ blocks: [], sourceStamp: '"etag-1"' });
    const repo = new Repo(memoryStore());
    await repo.putNote(note);
    const engine = new FakeEngine();

    const result = await regenerateNote(repo, engine, note);
    expect(result.note.sourceStamp).toBe('"etag-2"');
  });

  it("does not generate cards for a note that has none yet", async () => {
    const note = makeNote();
    const repo = new Repo(memoryStore());
    await repo.putNote(note);
    const engine = new FakeEngine();

    await regenerateNote(repo, engine, note);
    const runCalls = vi.mocked(client.ckoRunCapability).mock.calls;
    expect(runCalls.filter((c) => c[0] === "generate_flashcards")).toHaveLength(0);
    expect(await repo.cardsFor(note.id)).toEqual([]);
  });

  it("merges cards for a note that already has some, preserving FSRS state on a match", async () => {
    const note = makeNote();
    const repo = new Repo(memoryStore());
    await repo.putNote(note);
    const oldCard: Flashcard = {
      id: "card-1",
      noteId: note.id,
      front: "Old Q?",
      back: "Old A.",
      topic: "General",
      due: 12345,
      stability: 9,
      difficulty: 3,
      reps: 5,
      lapses: 1,
      state: "review",
    };
    await repo.putCard(oldCard);
    const engine = new FakeEngine();

    let callCount = 0;
    vi.mocked(client.ckoRunCapability).mockImplementation(async (name) => {
      callCount++;
      return { run_id: name === "generate_flashcards" ? "run-cards-1" : "run-1" };
    });
    vi.mocked(client.ckoPollCapabilityRun).mockImplementation(async (runId) => {
      if (runId === "run-cards-1") return fakeCardCapRun();
      return fakeCapRun();
    });

    await regenerateNote(repo, engine, note);

    const cards = await repo.cardsFor(note.id);
    expect(cards.some((c) => c.id === "card-1")).toBe(false);
    expect(cards.some((c) => c.front === "New Q?")).toBe(true);

    const all = await repo.allCards();
    const oldNow = all.find((c) => c.id === "card-1")!;
    expect(oldNow.retiredAt).toBeDefined();
    expect(oldNow.reps).toBe(5);
  });
});
