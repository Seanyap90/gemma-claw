import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import type { Note } from "../types";
import { uuid, now } from "../ids";
import { backfillCkoNotes } from "./backfill";
import * as client from "./client";
import type { CkoSource, CkoSourceSummary, CkoDigest } from "./client";
import type {
  Engine,
  EngineCapabilities,
  CompletionOptions,
  StructuredOptions,
  TranscriptResult,
} from "../engine/types";

/* Minimal fake engine (mirrors generation.test.ts's FakeEngine) -- only
   `complete` is exercised by generateNoteBody. */
class FakeEngine implements Engine {
  readonly mode = "cloud" as const;
  completeCalls = 0;
  capabilities(): EngineCapabilities {
    return { chat: true, transcription: true, tts: true, embeddings: true };
  }
  async complete(_opts: CompletionOptions): Promise<string> {
    this.completeCalls++;
    return "# Overview\n\nGenerated from the digest.";
  }
  async structured<T>(_opts: StructuredOptions<T>): Promise<T> {
    throw new Error("not used");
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

function windowedDigest(over: Partial<CkoDigest> = {}): CkoDigest {
  return {
    source_id: "aaa",
    chunks: [],
    n_chunks: 0,
    windowed: "=== WHOLE-VIDEO DIGEST — 0 chunks ===",
    ...over,
  };
}

function summary(over: Partial<CkoSourceSummary> = {}): CkoSourceSummary {
  return {
    source_id: "abc123XYZ_-",
    etag: '"a"',
    visual_status: "complete",
    chunk_counts: { total: 10 },
    ingest_timestamp: "2026-07-30T12:00:00Z",
    ...over,
  };
}

function source(over: Partial<CkoSource> = {}): CkoSource {
  return {
    source_id: "abc123XYZ_-",
    manifest: {
      source_id: "abc123XYZ_-",
      source_type: "youtube_video",
      title: "A video",
      ingest_timestamp: "2026-07-30T12:00:00Z",
    },
    corrections: { count: 0, active: 0, proposed: 0 },
    visual_status: "complete",
    ...over,
  };
}

function existingNote(sourceId: string): Note {
  return {
    id: uuid(),
    title: "Already here",
    sourceKind: "youtube",
    sourceText: "",
    sourceId,
    blocks: [],
    createdAt: now(),
    updatedAt: now(),
    lastOpenedAt: now(),
  };
}

describe("backfillCkoNotes", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.restoreAllMocks());

  it("creates a Note for every CKO source with no existing note", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([
      summary({ source_id: "aaa" }),
      summary({ source_id: "bbb" }),
    ]);
    vi.spyOn(client, "ckoGetSource").mockImplementation(async (sid) =>
      source({ source_id: sid, manifest: { source_id: sid, source_type: "youtube_video", title: `Title ${sid}` } }),
    );

    const repo = new Repo(memoryStore());
    const result = await backfillCkoNotes(repo);

    expect(result).toMatchObject({ total: 2, created: 2, skipped: 0, failed: [] });
    const notes = await repo.listNotes();
    expect(notes).toHaveLength(2);
    expect(new Set(notes.map((n) => n.sourceId))).toEqual(new Set(["aaa", "bbb"]));
    expect(notes.every((n) => n.blocks.length === 0 && n.sourceText === "")).toBe(true);
  });

  it("is idempotent — skips a source_id that already has a note", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    const ckoGetSource = vi.spyOn(client, "ckoGetSource");

    const repo = new Repo(memoryStore());
    await repo.putNote(existingNote("aaa"));

    const result = await backfillCkoNotes(repo);

    expect(result).toMatchObject({ total: 1, created: 0, skipped: 1, failed: [] });
    expect(ckoGetSource).not.toHaveBeenCalled();
    expect(await repo.listNotes()).toHaveLength(1);
  });

  it("records a per-source failure without aborting the rest", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([
      summary({ source_id: "aaa" }),
      summary({ source_id: "bbb" }),
    ]);
    vi.spyOn(client, "ckoGetSource").mockImplementation(async (sid) => {
      if (sid === "aaa") throw new Error("boom");
      return source({ source_id: sid, manifest: { source_id: sid, source_type: "youtube_video", title: "ok" } });
    });

    const repo = new Repo(memoryStore());
    const result = await backfillCkoNotes(repo);

    expect(result.created).toBe(1);
    expect(result.failed).toEqual([{ sourceId: "aaa", error: "boom" }]);
    expect(await repo.listNotes()).toHaveLength(1);
  });

  it("stamps createdAt/updatedAt/lastOpenedAt from the manifest's ingest_timestamp, not now()", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({
        source_id: "aaa",
        manifest: {
          source_id: "aaa",
          source_type: "youtube_video",
          title: "old",
          ingest_timestamp: "2020-01-01T00:00:00Z",
        },
      }),
    );

    const repo = new Repo(memoryStore());
    await backfillCkoNotes(repo);
    const [note] = await repo.listNotes();
    expect(note.createdAt).toBe(Date.parse("2020-01-01T00:00:00Z"));
    expect(note.updatedAt).toBe(note.createdAt);
    expect(note.lastOpenedAt).toBe(note.createdAt);
  });

  it("carries visual_status into sourceMeta so the degraded banner works retroactively", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa", visual_status: "absent" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", visual_status: "absent", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );

    const repo = new Repo(memoryStore());
    await backfillCkoNotes(repo);
    const [note] = await repo.listNotes();
    expect(note.sourceMeta?.visualStatus).toBe("absent");
  });
});

describe("backfillCkoNotes — note bodies from the digest (P2-3, optional engine)", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.restoreAllMocks());

  it("grounds the backfilled note's body on the digest when an engine is passed", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    vi.spyOn(client, "ckoDigest").mockResolvedValue(windowedDigest());

    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const result = await backfillCkoNotes(repo, undefined, engine);

    expect(result).toMatchObject({ created: 1, failed: [] });
    const [note] = await repo.listNotes();
    expect(note.blocks.length).toBeGreaterThan(0);
    expect(note.sourceText).toBe("");
    expect(engine.completeCalls).toBeGreaterThan(0);
  });

  it("without an engine, keeps the original stub-note behavior (empty blocks)", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    const ckoDigest = vi.spyOn(client, "ckoDigest");

    const repo = new Repo(memoryStore());
    const result = await backfillCkoNotes(repo);

    expect(result).toMatchObject({ created: 1, failed: [] });
    expect(ckoDigest).not.toHaveBeenCalled();
    const [note] = await repo.listNotes();
    expect(note.blocks).toHaveLength(0);
  });

  it("records a per-source failure and writes no note when the digest has no windowed render (I-NC8)", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    vi.spyOn(client, "ckoDigest").mockResolvedValue(windowedDigest({ windowed: undefined }));

    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const result = await backfillCkoNotes(repo, undefined, engine);

    expect(result.created).toBe(0);
    expect(result.failed).toEqual([{ sourceId: "aaa", error: expect.stringMatching(/windowed digest/i) }]);
    expect(await repo.listNotes()).toHaveLength(0);
  });
});
