/* Cross-note Review: one study session over EVERY due card across the whole
   library, regardless of which note a card belongs to. The per-note Flashcards
   tab is for focused, single-topic drilling; this is the daily "what's due
   everywhere" maintenance habit that actually fights forgetting (and where
   chat-captured cards -- scattered across whatever note grounded them -- all
   surface together).

   Pure view over existing machinery: repo.allCards() + fsrs.dueQueue +
   reviewCard, the same engine the per-note tab uses. No generation here --
   Review only studies cards; it never makes them. */

import { useEffect, useMemo, useState } from "react";
import { GraduationCap, Loader2 } from "lucide-react";
import { useApp } from "../app";
import { dueQueue, reviewCard, type Rating } from "./fsrs";
import type { Flashcard } from "../types";

const RATINGS: { rating: Rating; label: string; className: string }[] = [
  { rating: "again", label: "Again", className: "bg-danger-soft text-danger-ink hover:opacity-90" },
  { rating: "hard", label: "Hard", className: "bg-callout-bg text-callout-ink hover:opacity-90" },
  { rating: "good", label: "Good", className: "bg-accent-soft text-ink hover:opacity-90" },
  { rating: "easy", label: "Easy", className: "bg-success-soft text-ink hover:opacity-90" },
];

export default function ReviewView() {
  const { repo } = useApp();
  const [loaded, setLoaded] = useState(false);
  const [outage, setOutage] = useState<string | null>(null);
  const [cards, setCards] = useState<Flashcard[]>([]);
  const [noteTitles, setNoteTitles] = useState<Record<string, string>>({});
  const [flipped, setFlipped] = useState(false);
  /* Fixed at load so the counter's denominator doesn't shrink as cards leave
     the due queue during the session (same posture as FlashcardsView). */
  const [sessionTotal, setSessionTotal] = useState(0);

  useEffect(() => {
    let alive = true;
    if (!repo) return;
    (async () => {
      try {
        const [all, notes] = await Promise.all([repo.allCards(), repo.listNotes()]);
        if (!alive) return;
        // allCards() deliberately includes retired cards (snapshot fidelity);
        // a review session must exclude them, like repo.cardsFor does per-note.
        const live = all.filter((c) => c.retiredAt == null);
        setCards(live);
        setSessionTotal(dueQueue(live).length);
        setNoteTitles(Object.fromEntries(notes.map((n) => [n.id, n.title])));
        setLoaded(true);
      } catch (e) {
        if (!alive) return;
        setOutage(e instanceof Error ? e.message : "Can't reach the server.");
      }
    })();
    return () => {
      alive = false;
    };
  }, [repo]);

  // Recomputed every render: as reviewed cards' due dates move into the future
  // they fall out of the queue and the next card appears (no extra bookkeeping).
  const queue = useMemo(() => dueQueue(cards), [cards]);
  const current: Flashcard | undefined = queue[0];
  const reviewedSoFar = Math.max(0, sessionTotal - queue.length);

  async function handleRate(rating: Rating) {
    if (!current || !repo) return;
    const updated = reviewCard(current, rating);
    await repo.putCard(updated);
    setCards((prev) => prev.map((c) => (c.id === updated.id ? updated : c)));
    setFlipped(false);
  }

  return (
    <div className="px-4 py-6 sm:px-8 lg:px-16 lg:py-12">
      <div className="text-center">
        <h1 className="font-display text-2xl font-bold sm:text-3xl lg:text-4xl">Review</h1>
        <p className="mt-2 text-ink-faint">
          Everything due across your library, in one place.
        </p>
      </div>

      {outage ? (
        <div data-testid="review-outage" className="mx-auto mt-16 max-w-md text-center">
          <p className="font-display text-lg font-semibold text-ink-dim">Can't reach the server</p>
          <p className="mt-1 text-sm text-ink-faint">
            Your cards are stored on the server and can't be loaded while it's
            unreachable. Nothing has been lost — try again once the connection is back.
          </p>
        </div>
      ) : !loaded ? (
        <div data-testid="review-loading" className="mt-16 flex justify-center text-ink-faint">
          <Loader2 className="size-6 animate-spin" />
        </div>
      ) : (
        <div className="mx-auto mt-8 max-w-2xl">
          {current ? (
            <>
              <p data-testid="review-card-counter" className="mb-3 text-center text-sm font-semibold text-ink-faint">
                Card {reviewedSoFar + 1} of {sessionTotal}
              </p>
              <button
                data-testid="review-card"
                onClick={() => setFlipped((f) => !f)}
                className="flex min-h-56 w-full flex-col items-center justify-center gap-4 rounded-card border border-edge bg-card p-6 text-center shadow-soft transition hover:shadow-md lg:min-h-64 lg:p-10"
              >
                <span className="text-xs font-semibold uppercase tracking-wide text-ink-faint">
                  {flipped ? "Answer" : "Question"}
                </span>
                <p className="font-display text-lg font-semibold break-words text-ink lg:text-xl">
                  {flipped ? current.back : current.front}
                </p>
                {noteTitles[current.noteId] && (
                  <span data-testid="review-card-source" className="text-xs text-ink-faint">
                    from: {noteTitles[current.noteId]}
                  </span>
                )}
                {!flipped && <p className="text-xs text-ink-faint">Click to reveal answer</p>}
              </button>

              {flipped && (
                <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
                  {RATINGS.map(({ rating, label, className }) => (
                    <button
                      key={rating}
                      data-testid={`review-rate-${rating}`}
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
            <div data-testid="review-empty" className="flex flex-col items-center gap-4 py-12 text-center">
              <GraduationCap className="size-8 text-accent" />
              <p className="font-display text-2xl font-bold">You're all caught up! 🎉</p>
              <p className="text-ink-dim">Nothing is due for review across your library right now.</p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
