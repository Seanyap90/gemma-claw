/* Registry of per-turn chat actions. The chat surface (Assistant.tsx) renders
   whatever verticals register here beneath an assistant turn, without naming
   any of them -- the same substrate/vertical seam noteViewRegistry.ts uses for
   the note-view rail.
   FLASHCARDS-BACKEND-SEPARATION.md Phase 2 (ADR-28): the learning vertical
   registers a "capture to review" action here; the substrate stays ignorant of
   flashcards/FSRS entirely.

   Data-only props: an action receives the turn's question + answer text and
   nothing else -- no repo, no engine, no card/note types. A registered action
   pulls what it needs from context (useApp) itself, so this interface never
   leaks a vertical concept into the substrate. */

import type { ComponentType } from "react";

export interface ChatTurnActionProps {
  /* The note this chat is scoped to. A generic id -- the substrate already
     owns notes -- so passing it leaks no vertical concept. An action that
     produces per-note artifacts (e.g. capture-to-review) files them here. */
  noteId: string;
  /* The user's question for this turn (the preceding user message), and the
     assistant's answer. Either may be empty on a turn with no clear pair; an
     action decides for itself whether to render. */
  question: string;
  answer: string;
}

export interface ChatTurnActionRegistration {
  /* Stable identity, also the React key at the render site. */
  name: string;
  Component: ComponentType<ChatTurnActionProps>;
}

const ACTIONS: ChatTurnActionRegistration[] = [];

export function registerChatTurnAction(r: ChatTurnActionRegistration): void {
  if (ACTIONS.some((a) => a.name === r.name)) return; // idempotent
  ACTIONS.push(r);
}

export function chatTurnActions(): readonly ChatTurnActionRegistration[] {
  return ACTIONS;
}
