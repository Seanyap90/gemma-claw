import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import type { CapabilityRun, Note } from "../types";
import { uuid, now } from "../ids";
import { backfillCkoNotes } from "./backfill";
import * as client from "./client";
import * as artifactsClient from "../artifacts/client";
import type { CkoSource, CkoSourceSummary } from "./client";

/* P3-3f: backfill writes through createNoteForSource (POST /artifacts/notes),
   not Repo.putNote -- so a passing test double must simulate the server's
   create-or-get response, not IndexedDB/memoryStore. Defaults to "this
   candidate always wins the race" (created: true, echoing the candidate
   back), matching a single-device backfill with no concurrent writer. */
function mockCreateAlwaysWins() {
  return vi
    .spyOn(artifactsClient, "createNoteForSource")
    .mockImplementation(async (note: Note) => ({ note, created: true }));
}
import type {
  Engine,
  EngineCapabilities,
  CompletionOptions,
  StructuredOptions,
  TranscriptResult,
} from "../engine/types";

/* Minimal fake engine (mirrors generation.test.ts's FakeEngine). Note bodies
   come from the mocked generate_notes capability, not from this engine. */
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
    const createSpy = mockCreateAlwaysWins();

    const repo = new Repo(memoryStore());
    const result = await backfillCkoNotes(repo);

    expect(result).toMatchObject({ total: 2, created: 2, skipped: 0, failed: [] });
    const posted = createSpy.mock.calls.map(([n]) => n);
    expect(new Set(posted.map((n) => n.sourceId))).toEqual(new Set(["aaa", "bbb"]));
    expect(posted.every((n) => n.blocks.length === 0 && n.sourceText === "")).toBe(true);
  });

  it("counts a race loss as skipped, not created, and discards the losing candidate", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    const winningNote = existingNote("aaa");
    vi.spyOn(artifactsClient, "createNoteForSource").mockResolvedValue({
      note: winningNote,
      created: false,
    });

    const repo = new Repo(memoryStore());
    const result = await backfillCkoNotes(repo);

    expect(result).toMatchObject({ total: 1, created: 0, skipped: 1, failed: [] });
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
    const createSpy = mockCreateAlwaysWins();

    const repo = new Repo(memoryStore());
    const result = await backfillCkoNotes(repo);

    expect(result.created).toBe(1);
    expect(result.failed).toEqual([{ sourceId: "aaa", error: "boom" }]);
    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(createSpy.mock.calls[0][0].sourceId).toBe("bbb");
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
    const createSpy = mockCreateAlwaysWins();

    const repo = new Repo(memoryStore());
    await backfillCkoNotes(repo);
    const [note] = createSpy.mock.calls.map(([n]) => n);
    expect(note.createdAt).toBe(Date.parse("2020-01-01T00:00:00Z"));
    expect(note.updatedAt).toBe(note.createdAt);
    expect(note.lastOpenedAt).toBe(note.createdAt);
  });

  it("carries visual_status into sourceMeta so the degraded banner works retroactively", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa", visual_status: "absent" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", visual_status: "absent", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    const createSpy = mockCreateAlwaysWins();

    const repo = new Repo(memoryStore());
    await backfillCkoNotes(repo);
    const [note] = createSpy.mock.calls.map(([n]) => n);
    expect(note.sourceMeta?.visualStatus).toBe("absent");
  });
});

describe("backfillCkoNotes — note bodies via capability API (P2-3, optional engine)", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.restoreAllMocks());

  function fakeCapRun(sourceId: string): CapabilityRun {
    return {
      run_id: `run-${sourceId}`,
      manifest_name: "generate_notes",
      manifest_version: 1,
      source_id: sourceId,
      state: "succeeded",
      stages: [],
      output: { markdown: "# Overview\n\nGenerated from the digest." },
      error: null,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    };
  }

  it("grounds the backfilled note's body via capability run when an engine is passed", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    vi.spyOn(client, "ckoRunCapability").mockResolvedValue({ run_id: "run-aaa" });
    vi.spyOn(client, "ckoPollCapabilityRun").mockResolvedValue(fakeCapRun("aaa"));
    const createSpy = mockCreateAlwaysWins();

    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const result = await backfillCkoNotes(repo, undefined, engine);

    expect(result).toMatchObject({ created: 1, failed: [] });
    const [note] = createSpy.mock.calls.map(([n]) => n);
    expect(note.blocks.length).toBeGreaterThan(0);
    expect(note.sourceText).toBe("");
  });

  it("without an engine, keeps the original stub-note behavior (empty blocks)", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    const runSpy = vi.spyOn(client, "ckoRunCapability");
    const createSpy = mockCreateAlwaysWins();

    const repo = new Repo(memoryStore());
    const result = await backfillCkoNotes(repo);

    expect(result).toMatchObject({ created: 1, failed: [] });
    expect(runSpy).not.toHaveBeenCalled();
    const [note] = createSpy.mock.calls.map(([n]) => n);
    expect(note.blocks).toHaveLength(0);
  });

  it("records a per-source failure when the capability run fails (I-NC8)", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ source_id: "aaa" })]);
    vi.spyOn(client, "ckoGetSource").mockResolvedValue(
      source({ source_id: "aaa", manifest: { source_id: "aaa", source_type: "youtube_video", title: "t" } }),
    );
    vi.spyOn(client, "ckoRunCapability").mockResolvedValue({ run_id: "run-aaa" });
    vi.spyOn(client, "ckoPollCapabilityRun").mockResolvedValue({
      ...fakeCapRun("aaa"),
      state: "failed",
      output: null,
      error: "No windowed digest available",
    });

    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const result = await backfillCkoNotes(repo, undefined, engine);

    expect(result.created).toBe(0);
    expect(result.failed).toHaveLength(1);
    expect(result.failed[0].sourceId).toBe("aaa");
  });
});
