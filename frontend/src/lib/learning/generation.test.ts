/* Flashcard generation + mergeCards regeneration semantics. Moved from
   lib/generation/generation.test.ts and lib/generation/regenerate.test.ts
   under FLASHCARDS-BACKEND-SEPARATION.md Phase 1-3. */
import { describe, expect, it, vi } from "vitest";
import type {
  Engine,
  EngineCapabilities,
  CompletionOptions,
  StructuredOptions,
  TranscriptResult,
} from "../engine/types";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import type { Flashcard, Note } from "../types";
import { uuid, now } from "../ids";
import { stampGeneratedCards } from "../generation/identity";
import { ckoDigest } from "../cko/client";
import {
  generateFlashcards,
  generateFlashcardsFromText,
  generateFlashcardsJob,
  mergeCards,
} from "./generation";

vi.mock("../cko/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../cko/client")>()),
  ckoDigest: vi.fn(),
}));
const mockCkoDigest = vi.mocked(ckoDigest);

/* A deterministic in-memory engine keyed by structured schemaName; small
   enough to duplicate here rather than share a fixture across the vertical
   boundary. */
class FakeEngine implements Engine {
  readonly mode = "cloud" as const;
  calls: string[] = [];
  capabilities(): EngineCapabilities {
    return { chat: true, transcription: true, tts: true, embeddings: true };
  }
  async complete(_opts: CompletionOptions): Promise<string> {
    return "";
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

const card = (over: Partial<Flashcard> = {}): Flashcard => ({
  id: "c1",
  noteId: "n1",
  front: "Q?",
  back: "A.",
  topic: "General",
  due: 0,
  stability: 0,
  difficulty: 0,
  reps: 0,
  lapses: 0,
  state: "new",
  ...over,
});

describe("generateFlashcards", () => {
  it("runs two phases and seeds FSRS state", async () => {
    const engine = new FakeEngine();
    const cards = await generateFlashcards(engine, makeNote());
    expect(engine.calls).toEqual(["topics", "flashcards"]);
    expect(cards).toHaveLength(2);
    expect(cards[0].state).toBe("new");
    expect(cards[0].noteId).toBeTruthy();
  });

  it("CR-SPEC A-6: non-CKO flashcards carry no provenance (CKO cards flow through the capability API)", async () => {
    const engine = new FakeEngine();
    const cards = await generateFlashcards(engine, makeNote());
    expect(mockCkoDigest).not.toHaveBeenCalled();
    expect(cards.every((c) => c.verbatim === undefined && c.sourceId === undefined)).toBe(true);
  });
});

describe("generateFlashcardsFromText (#1 capture loop)", () => {
  it("runs the two-phase generator over a text blob and files cards under the given noteId", async () => {
    const engine = new FakeEngine();
    const cards = await generateFlashcardsFromText(engine, "Q: what?\n\nA: light.", "note-x");
    expect(engine.calls).toEqual(["topics", "flashcards"]);
    expect(cards).toHaveLength(2);
    expect(cards.every((c) => c.noteId === "note-x")).toBe(true);
    expect(cards[0].state).toBe("new");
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

describe("mergeCards", () => {
  const triple = { sourceId: "src1", contentType: "transcript" as const, chunkIndex: 4, verbatim: true };

  it("AC-10: scheduling survives regeneration for a matched card", () => {
    const [oldCard] = stampGeneratedCards([card({ id: "old", front: "Old front?", ...triple })]);
    const reviewed: Flashcard = { ...oldCard, due: 12345, stability: 9, difficulty: 3, reps: 5, lapses: 1, lastReview: 999, state: "review" };

    const newCards = [card({ id: "new", front: "New front?", back: "New back.", ...triple })];
    const merged = mergeCards([reviewed], newCards);

    expect(merged).toHaveLength(1);
    expect(merged[0].front).toBe("New front?"); // content: from the new generation
    expect(merged[0].id).toBe("old");
    expect(merged[0]).toMatchObject({ due: 12345, stability: 9, difficulty: 3, reps: 5, lapses: 1, lastReview: 999, state: "review" });
  });

  it("retires an unmatched old card instead of deleting it", () => {
    const [oldCard] = stampGeneratedCards([card({ id: "old", ...triple })]);
    const merged = mergeCards([oldCard], []);
    expect(merged).toHaveLength(1);
    expect(merged[0].id).toBe("old");
    expect(merged[0].retiredAt).toBeTypeOf("number");
  });

  it("retires a card whose triple never resolved (no stableKey)", () => {
    const unkeyed = card({ id: "unkeyed" }); // no sourceId/contentType/chunkIndex
    const merged = mergeCards([unkeyed], []);
    expect(merged[0].retiredAt).toBeTypeOf("number");
  });

  it("a new unmatched card is added as-is", () => {
    const merged = mergeCards([], [card({ id: "brand-new", ...triple })]);
    expect(merged).toHaveLength(1);
    expect(merged[0].retiredAt).toBeUndefined();
  });

  it("#1 capture loop: a chat-captured card survives regeneration untouched (not retired)", () => {
    // origin:"chat" cards carry no provenance key, so a body rerun must not
    // retire them the way it retires any other unmatched keyless old card.
    const captured = card({ id: "cap", origin: "chat", reps: 3, state: "review" });
    const merged = mergeCards([captured], [card({ id: "new", ...triple })]);

    const survivor = merged.find((c) => c.id === "cap");
    expect(survivor).toBeDefined();
    expect(survivor!.retiredAt).toBeUndefined();
    expect(survivor!).toMatchObject({ reps: 3, state: "review", origin: "chat" });
  });

  it("re-matching un-retires a previously retired card", () => {
    const [oldCard] = stampGeneratedCards([card({ id: "old", ...triple })]);
    const retired = { ...oldCard, retiredAt: Date.now() - 1000 };
    const newCards = [card({ id: "new", ...triple })];
    const merged = mergeCards([retired], newCards);
    expect(merged[0].retiredAt).toBeUndefined();
  });
});
