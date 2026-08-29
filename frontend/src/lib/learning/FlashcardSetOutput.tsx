/* Renderer for capability outputs shaped like a flashcard set. Extracted
   from NoteCapabilities.tsx under FLASHCARDS-BACKEND-SEPARATION.md Phase 1-1.
   Phase 2-2 converts NoteCapabilities' typed-output branch into a renderer
   registry, at which point this module registers itself and NoteCapabilities
   stops naming the vertical. */

export function FlashcardSetOutput({ output }: { output: unknown }) {
  const cards = ((output as Record<string, unknown>).cards as { front: string; back: string; topic?: string }[]) ?? [];
  if (cards.length === 0) return <p className="text-sm text-ink-faint">No cards generated.</p>;
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold text-ink-dim">{cards.length} card{cards.length !== 1 ? "s" : ""}</p>
      {cards.map((c, i) => (
        <div key={i} className="rounded-lg border border-edge bg-card/50 px-3 py-2">
          <p className="text-sm font-semibold text-ink">{c.front}</p>
          <p className="mt-1 text-sm text-ink-dim">{c.back}</p>
          {c.topic && <p className="mt-0.5 text-xs text-ink-faint">{c.topic}</p>}
        </div>
      ))}
    </div>
  );
}
