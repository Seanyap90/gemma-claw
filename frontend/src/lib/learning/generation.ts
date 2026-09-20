/* Flashcard-generation entry points and the mergeCards regeneration rule.
   Moved out of `lib/generation/` under FLASHCARDS-BACKEND-SEPARATION.md
   Phase 1-3: the generic pipeline keeps note/title generation and job
   orchestration; flashcard specifics live here as a vertical-supplied handler.
   Wired into pipeline.ts's job orchestration via a direct call for now;
   Phase 2 converts that into a stage-handler registry. */

import type { Engine } from "../engine/types";
import { EngineError } from "../engine/types";
import type { Repo } from "../db";
import type { Flashcard, Job, Note } from "../types";
import { uuid, now } from "../ids";
import { capTokens } from "../generation/chunk";
import { stampGeneratedCards, cardStableKeys } from "../generation/identity";
import { plainText } from "../markdown";
import {
  flashcardsSchema,
  flashcardsSystem,
  topicsSchema,
  topicsSystem,
} from "../prompts";
import { newCardState } from "./fsrs";

/* Token budget for card grounding. Study tools generate from the note body
   (like Turbo), which is far smaller than a raw transcript; fall back to raw
   source only for a note with no body. Kept here rather than shared with
   chat's budget so the two can evolve independently -- chat's grounding is
   `chatAnswer`'s concern, not this module's. */
const STUDY_TOKENS = 8000;

function cardsStudyContent(note: Note): string {
  const body = plainText(note.blocks);
  const base = body.trim() ? body : note.sourceText;
  return capTokens(base, STUDY_TOKENS);
}

/* ---- Generation: two-phase (topics, then cards) ------------------------- */

/* The two-phase (topics -> cards) generator over an arbitrary text blob,
   filed under `noteId`. Both the note path (generateFlashcards below) and the
   chat-capture path (CaptureToReviewButton, which tags its cards origin:"chat")
   go through here -- one mechanism at two call sites, not two copies of the
   round-trip pair.

   CR-SPEC A-6: this client-side path is non-CKO. CKO-backed flashcards flow
   through POST /capabilities/generate_flashcards/run, whose deterministic
   provenance_for_cards stage handles server-side provenance. A blob with no
   source_id and no CKO chunks to match against leaves I-NC6's provenance triple
   absent (a valid absent state, I-NC6). */
export async function generateFlashcardsFromText(
  engine: Engine,
  text: string,
  noteId: string,
  signal?: AbortSignal,
): Promise<Flashcard[]> {
  const content = capTokens(text, STUDY_TOKENS);
  const { topics } = await engine.structured<{ topics: string[] }>({
    system: topicsSystem,
    messages: [{ role: "user", content }],
    schema: topicsSchema as unknown as Record<string, unknown>,
    schemaName: "topics",
    tier: "fast",
    signal,
  });
  const { cards } = await engine.structured<{
    cards: { front: string; back: string; topic: string }[];
  }>({
    system: flashcardsSystem(topics.length ? topics : ["General"]),
    messages: [{ role: "user", content }],
    schema: flashcardsSchema as unknown as Record<string, unknown>,
    schemaName: "flashcards",
    tier: "strong",
    signal,
  });
  return stampGeneratedCards(cards.map((c) => ({
    id: uuid(),
    noteId,
    front: c.front,
    back: c.back,
    topic: c.topic || "General",
    ...newCardState(),
  })));
}

export async function generateFlashcards(
  engine: Engine,
  note: Note,
  signal?: AbortSignal,
): Promise<Flashcard[]> {
  return generateFlashcardsFromText(engine, cardsStudyContent(note), note.id, signal);
}

/* ---- Job orchestration for flashcard generation ------------------------- */

export type FlashcardsJobProgressCb = (job: Job) => void;

export interface GenerateFlashcardsJobOptions {
  repo: Repo;
  engine: Engine;
  note: Note;
  onProgress?: FlashcardsJobProgressCb;
  signal?: AbortSignal;
}

/* Flashcard generation as a job (P2-6, NITRO-CKO-BACKLOG.md; ADR-2 as amended,
   AC-32/F-38). Unlike note creation, this call previously had no Job at all:
   two sequential model round trips (88-267 s, F-38's measurement) awaited
   directly by the UI, with no persisted state, no observable progress and no
   way to cancel. Reuses the same Job type/store/JobStage ("flashcards", still
   reserved in types.ts until Phase 2 makes it a registered stage) rather than
   inventing a second progress model -- reconcileJobs in pipeline.ts recovers
   a job of any stage left "running" after a crash, so that half of ADR-2
   needs no change. No percent: like createNoteFromSources's "notes" stage,
   the two round trips inside generateFlashcards aren't independently
   observable, and a fabricated bar would misrepresent progress it does not
   have. */
export async function generateFlashcardsJob(
  opts: GenerateFlashcardsJobOptions,
): Promise<Flashcard[]> {
  const { repo, engine, note, onProgress, signal } = opts;

  let job: Job = {
    id: uuid(),
    noteId: note.id,
    label: note.title,
    stage: "flashcards",
    status: "running",
    progress: 0,
    message: "Generating flashcards…",
    createdAt: now(),
    updatedAt: now(),
  };
  const emit = async (patch: Partial<Job>) => {
    job = { ...job, ...patch, updatedAt: now() };
    await repo.putJob(job);
    onProgress?.(job);
  };
  await emit({});

  try {
    const cards = await generateFlashcards(engine, note, signal);
    await emit({ message: "Saving flashcards…" });
    await repo.putCards(cards);
    await emit({ status: "done", progress: 1, message: "Done" });
    return cards;
  } catch (err) {
    // signal.aborted, not the error's shape, is the source of truth for
    // "was this cancelled" -- an aborted fetch surfaces as a native
    // AbortError, but one aborted during resilient.ts's backoff sleep
    // surfaces as EngineError("Cancelled", "network") instead (see
    // openai.ts/anthropic.ts/openrouter.ts/local.ts's shared comment on this).
    const cancelled = signal?.aborted ?? false;
    await emit({
      status: "error",
      message: cancelled ? "Cancelled" : "Flashcard generation failed.",
      error: cancelled
        ? "Cancelled"
        : err instanceof EngineError || err instanceof Error
          ? err.message
          : "Flashcard generation failed.",
    });
    throw err;
  }
}

/* ---- Regeneration merge (I-NC9) ---------------------------------------- */

/** I-NC9: merges freshly generated cards with a note's existing ones, matched
 *  by `cardStableKeys` (the provenance triple + ordinal). A matched card
 *  keeps every scheduling field (and `id`) from the OLD card -- so its FSRS
 *  history survives (AC-10) -- and takes content fields from the NEW card. A
 *  new card with no match is a genuinely new card. An old card with no match,
 *  including one whose triple never resolved (`stableKey` absent -- I-NC9:
 *  "an absent key never auto-matches"), is retired rather than deleted, by
 *  setting `retiredAt` if not already set.
 *
 *  #1 capture loop exception: a chat-captured card (`origin: "chat"`) is
 *  regeneration-invisible -- it was never generated from this note's body, so
 *  a body rerun must neither match nor retire it. It is passed through
 *  untouched, keeping its FSRS history and staying in the returned set. */
export function mergeCards(oldCards: Flashcard[], newCards: Flashcard[]): Flashcard[] {
  const oldKeys = cardStableKeys(oldCards);
  const oldByKey = new Map<string, Flashcard>();
  oldKeys.forEach((k, i) => {
    if (k != null) oldByKey.set(k, oldCards[i]);
  });

  const stampedNew = stampGeneratedCards(newCards);
  const matchedOldKeys = new Set<string>();
  const merged = stampedNew.map((nc) => {
    const old = nc.stableKey != null ? oldByKey.get(nc.stableKey) : undefined;
    if (!old) return nc;
    matchedOldKeys.add(nc.stableKey!);
    return {
      ...nc,
      id: old.id,
      due: old.due,
      stability: old.stability,
      difficulty: old.difficulty,
      reps: old.reps,
      lapses: old.lapses,
      lastReview: old.lastReview,
      state: old.state,
      retiredAt: undefined, // a card matched again is back in use
    };
  });

  // Chat-captured cards are excluded from matching AND retirement: passed
  // through untouched so a body regeneration leaves them exactly as they were.
  const preserved = oldCards.filter((c) => c.origin === "chat");

  const retired = oldCards
    .filter(
      (c, i) =>
        c.origin !== "chat" &&
        (oldKeys[i] == null || !matchedOldKeys.has(oldKeys[i]!)) &&
        c.retiredAt == null,
    )
    .map((c) => ({ ...c, retiredAt: Date.now() }));

  return [...merged, ...retired, ...preserved];
}
