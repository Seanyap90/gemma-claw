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
import { GraduationCap, Layers } from "lucide-react";
import type { Repo } from "../db";
import type { Flashcard, Note } from "../types";
import { registerOutputRenderer } from "../cko/outputRenderers";
import { registerSnapshotContributor } from "../artifacts/snapshot";
import { registerNoteView } from "../noteViewRegistry";
import { registerNavRoute } from "../navRegistry";
import { registerChatTurnAction, type ChatTurnActionProps } from "../chatActionRegistry";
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

/* Same lazy posture as FlashcardsView: the capture button pulls repo/engine
   from useApp(), whose transitive graph reads localStorage on init -- defer it
   past a Node vitest import of this bootstrap. */
const CaptureToReviewButtonLazy = lazy(() => import("./CaptureToReviewButton"));

function CaptureToReviewMount(props: ChatTurnActionProps) {
  return (
    <Suspense fallback={null}>
      <CaptureToReviewButtonLazy {...props} />
    </Suspense>
  );
}

/* Same lazy posture: the cross-note Review page pulls repo from useApp(). */
const ReviewViewLazy = lazy(() => import("./ReviewView"));

function ReviewViewMount() {
  return (
    <Suspense fallback={null}>
      <ReviewViewLazy />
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

/* #1 capture loop: "Save to review" action under each answered chat turn. */
registerChatTurnAction({
  name: "capture-to-review",
  Component: CaptureToReviewMount,
});

/* Cross-note Review: a top-level page studying every due card across notes. */
registerNavRoute({
  path: "/review",
  label: "Review",
  icon: GraduationCap,
  Component: ReviewViewMount,
});
