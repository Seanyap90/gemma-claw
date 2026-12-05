/* Versioned prompt templates + JSON schemas for all generation tasks.
   Structured tasks (flashcards) use strict JSON-schema output; free-form
   tasks (notes, chat, title) stream markdown/text. No source citations are
   emitted in generated content by design. */

export const PROMPTS_VERSION = 2;

/* ---- Notes -------------------------------------------------------------- */

/* Removed 2026-11-23: note prompts now live ONLY server-side, in
   media-worker/capabilities/prompts/note_single.md, note_section.md and
   note_frame.md (generate_notes v4). ADR-17's merged grounding / window-
   coverage / heading rules were carried over verbatim into those files; the
   reduce prompt was retired with the merge step (it deleted half the content:
   eval/runs/notes-rerun4-20261123/REPORT.md). */

/* ---- Title -------------------------------------------------------------- */

export const titleSystem =
  "You write concise, specific document titles. Given study notes or source " +
  "text, reply with a single title of at most 8 words. No quotes, no trailing " +
  'punctuation, no filler like "Notes on" or "Summary of". Title only.';

export function titleUser(text: string): string {
  return `Material:\n\n${text.slice(0, 4000)}`;
}

/* ---- Flashcards (two-phase) --------------------------------------------- */

export const topicsSystem =
  "You identify the main study topics in source material. Return 4–8 concise " +
  "topic labels (2–4 words each) that together cover the material.";

export const topicsSchema = {
  type: "object",
  additionalProperties: false,
  required: ["topics"],
  properties: {
    topics: { type: "array", items: { type: "string" } },
  },
} as const;

export function flashcardsSystem(topics: string[]): string {
  return [
    "You create study flashcards from source material.",
    "Rules: one atomic concept per card; the front is a question or term, the",
    "back is a complete, self-contained answer. Prefer active recall over",
    "recognition. Tag each card with the single most relevant topic from this",
    `list: ${topics.join(", ")}.`,
    "Create thorough coverage — aim for 2–4 cards per topic.",
  ].join("\n");
}

export const flashcardsSchema = {
  type: "object",
  additionalProperties: false,
  required: ["cards"],
  properties: {
    cards: {
      type: "array",
      items: {
        type: "object",
        additionalProperties: false,
        required: ["front", "back", "topic"],
        properties: {
          front: { type: "string" },
          back: { type: "string" },
          topic: { type: "string" },
        },
      },
    },
  },
} as const;

/* ---- Chat --------------------------------------------------------------- */

export function chatSystem(noteTitle: string, sourceText: string): string {
  return [
    `You are a study assistant helping with the document "${noteTitle}".`,
    "Answer questions using the source material below. Be clear and concise, and",
    "use Markdown (headings, lists, **bold**) when helpful. For ANY math, symbols,",
    "or formulas, use KaTeX delimiters — inline `$E = mc^2$` and display `$$…$$` —",
    "never plain parentheses like ( F ). If the answer is not in the material, say",
    "so plainly rather than guessing. Do not add source citations.",
    "",
    "--- SOURCE MATERIAL ---",
    sourceText.slice(0, 100_000),
    "--- END SOURCE MATERIAL ---",
  ].join("\n");
}

