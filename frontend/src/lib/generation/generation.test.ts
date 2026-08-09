import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  Engine,
  EngineCapabilities,
  CompletionOptions,
  StructuredOptions,
  TokenHandler,
  TranscriptResult,
} from "../engine/types";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import type { Note } from "../types";
import { uuid, now } from "../ids";
import {
  generateFlashcards,
  generateNoteBody,
  generateTitle,
} from "./index";
import { createNoteFromSources, generateFlashcardsJob } from "./pipeline";
import type { CkoIngestResult } from "../cko/ingest";
import { ingestCkoSource } from "../cko/ingest";
import type { CkoDigest, CkoSource } from "../cko/client";
import { ckoDigest, ckoGetSource } from "../cko/client";

vi.mock("../cko/ingest", () => ({ ingestCkoSource: vi.fn() }));
const mockIngestCkoSource = vi.mocked(ingestCkoSource);

/* P3-2b: `ckoGetSource` joins `ckoDigest` as a mocked network call -- the CKO
   branch now reads the source's ETag before generating, to stamp the note
   (I-NC20). `sourceStampFrom` is deliberately NOT mocked: it is a pure
   snake_case -> camelCase mapper, and stubbing it would make these tests pass
   against a stamp shape the server never sends. importOriginal keeps the real
   one. */
vi.mock("../cko/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../cko/client")>()),
  ckoDigest: vi.fn(),
  ckoGetSource: vi.fn(),
}));
const mockCkoDigest = vi.mocked(ckoDigest);
const mockCkoGetSource = vi.mocked(ckoGetSource);

/* The shape media-worker actually returns from GET /source/{sid}, including
   P3-2b's additive `etag`/`etag_parts`. */
const sourceResponse = (over: Partial<CkoSource> = {}): CkoSource => ({
  source_id: "abc123XYZ_-",
  manifest: {} as CkoSource["manifest"],
  corrections: { count: 0, active: 0, proposed: 0 },
  visual_status: "complete",
  etag: '"stamp-etag-1"',
  etag_parts: {
    manifest_digest: "m1",
    corrections_digest: "c1",
    sidecar_digest: "s1",
    generation: 3,
  },
  ...over,
});

beforeEach(() => {
  mockCkoGetSource.mockResolvedValue(sourceResponse());
});
const windowedDigest = (over: Partial<CkoDigest> = {}): CkoDigest => ({
  source_id: "abc123XYZ_-",
  chunks: [],
  n_chunks: 0,
  windowed: "=== WHOLE-VIDEO DIGEST — 1 chunks ===\n\n=== WINDOW 1/1 — [00:00]–[03:00] ===\n[00:00] (transcript) Plants convert light into energy.",
  ...over,
});

/* A deterministic in-memory engine: no network. Returns canned output keyed by
   the structured schemaName, and a fixed markdown doc for completions. */
class FakeEngine implements Engine {
  readonly mode = "cloud" as const;
  calls: string[] = [];
  completeCalls = 0;
  capabilities(): EngineCapabilities {
    return { chat: true, transcription: true, tts: true, embeddings: true };
  }
  async complete(opts: CompletionOptions, onToken?: TokenHandler): Promise<string> {
    this.completeCalls++;
    // A tiny title vs note heuristic: short maxTokens => title.
    if ((opts.maxTokens ?? 999) <= 40) {
      onToken?.("Photosynthesis Basics");
      return "Photosynthesis Basics";
    }
    const md = "# Overview\n\nPlants make food.\n\n## Key Takeaways\n\n- Light matters";
    for (const ch of md) onToken?.(ch);
    return md;
  }
  async structured<T>(opts: StructuredOptions<T>): Promise<T> {
    this.calls.push(opts.schemaName);
    const byName: Record<string, unknown> = {
      topics: { topics: ["Light", "Water"] },
      flashcards: {
        cards: [
          { front: "What drives photosynthesis?", back: "Light", topic: "Light" },
          { front: "What is a reactant?", back: "Water", topic: "Water" },
        ],
      },
    };
    return byName[opts.schemaName] as T;
  }
  async transcribe(): Promise<TranscriptResult> {
    return { text: "spoken lecture transcript", segments: [] };
  }
  async tts(): Promise<Blob> {
    return new Blob(["audio"], { type: "audio/mpeg" });
  }
  async embed(texts: string[]): Promise<number[][]> {
    return texts.map(() => [0.1, 0.2, 0.3]);
  }
  async validate(): Promise<void> {}
}

function makeNote(over: Partial<Note> = {}): Note {
  return {
    id: uuid(),
    title: "T",
    sourceKind: "text",
    sourceText: "Plants convert light and water into energy.",
    blocks: [],
    createdAt: now(),
    updatedAt: now(),
    lastOpenedAt: now(),
    ...over,
  };
}

describe("generation tasks", () => {
  it("generateNoteBody parses streamed markdown into blocks", async () => {
    const engine = new FakeEngine();
    let streamed = "";
    const blocks = await generateNoteBody(engine, "src", "English", (d) => (streamed += d));
    expect(streamed.length).toBeGreaterThan(0);
    expect(blocks[0].type).toBe("heading1");
    expect(blocks.some((b) => b.type === "bullet")).toBe(true);
  });

  it("map-reduces a large document with multiple model calls", async () => {
    const engine = new FakeEngine();
    // ~62k chars ≈ 15k tokens, well over the 6k-token chunk budget.
    const big = "Photosynthesis is the core process of plants. ".repeat(1400);
    const blocks = await generateNoteBody(engine, big, "English");
    expect(engine.completeCalls).toBeGreaterThan(1); // section maps (+ reduce)
    expect(blocks.length).toBeGreaterThan(0);
  });

  it("generateTitle trims to a clean title", async () => {
    const engine = new FakeEngine();
    expect(await generateTitle(engine, "text")).toBe("Photosynthesis Basics");
  });

  it("generateFlashcards runs two phases and seeds FSRS state", async () => {
    const engine = new FakeEngine();
    const cards = await generateFlashcards(engine, makeNote());
    expect(engine.calls).toEqual(["topics", "flashcards"]);
    expect(cards).toHaveLength(2);
    expect(cards[0].state).toBe("new");
    expect(cards[0].noteId).toBeTruthy();
  });

  it("does not look up provenance for a non-CKO note (no sourceId)", async () => {
    const engine = new FakeEngine();
    const cards = await generateFlashcards(engine, makeNote());
    expect(mockCkoDigest).not.toHaveBeenCalled();
    expect(cards.every((c) => c.verbatim === undefined)).toBe(true);
  });

  it("P2-4: annotates a CKO-backed card with the provenance triple on a literal match", async () => {
    mockCkoDigest.mockResolvedValueOnce(
      windowedDigest({
        chunks: [
          {
            timestamp: "[02:00]",
            content_type: "transcript",
            text: "Water is the key reactant plants use.",
            frame_path: "src1/frame_0002.jpg",
            chunk_index: 2,
          },
        ],
      }),
    );
    const engine = new FakeEngine();
    const cards = await generateFlashcards(engine, makeNote({ sourceId: "src1" }));
    expect(mockCkoDigest).toHaveBeenCalledWith("src1");
    const waterCard = cards.find((c) => c.back === "Water")!;
    expect(waterCard).toMatchObject({
      sourceId: "src1",
      contentType: "transcript",
      chunkIndex: 2,
      framePath: "src1/frame_0002.jpg",
      verbatim: true,
    });
  });

  it("P2-4: marks a card verbatim:false with no chunk key when nothing in the digest matches", async () => {
    mockCkoDigest.mockResolvedValueOnce(
      windowedDigest({
        chunks: [
          {
            timestamp: "[02:00]",
            content_type: "transcript",
            text: "An unrelated sentence about an entirely different topic.",
            frame_path: null,
            chunk_index: 0,
          },
        ],
      }),
    );
    const engine = new FakeEngine();
    const cards = await generateFlashcards(engine, makeNote({ sourceId: "src1" }));
    for (const c of cards) {
      expect(c.verbatim).toBe(false);
      expect(c.chunkIndex).toBeUndefined();
      expect(c.sourceId).toBe("src1");
    }
  });

  it("P2-4: a digest-fetch failure degrades to no provenance rather than failing generation", async () => {
    mockCkoDigest.mockRejectedValueOnce(new Error("source not found"));
    const engine = new FakeEngine();
    const cards = await generateFlashcards(engine, makeNote({ sourceId: "src1" }));
    expect(cards).toHaveLength(2);
    expect(cards.every((c) => c.verbatim === undefined && c.sourceId === undefined)).toBe(true);
  });

});

describe("createNoteFromSources pipeline", () => {
  it("creates a note with blocks + title from a text source", async () => {
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const id = await createNoteFromSources({
      repo,
      engine,
      inputs: [{ kind: "text", text: "some lecture text" }],
    });
    const note = await repo.getNote(id);
    expect(note).toBeTruthy();
    expect(note!.title).toBe("Photosynthesis Basics");
    expect(note!.blocks.length).toBeGreaterThan(0);
  });

  it("transcribes an audio source before writing notes", async () => {
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const id = await createNoteFromSources({
      repo,
      engine,
      inputs: [{ kind: "audio", file: new Blob(["x"]), filename: "lecture.mp3" }],
    });
    const note = await repo.getNote(id);
    expect(note!.sourceText).toContain("transcript");
  });

  it("records per-file status and still succeeds when one source fails", async () => {
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const jobs: string[][] = [];
    // A "url" source fails in Node (no DOMParser); the text source succeeds.
    const id = await createNoteFromSources({
      repo,
      engine,
      inputs: [
        { kind: "text", text: "good source" },
        { kind: "url", url: "https://example.com" },
      ],
      onProgress: (j) => jobs.push((j.files ?? []).map((f) => f.status)),
    });
    const note = await repo.getNote(id);
    expect(note).toBeTruthy();
    const finalStatuses = jobs.at(-1)!;
    expect(finalStatuses).toContain("done");
    expect(finalStatuses).toContain("error");
  });

  it("blank source produces an empty untitled note", async () => {
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const id = await createNoteFromSources({
      repo,
      engine,
      inputs: [{ kind: "blank" }],
    });
    const note = await repo.getNote(id);
    expect(note!.title).toBe("Untitled Document");
    expect(note!.blocks).toHaveLength(0);
  });
});

describe("createNoteFromSources — CKO (youtube) sources (P2-2)", () => {
  const okResult = (over: Partial<CkoIngestResult> = {}): CkoIngestResult => ({
    sourceId: "abc123XYZ_-",
    title: "A CKO video",
    visualStatus: "complete",
    degraded: false,
    ...over,
  });

  it("creates a note carrying source_id, with no cached source text (I-NC7), body grounded on the windowed digest (P2-3)", async () => {
    mockIngestCkoSource.mockResolvedValueOnce(okResult());
    mockCkoDigest.mockResolvedValueOnce(windowedDigest());
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const id = await createNoteFromSources({
      repo,
      engine,
      inputs: [{ kind: "youtube", url: "https://youtu.be/abc123XYZ_-" }],
    });
    const note = await repo.getNote(id);
    expect(note!.sourceId).toBe("abc123XYZ_-");
    expect(note!.title).toBe("A CKO video"); // title still comes from the CKO manifest, not the engine
    expect(note!.sourceText).toBe("");
    expect(note!.blocks.length).toBeGreaterThan(0);
    expect(mockCkoDigest).toHaveBeenCalledWith("abc123XYZ_-");
    expect(engine.completeCalls).toBeGreaterThan(0);
  });

  /* ---- P3-2b: merge-key and stamp capture ------------------------------ */

  it("stamps the note with the source ETag and its parts (I-NC20)", async () => {
    mockIngestCkoSource.mockResolvedValueOnce(okResult());
    mockCkoDigest.mockResolvedValueOnce(windowedDigest());
    const repo = new Repo(memoryStore());
    const id = await createNoteFromSources({
      repo,
      engine: new FakeEngine(),
      inputs: [{ kind: "youtube", url: "https://youtu.be/abc123XYZ_-" }],
    });
    const note = await repo.getNote(id);
    expect(note!.sourceStamp).toBe('"stamp-etag-1"');
    expect(note!.sourceStampParts).toEqual({
      manifestDigest: "m1",
      correctionsDigest: "c1",
      sidecarDigest: "s1",
      generation: 3,
    });
  });

  it("reads the stamp BEFORE the digest it generates from", async () => {
    // Ordering is the correctness property, not an implementation detail: a
    // stamp taken after generation would claim the note reflects a version of
    // the source it was never shown, and the note would look current forever.
    const order: string[] = [];
    mockIngestCkoSource.mockResolvedValueOnce(okResult());
    mockCkoGetSource.mockImplementationOnce(async () => {
      order.push("stamp");
      return sourceResponse();
    });
    mockCkoDigest.mockImplementationOnce(async () => {
      order.push("digest");
      return windowedDigest();
    });
    await createNoteFromSources({
      repo: new Repo(memoryStore()),
      engine: new FakeEngine(),
      inputs: [{ kind: "youtube", url: "https://youtu.be/abc123XYZ_-" }],
    });
    expect(order).toEqual(["stamp", "digest"]);
  });

  it("stamps every generated block with genHash and stableKey (I-NC18/I-NC19)", async () => {
    mockIngestCkoSource.mockResolvedValueOnce(okResult());
    mockCkoDigest.mockResolvedValueOnce(windowedDigest());
    const repo = new Repo(memoryStore());
    const id = await createNoteFromSources({
      repo,
      engine: new FakeEngine(),
      inputs: [{ kind: "youtube", url: "https://youtu.be/abc123XYZ_-" }],
    });
    const note = await repo.getNote(id);
    expect(note!.blocks.length).toBeGreaterThan(0);
    expect(note!.blocks.every((b) => /^[0-9a-f]{64}$/.test(b.genHash ?? ""))).toBe(true);
    expect(note!.blocks.every((b) => !!b.stableKey)).toBe(true);
  });

  it("still stamps blocks when the stamp read fails (I-NC18 must not misfire)", async () => {
    // The failure mode this guards: an unstamped block is genHash-absent, and
    // I-NC18 reads that as user-authored and exempts it from regeneration
    // FOREVER. A transient media-worker blip must not silently freeze a note.
    mockIngestCkoSource.mockResolvedValueOnce(okResult());
    mockCkoGetSource.mockRejectedValueOnce(new Error("media-worker unreachable"));
    mockCkoDigest.mockResolvedValueOnce(windowedDigest());
    const repo = new Repo(memoryStore());
    const id = await createNoteFromSources({
      repo,
      engine: new FakeEngine(),
      inputs: [{ kind: "youtube", url: "https://youtu.be/abc123XYZ_-" }],
    });
    const note = await repo.getNote(id);
    expect(note!.blocks.every((b) => !!b.genHash)).toBe(true);
    // ...and the stamp is absent rather than fabricated ("unknown", not stale).
    expect(note).not.toHaveProperty("sourceStamp");
  });

  it("stamps blocks of a non-CKO note too, but gives it no sourceStamp", async () => {
    const repo = new Repo(memoryStore());
    const id = await createNoteFromSources({
      repo,
      engine: new FakeEngine(),
      inputs: [{ kind: "text", text: "Plants convert light into energy." }],
    });
    const note = await repo.getNote(id);
    expect(note!.blocks.every((b) => !!b.genHash && !!b.stableKey)).toBe(true);
    expect(note).not.toHaveProperty("sourceStamp");
  });

  it("flags a degraded (absent/unknown visual) source instead of accepting it silently", async () => {
    mockIngestCkoSource.mockResolvedValueOnce(
      okResult({ visualStatus: "absent", degraded: true }),
    );
    mockCkoDigest.mockResolvedValueOnce(windowedDigest());
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const jobs: boolean[] = [];
    const id = await createNoteFromSources({
      repo,
      engine,
      inputs: [{ kind: "youtube", url: "https://youtu.be/abc123XYZ_-" }],
      onProgress: (j) => jobs.push(!!j.files?.[0]?.degraded),
    });
    const note = await repo.getNote(id);
    expect(note!.sourceMeta?.visualStatus).toBe("absent");
    expect(jobs.some(Boolean)).toBe(true);
  });

  it("surfaces a failed CKO ingest as a per-file error, not a thrown crash, when another source succeeds", async () => {
    mockIngestCkoSource.mockRejectedValueOnce(new Error("ingest job failed"));
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const id = await createNoteFromSources({
      repo,
      engine,
      inputs: [
        { kind: "youtube", url: "https://youtu.be/bad" },
        { kind: "text", text: "still works" },
      ],
    });
    const note = await repo.getNote(id);
    expect(note).toBeTruthy(); // the text source still produced a note
  });

  it("surfaces an unavailable/unwindowed digest as an explicit per-file error, with no note persisted for that source (I-NC8)", async () => {
    mockIngestCkoSource.mockResolvedValueOnce(okResult());
    mockCkoDigest.mockRejectedValueOnce(new Error("source not found"));
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const jobs: (string | undefined)[] = [];
    await expect(
      createNoteFromSources({
        repo,
        engine,
        inputs: [{ kind: "youtube", url: "https://youtu.be/abc123XYZ_-" }],
        onProgress: (j) => jobs.push(j.files?.[0]?.error),
      }),
    ).rejects.toThrow();
    expect(jobs).toContain("source not found");
    const notes = await repo.listNotes();
    expect(notes).toHaveLength(0);
    expect(engine.completeCalls).toBe(0); // never reached generation without a groundable digest
  });

  it("throws when every source (CKO and non-CKO) fails", async () => {
    mockIngestCkoSource.mockRejectedValueOnce(new Error("ingest job failed"));
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    await expect(
      createNoteFromSources({
        repo,
        engine,
        inputs: [{ kind: "youtube", url: "https://youtu.be/bad" }],
      }),
    ).rejects.toThrow();
  });

  it("submits multiple CKO ingests concurrently, not sequentially (AC-28)", async () => {
    mockIngestCkoSource.mockReset();
    mockCkoDigest.mockResolvedValue(windowedDigest());
    // No real timers: each mock call returns a promise this test resolves by
    // hand, only after confirming ALL THREE were already called — proof this
    // is a Promise.all-style submission, not a sequential await-then-next
    // loop (which would only ever show one call at that checkpoint).
    const resolvers: Array<() => void> = [];
    mockIngestCkoSource.mockImplementation(
      (url) =>
        new Promise<CkoIngestResult>((resolve) => {
          resolvers.push(() => resolve(okResult({ sourceId: url, title: url })));
        }),
    );
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();

    const promise = createNoteFromSources({
      repo,
      engine,
      inputs: [
        { kind: "youtube", url: "https://youtu.be/aaaaaaaaaaa" },
        { kind: "youtube", url: "https://youtu.be/bbbbbbbbbbb" },
        { kind: "youtube", url: "https://youtu.be/ccccccccccc" },
      ],
    });

    // Drain pending microtasks so every concurrent branch reaches its
    // ingestCkoSource() call, without letting any real timer fire.
    for (let i = 0; i < 20; i++) await Promise.resolve();

    expect(mockIngestCkoSource).toHaveBeenCalledTimes(3);
    resolvers.forEach((r) => r());

    await promise;
    const notes = await repo.listNotes();
    expect(notes).toHaveLength(3);
    expect(new Set(notes.map((n) => n.sourceId)).size).toBe(3);
  });
});

describe("generateFlashcardsJob (P2-6, AC-32)", () => {
  it("submits a job, reports progress, persists cards, and reaches a done terminal state", async () => {
    const repo = new Repo(memoryStore());
    const engine = new FakeEngine();
    const note = makeNote();
    await repo.putNote(note);

    const statuses: string[] = [];
    const cards = await generateFlashcardsJob({
      repo,
      engine,
      note,
      onProgress: (j) => statuses.push(j.status),
    });

    expect(cards).toHaveLength(2);
    expect(statuses[0]).toBe("running");
    expect(statuses.at(-1)).toBe("done");
    expect(await repo.cardsFor(note.id)).toHaveLength(2);

    const jobs = await repo.listJobs();
    expect(jobs).toHaveLength(1);
    expect(jobs[0].stage).toBe("flashcards");
    expect(jobs[0].status).toBe("done");
    expect(jobs[0].noteId).toBe(note.id);
  });

  it("cancellation: aborting mid-call reports a Cancelled terminal state, rejects, and persists no cards", async () => {
    // An engine whose structured() never resolves on its own -- only the
    // abort signal settles it -- so the test can assert the abort actually
    // interrupted an in-flight call, not just a call that never started.
    class HangingEngine implements Engine {
      readonly mode = "cloud" as const;
      capabilities(): EngineCapabilities {
        return { chat: true, transcription: true, tts: true, embeddings: true };
      }
      async complete(): Promise<string> {
        return "";
      }
      structured<T>(opts: StructuredOptions<T>): Promise<T> {
        return new Promise<T>((_resolve, reject) => {
          opts.signal?.addEventListener("abort", () => {
            const err = new Error("The operation was aborted.");
            err.name = "AbortError";
            reject(err);
          });
        });
      }
      async transcribe(): Promise<TranscriptResult> {
        return { text: "", segments: [] };
      }
      async tts(): Promise<Blob> {
        return new Blob();
      }
      async embed(texts: string[]): Promise<number[][]> {
        return texts.map(() => []);
      }
      async validate(): Promise<void> {}
    }

    const repo = new Repo(memoryStore());
    const engine = new HangingEngine();
    const note = makeNote();
    await repo.putNote(note);
    const controller = new AbortController();

    const statuses: string[] = [];
    const promise = generateFlashcardsJob({
      repo,
      engine,
      note,
      onProgress: (j) => statuses.push(j.status),
      signal: controller.signal,
    });
    // Drain pending microtasks so execution actually reaches structured()'s
    // abort-listener registration before we abort -- otherwise the signal
    // fires before anything is listening and HangingEngine never settles.
    for (let i = 0; i < 20; i++) await Promise.resolve();
    controller.abort();

    await expect(promise).rejects.toThrow();
    expect(statuses.at(-1)).toBe("error");
    const jobs = await repo.listJobs();
    expect(jobs[0].status).toBe("error");
    expect(jobs[0].error).toBe("Cancelled");
    expect(await repo.cardsFor(note.id)).toHaveLength(0);
  });

  it("a non-cancellation failure reports the underlying error as the job's terminal state", async () => {
    class FailingEngine implements Engine {
      readonly mode = "cloud" as const;
      capabilities(): EngineCapabilities {
        return { chat: true, transcription: true, tts: true, embeddings: true };
      }
      async complete(): Promise<string> {
        return "";
      }
      async structured<T>(): Promise<T> {
        throw new Error("model unavailable");
      }
      async transcribe(): Promise<TranscriptResult> {
        return { text: "", segments: [] };
      }
      async tts(): Promise<Blob> {
        return new Blob();
      }
      async embed(texts: string[]): Promise<number[][]> {
        return texts.map(() => []);
      }
      async validate(): Promise<void> {}
    }

    const repo = new Repo(memoryStore());
    const engine = new FailingEngine();
    const note = makeNote();
    await repo.putNote(note);

    await expect(generateFlashcardsJob({ repo, engine, note })).rejects.toThrow(
      "model unavailable",
    );
    const jobs = await repo.listJobs();
    expect(jobs[0].status).toBe("error");
    expect(jobs[0].error).toBe("model unavailable");
    expect(await repo.cardsFor(note.id)).toHaveLength(0);
  });
});
