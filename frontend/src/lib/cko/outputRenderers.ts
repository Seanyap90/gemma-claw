/* Registry of capability-output renderers keyed by output-type string.
   NoteCapabilities.tsx used to enumerate every output type in one file; it
   still owns the substrate types below, but the vertical-specific ones (a
   flashcard_set renderer, and any future output type a vertical adds) register
   themselves here. FLASHCARDS-BACKEND-SEPARATION.md Phase 2-2 (ADR-28).

   The renderer registry earns its keep in the "cheaper at the call site" test
   (spec §6): substrate has four registered output types today
   (note_markdown, annotated_answer, coverage_report, decomposed_answer),
   the learning vertical registers a fifth (flashcard_set), and every future
   output type is one register() call plus one match() clause instead of a new
   branch inside a growing if-else. */

import type { ComponentType } from "react";

export type OutputTypeName = string;

export interface OutputRenderer {
  /* The output-type slug. NoteCapabilities' guessOutputType() falls back to
     shape sniffing when a manifest carries no `outputHint`, so the same slug
     must appear both in this registration and (when the manifest names it) in
     capabilityLabels' `outputHint`. */
  name: OutputTypeName;
  /* Return true iff `output` is a value this renderer knows how to render.
     Used by guessOutputType() as the shape-sniff fallback. Kept as a
     predicate (not a JSON schema) because the checks are one-liners over
     already-parsed values. */
  match: (output: Record<string, unknown>) => boolean;
  render: ComponentType<{ output: unknown }>;
}

const RENDERERS = new Map<OutputTypeName, OutputRenderer>();

export function registerOutputRenderer(r: OutputRenderer): void {
  RENDERERS.set(r.name, r);
}

export function outputRenderer(name: OutputTypeName): OutputRenderer | undefined {
  return RENDERERS.get(name);
}

/* Ordered scan by registration order, so substrate types match before
   later-registered vertical ones. Consumers iterate for shape-sniffing. */
export function outputRenderers(): OutputRenderer[] {
  return Array.from(RENDERERS.values());
}
