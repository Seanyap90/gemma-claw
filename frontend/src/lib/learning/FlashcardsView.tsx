/* Flashcards tab: generate spaced-repetition cards from the note's content and
   run a study session against them. Self-contained — owns its own load/
   generate/review flow against the repo + engine from useApp(). */

import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Layers,
  Loader2,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import { useApp } from "../app";
import { contentFor } from "../generation";
import { generateFlashcardsJob } from "./generation";
import { ckoRunCapability, ckoPollCapabilityRun } from "../cko/client";
import { stampGeneratedCards } from "../generation/identity";
import { uuid } from "../ids";
import { newCardState, bucketOf, reviewCard, studyOrder, type Rating } from "./fsrs";
import { JobProgress } from "../../components/JobProgress";
import type { Flashcard, Job, Note } from "../types";

const RATINGS: { rating: Rating; label: string; className: string }[] = [
  {
    rating: "again",
    label: "Again",
    className: "bg-danger-soft text-danger-ink hover:opacity-90",
  },
  {
    rating: "hard",
    label: "Hard",
    className: "bg-callout-bg text-callout-ink hover:opacity-90",
  },
  {
    rating: "good",
    label: "Good",
    className: "bg-accent-soft text-ink hover:opacity-90",
  },
  {
    rating: "easy",
    label: "Easy",
    className: "bg-success-soft text-ink hover:opacity-90",
  },
];

/* Cards currently due, in the priority order a study session should present
   them (new -> learning/relearning -> review, soonest due first). */
function dueQueueOf(cards: Flashcard[]): Flashcard[] {
  const now = Date.now();
  return studyOrder(cards, now).filter((c) => c.due <= now);
}

export default function FlashcardsView({ note }: { note: Note }) {
  const { repo, engine } = useApp();

  const [loaded, setLoaded] = useState(false);
  const [cards, setCards] = useState<Flashcard[]>([]);
  // P2-6/AC-32: generation is a Job (like note creation), not a bare
  // boolean+string pair — this is what makes progress observable and
  // cancellation possible instead of an opaque awaited promise.
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  /* §7.4 (NITRO-CKO-BACKLOG.md): "Review cards (FSRS): unavailable" during a
     media-worker outage must be a stated outage, not an eternal spinner
     (indistinguishable from a slow load) or, once `loaded` flips without
     ever getting cards, a "Generate flashcards" prompt that's actively wrong
     -- it isn't that this note has zero cards, it's that the read failed.
     Kept separate from `error` (generation-attempt failures) for the same
     reason Dashboard/NoteView keep their own outage state separate: this
     effect resets `error` on every note switch, which would silently clear
     an outage banner set by an unrelated later action. */
  const [outage, setOutage] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const generating = job?.status === "running" || job?.status === "queued";

  const [flipped, setFlipped] = useState(false);
  const [sessionTotal, setSessionTotal] = useState(0);
  /* Set only while replaying a finished session via "Study again" — a fixed
     snapshot walked by index, ignoring due dates entirely. Null = normal
     due-driven session. */
  const [cycleQueue, setCycleQueue] = useState<Flashcard[] | null>(null);
  const [cycleIndex, setCycleIndex] = useState(0);

  // Load this note's cards whenever the note changes; abandon any in-flight
  // generation for the note we're leaving rather than let it keep running
  // (and possibly overwrite this note's cards) unobserved in the background.
  useEffect(() => {
    let alive = true;
    setLoaded(false);
    setError(null);
    setOutage(null);
    setJob(null);
    abortRef.current?.abort();
    abortRef.current = null;
    setFlipped(false);
    setCycleQueue(null);
    setCycleIndex(0);
    if (!repo) return;
    (async () => {
      try {
        const cs = await repo.cardsFor(note.id);
        if (!alive) return;
        setCards(cs);
        setSessionTotal(dueQueueOf(cs).length);
        setLoaded(true);
      } catch (e) {
        if (!alive) return;
        setOutage(e instanceof Error ? e.message : "Can't reach the server.");
      }
    })();
    return () => {
      alive = false;
    };
  }, [repo, note.id]);

  // Abort a still-running generation if the component itself unmounts
  // (navigating away entirely, not just switching notes).
  useEffect(() => () => abortRef.current?.abort(), []);

  const content = contentFor(note);
  const isEmpty = !content.trim();

  // Recomputed fresh from `cards` every render: as reviewed cards' due dates
  // move into the future they naturally fall out of this queue, so the next
  // due card just appears without any extra bookkeeping.
  const dueQueue = useMemo(() => dueQueueOf(cards), [cards]);
  const counts = useMemo(() => {
    const c = { new: 0, learning: 0, mastered: 0 };
    for (const card of cards) c[bucketOf(card)]++;
    return c;
  }, [cards]);

  const current: Flashcard | undefined = cycleQueue
    ? cycleQueue[cycleIndex]
    : dueQueue[0];
  const sessionActive = cycleQueue
    ? cycleIndex < cycleQueue.length
    : dueQueue.length > 0;
  const reviewedSoFar = cycleQueue
    ? cycleIndex
    : Math.max(0, sessionTotal - dueQueue.length);

  async function handleGenerate() {
    if (!repo) return;
    setError(null);
    setJob(null);
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      let result: Flashcard[];

      if (note.sourceId) {
        setJob({ id: "cap-run", noteId: note.id, label: note.title, stage: "flashcards", status: "running", progress: 0, message: "Generating flashcards…", createdAt: Date.now(), updatedAt: Date.now() });
        const { run_id } = await ckoRunCapability("generate_flashcards", note.sourceId, { trial: true });
        const run = await ckoPollCapabilityRun(run_id, controller.signal);
        if (run.state === "failed" || run.state === "cancelled") {
          throw new Error(run.error ?? "Capability run failed.");
        }
        interface CapCard { front: string; back: string; topic: string; source_id?: string; content_type?: string; chunk_index?: number; frame_path?: string | null; verbatim?: boolean }
        const output = run.output as { cards: CapCard[] } | null;
        if (!output?.cards) throw new Error("No cards in capability output.");
        result = stampGeneratedCards(output.cards.map((c) => ({
          id: uuid(),
          noteId: note.id,
          front: c.front,
          back: c.back,
          topic: c.topic || "General",
          sourceId: c.source_id,
          contentType: c.content_type,
          chunkIndex: c.chunk_index,
          framePath: c.frame_path,
          verbatim: c.verbatim,
          ...newCardState(),
        })));
        await repo.putCards(result);
        setJob((j) => j ? { ...j, status: "done", progress: 1, message: "Done", updatedAt: Date.now() } : j);
      } else {
        if (!engine) {
          setError("Set up your engine in Settings first.");
          return;
        }
        result = await generateFlashcardsJob({
          repo,
          engine,
          note,
          onProgress: setJob,
          signal: controller.signal,
        });
      }

      setCards(result);
      setSessionTotal(dueQueueOf(result).length);
      setCycleQueue(null);
      setCycleIndex(0);
      setFlipped(false);
    } catch (err) {
      if (!controller.signal.aborted) {
        setJob((j) => j ? { ...j, status: "error", message: err instanceof Error ? err.message : "Failed", error: err instanceof Error ? err.message : "Failed", updatedAt: Date.now() } : j);
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
    }
  }

  function handleCancel() {
    abortRef.current?.abort();
  }

  async function handleRate(rating: Rating) {
    if (!current || !repo) return;
    const updated = reviewCard(current, rating);
    await repo.putCard(updated);
    setCards((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
    if (cycleQueue) setCycleIndex((i) => i + 1);
    setFlipped(false);
  }

  function handleStudyAgain() {
    const q = studyOrder(cards);
    setCycleQueue(q);
    setCycleIndex(0);
    setSessionTotal(q.length);
    setFlipped(false);
  }

  return (
    <div className="px-4 py-6 sm:px-8 lg:px-16 lg:py-12">
      <div className="text-center">
        <h1 className="font-display text-2xl font-bold sm:text-3xl lg:text-4xl">
          Welcome to Flashcards
        </h1>
        <p className="mt-2 text-ink-faint">Study your notes with spaced repetition.</p>
      </div>

      {isEmpty && loaded && cards.length === 0 ? (
        /* Empty body AND no cards to review: nothing to generate from and
           nothing to study. A bodyless note that DOES have cards (e.g. a blank
           note you captured chat answers into) falls through to the study
           session below -- isEmpty only blocks generating from the body, never
           reviewing cards that already exist. */
        <div className="mx-auto mt-10 max-w-4xl rounded-card bg-callout-bg p-6">
          <div className="flex items-center gap-3">
            <AlertCircle className="size-5 text-callout-ink" />
            <span className="font-display font-bold">Document is empty!</span>
          </div>
          <p className="mt-3 pl-8 text-ink-dim">
            Add some notes to your document to generate flashcards. Flashcards
            are created based on the notes in your document.
          </p>
        </div>
      ) : outage ? (
        <div data-testid="flashcards-outage" className="mx-auto mt-16 max-w-md text-center">
          <p className="font-display text-lg font-semibold text-ink-dim">
            Can't reach the server
          </p>
          <p className="mt-1 text-sm text-ink-faint">
            This note's flashcards are stored on the server and can't be
            loaded while it's unreachable. Nothing has been lost — try again
            once the connection is back.
          </p>
        </div>
      ) : !loaded ? (
        <div data-testid="flashcards-loading" className="mt-16 flex justify-center text-ink-faint">
          <Loader2 className="size-6 animate-spin" />
        </div>
      ) : cards.length === 0 ? (
        <div data-testid="flashcards-empty" className="mx-auto mt-16 max-w-md text-center">
          {generating || job?.status === "error" ? (
            <div data-testid="flashcards-job-progress" className="rounded-card border border-edge bg-card p-6 text-left shadow-soft">
              <JobProgress
                icon={<Sparkles className="size-5 text-accent" />}
                title={
                  job?.status === "error"
                    ? "Flashcard generation failed"
                    : "Generating flashcards"
                }
                message={job?.message ?? "Generating flashcards…"}
                percent={null}
                error={
                  job?.status === "error"
                    ? job.error ?? "Could not generate flashcards. Please try again."
                    : null
                }
                onRetry={handleGenerate}
                onCancel={generating ? handleCancel : undefined}
              />
            </div>
          ) : (
            <button
              data-testid="flashcards-generate"
              onClick={handleGenerate}
              className="mx-auto flex items-center gap-2 rounded-xl bg-accent px-6 py-3 font-display font-bold text-white transition hover:bg-accent-hover"
            >
              <Sparkles className="size-4" />
              Generate flashcards
            </button>
          )}
          {error && (
            <div className="mt-4 flex w-full items-start gap-2 rounded-xl bg-danger-soft px-4 py-3 text-left text-sm text-danger-ink">
              <AlertCircle className="mt-0.5 size-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}
        </div>
      ) : (
        <div className="mx-auto mt-8 max-w-2xl">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-2">
              <Pill label="New" count={counts.new} className="text-ink-dim" testId="flashcards-count-new" />
              <Pill label="Learning" count={counts.learning} className="text-callout-ink" testId="flashcards-count-learning" />
              <Pill label="Mastered" count={counts.mastered} className="text-green-600" testId="flashcards-count-mastered" />
            </div>
            {/* Regenerate reads the note body; a bodyless note (e.g. a blank
                note holding only captured chat cards) has nothing to regenerate
                from, so hide it there rather than let it append junk cards. */}
            {!isEmpty && (
              <button
                data-testid="flashcards-regenerate"
                onClick={generating ? handleCancel : handleGenerate}
                className="flex items-center gap-1.5 rounded-lg border border-edge px-3 py-1.5 text-xs font-semibold text-ink-dim shadow-soft hover:bg-card-hover hover:text-ink"
              >
                {generating ? (
                  <Loader2 className="size-3.5 animate-spin" />
                ) : (
                  <RefreshCw className="size-3.5" />
                )}
                {generating ? "Cancel" : "Regenerate"}
              </button>
            )}
          </div>

          {(error || (job?.status === "error" && job.error)) && (
            <div className="mt-4 flex items-start gap-2 rounded-xl bg-danger-soft px-4 py-3 text-sm text-danger-ink">
              <AlertCircle className="mt-0.5 size-4 shrink-0" />
              <span>{error || job?.error}</span>
            </div>
          )}

          <div className="mt-8">
            {current && sessionActive ? (
              <>
                <p data-testid="flashcards-card-counter" className="mb-3 text-center text-sm font-semibold text-ink-faint">
                  Card {reviewedSoFar + 1} of {sessionTotal}
                </p>
                <button
                  data-testid="flashcards-card"
                  onClick={() => setFlipped((f) => !f)}
                  className="flex min-h-56 w-full flex-col items-center justify-center gap-4 rounded-card border border-edge bg-card p-6 text-center shadow-soft transition hover:shadow-md lg:min-h-64 lg:p-10"
                >
                  <span data-testid="flashcards-card-side" className="text-xs font-semibold uppercase tracking-wide text-ink-faint">
                    {flipped ? "Answer" : "Question"}
                  </span>
                  <p className="font-display text-lg font-semibold break-words text-ink lg:text-xl">
                    {flipped ? current.back : current.front}
                  </p>
                  {!flipped && (
                    <p className="text-xs text-ink-faint">Click to reveal answer</p>
                  )}
                </button>

                {flipped && (
                  <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
                    {RATINGS.map(({ rating, label, className }) => (
                      <button
                        key={rating}
                        data-testid={`flashcards-rate-${rating}`}
                        onClick={() => handleRate(rating)}
                        className={`rounded-xl px-4 py-2.5 font-display text-sm font-bold transition ${className}`}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                )}
              </>
            ) : (
              <div className="flex flex-col items-center gap-4 py-12 text-center">
                <Layers className="size-8 text-accent" />
                <p className="font-display text-2xl font-bold">
                  You're all caught up! 🎉
                </p>
                <p className="text-ink-dim">No cards are due for review right now.</p>
                <button
                  data-testid="flashcards-study-again"
                  onClick={handleStudyAgain}
                  className="rounded-xl bg-accent px-6 py-3 font-display text-sm font-bold text-white hover:bg-accent-hover"
                >
                  Study again
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function Pill({
  label,
  count,
  className,
  testId,
}: {
  label: string;
  count: number;
  className: string;
  testId?: string;
}) {
  return (
    <div className="flex items-center gap-1.5 rounded-full border border-edge bg-card px-3 py-1 text-xs font-semibold shadow-soft">
      <span data-testid={testId} className={className}>{count}</span>
      <span className="text-ink-faint">{label}</span>
    </div>
  );
}
