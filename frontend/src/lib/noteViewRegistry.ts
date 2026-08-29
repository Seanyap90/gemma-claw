/* Registry of note-view rail entries. NoteView.tsx's rail used to enumerate
   editor / chat / flashcards inline; the vertical-specific ones (flashcards
   today, any future vertical view tomorrow) register themselves here so the
   substrate no longer names them.
   FLASHCARDS-BACKEND-SEPARATION.md Phase 2-4 (ADR-28).

   Ordering is deliberate — the rail displays in registration order, so
   substrate views come first and vertical views append. */

import type { ComponentType } from "react";
import type { LucideIcon } from "lucide-react";
import type { Note } from "./types";

export interface NoteViewRegistration {
  /* URL-segment slug, e.g. "editor", "chat", "flashcards". */
  view: string;
  /* Rail-button icon and label. */
  icon: LucideIcon;
  label: string;
  /* Body content for this view. Receives the loaded Note; the substrate's
     wrapper handles routing, header, and layout. */
  render: ComponentType<{ note: Note }>;
}

const VIEWS: NoteViewRegistration[] = [];

export function registerNoteView(r: NoteViewRegistration): void {
  if (VIEWS.some((v) => v.view === r.view)) return; // idempotent
  VIEWS.push(r);
}

export function noteViews(): readonly NoteViewRegistration[] {
  return VIEWS;
}

export function noteView(name: string): NoteViewRegistration | undefined {
  return VIEWS.find((v) => v.view === name);
}
