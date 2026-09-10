/* Learning vertical bootstrap. Importing this module wires the vertical's
   registrations into the substrate's registries — nothing else in the
   vertical has module-scope side effects; without this bootstrap, none of
   the registries below know the vertical exists.

   FLASHCARDS-BACKEND-SEPARATION.md Phase 2 (ADR-28): a single entry-point
   the substrate imports once, so the boundary allow-list shrinks to exactly
   this file (and its transitive dependency inside app bootstrap).

   Extraction-readiness (spec §5 acceptance): deleting `src/lib/learning/`
   produces a compile error at this file's import site and nowhere deeper. */

import { lazy, Suspense } from "react";
import { Layers } from "lucide-react";
import type { Repo } from "../db";
import type { Flashcard, Note } from "../types";
import { registerOutputRenderer } from "../cko/outputRenderers";
import { registerSnapshotContributor } from "../artifacts/snapshot";
import { registerNoteView } from "../noteViewRegistry";
import { FlashcardSetOutput } from "./FlashcardSetOutput";

/* Lazy-loaded so `import "./index"` at test setup / bootstrap doesn't drag
   the entire FlashcardsView + its useApp/repo transitive graph (which reads
   localStorage on module init) into a Node vitest environment that has no
   window. React.lazy defers the import until the component actually mounts,
   at which point a jsdom or real DOM is available. */
const FlashcardsViewLazy = lazy(() => import("./FlashcardsView"));

function FlashcardsViewMount({ note }: { note: Note }) {
  return (
    <Suspense fallback={null}>
      <FlashcardsViewLazy note={note} />
    </Suspense>
  );
}

/* 2-2: renderer for capability outputs shaped like a flashcard set. */
registerOutputRenderer({
  name: "flashcard_set",
  match: (o) => Array.isArray(o.cards),
  render: FlashcardSetOutput,
});

/* 2-3: cards snapshot contributor. Order 30 so cards land after notes
   (order 20) — a card's noteId conceptually references a note. */
registerSnapshotContributor<Flashcard>({
  field: "cards",
  order: 30,
  read: (repo: Repo) => repo.allCards(),
  write: async (repo: Repo, items: Flashcard[]) => {
    await repo.putCards(items);
  },
  count: (items) => items.length,
});

/* 2-4: flashcards view. */
registerNoteView({
  view: "flashcards",
  icon: Layers,
  label: "Flashcards",
  render: FlashcardsViewMount,
});
