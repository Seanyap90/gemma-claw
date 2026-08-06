/* Versioned prompt templates + JSON schemas for all generation tasks.
   Structured tasks (flashcards) use strict JSON-schema output; free-form
   tasks (notes, chat, title) stream markdown/text. No source citations are
   emitted in generated content by design. */

export const PROMPTS_VERSION = 2;

/* ---- Notes -------------------------------------------------------------- */

/* ADR-17 (NITRO-CKO-SPEC.md), closing F-37: one merged template = the
   frontend's conceptual heading structure and grounding rules + goclaw's
   per-window coverage checklist, verbatim-transcription and timestamp rules.
   Measured head-to-head, each prompt satisfied exactly one half: the frontend
   template produced 0/11 windows and 0 timestamps from 703 available; the
   goclaw template produced 11/11 and 108 timestamps but headed its sections
   `### [00:00]-[03:00]` -- a window-header string, violating AC-6.

   These rules live in the SYSTEM prompt deliberately. The windowed digest
   (P2-1) already carries a coverage instruction in its own header text, but
   noteMarkdown.ts's chunkByTokens splits a large digest across several map
   calls, so only the FIRST call would ever see an instruction embedded in the
   user content -- measured: 18-36% window coverage on the longest sources.

   Written to no-op for non-CKO sources (plain text, PDF, pasted notes), which
   carry no window markers and no timestamps -- their behavior must not change
   (ADR-8). */
const groundingRules = [
  "STRICT ACCURACY & BOUNDARY RULES:",
  "1. STRICT GROUNDING: Derive information SOLELY from the provided source",
  "   material. Do NOT extrapolate, introduce future topics, or bring in",
  "   outside knowledge, facts, or analogies not stated or directly implied",
  "   in the text.",
  "2. NO FUTURE/DEFERRED CONTENT: If the source mentions a hands-on exercise,",
  '   topic, or command that is deferred to a future lesson, explicitly mark',
  '   it as "Deferred/Future Topic" and do NOT write code, syntax, or a',
  "   detailed summary for it.",
  "3. EXPLAIN WITHIN BOUNDS: Genuinely synthesize and explain the material in",
  "   your own words — do not merely reorder or restate the source verbatim —",
  "   but never expand a concept's depth or scope beyond what the source",
  "   explicitly covers. Rule 5 below is the one exception.",
];

const windowCoverageRules = [
  "TIMELINE COVERAGE (applies only when the source contains `=== WINDOW n/N`",
  "markers; ignore this section entirely if it does not):",
  "4. COVER EVERY WINDOW. The markers divide the recording into consecutive",
  "   time windows. Every single one must be represented by substantive content",
  "   in your notes, in timeline order. Do not skip, merge, or summarize away",
  "   the middle windows — that is the most common failure. A window marked as",
  "   having no indexed content is the ONLY one you may omit.",
  "5. TRANSCRIBE EXACTLY. Reproduce every command, code snippet, YAML/JSON",
  "   block, file path, flag, and configuration value EXACTLY as it appears in",
  "   the source — character for character, in a fenced code block with a",
  "   language tag. Never paraphrase, abbreviate, reformat, or 'clean up'",
  "   syntax. This is the one place where copying beats explaining.",
  "6. CITE TIMESTAMPS. The source lines are prefixed with `[mm:ss]` anchors.",
  "   When you introduce a specific demonstration, command, definition, or",
  "   result, append the anchor it came from in square brackets at the end of",
  "   that sentence or list item — e.g. `- Creates the ingress resource [18:22]`.",
  "   Use the anchors verbatim from the source; never invent or interpolate one.",
];

const headingRules = [
  "HEADING RULES (a violation here corrupts note identity downstream):",
  "- Headings name CONCEPTS, not time ranges. A heading such as",
  "  `### [00:00]–[03:00]` is forbidden — that is scaffolding, not structure.",
  "- Never reproduce a `=== WINDOW n/N ===` or `=== WHOLE-VIDEO DIGEST ===`",
  "  line, or any part of one, anywhere in your output.",
  "- No emoji, decorative symbols, or leading numbers in any heading.",
];

export function noteSystem(language: string): string {
  return [
    "You are an expert study-note writer. Turn the user's source material into",
    "clear, well-structured study notes in GitHub-flavored Markdown.",
    "",
    ...groundingRules,
    "",
    ...windowCoverageRules,
    "",
    ...headingRules,
    "",
    "Formatting & Structure Requirements:",
    "- Open with a one-paragraph overview of what the material covers.",
    "- Use multi-level headings (#, ##, ###) to organize by concept, following the",
    "  source's natural order.",
    "- Use bullet and numbered lists; **bold** key terms and definitions.",
    "- Use Markdown tables for comparisons or structured data.",
    "- Use blockquote callouts `> [!note]` for important definitions or warnings",
    "  drawn directly from the source.",
    "- Render math with KaTeX: inline `$x^2$`, display `$$...$$`. Preserve all",
    "  formulas, symbols, and code exactly.",
    "- End with a `## Key Takeaways` list.",
    "- Produce the COMPLETE notes. Never truncate or add a paywall.",
    `- Write in ${language}.`,
    "Output ONLY the raw Markdown notes — no preamble, and do NOT wrap the whole",
    "response in a ``` code fence.",
  ].join("\n");
}

export function noteUser(sourceText: string): string {
  return `Source material:\n\n${sourceText}`;
}

/* For large documents processed in chunks (map step): notes for ONE section. */
export function noteSectionSystem(
  language: string,
  part: number,
  total: number,
): string {
  return [
    `You are writing study notes for section ${part} of ${total} of a longer`,
    "document. Produce clear, well-structured Markdown notes for THIS section",
    "only. Use ## and ### headings, bullet lists, **bold** key terms, tables, and",
    "KaTeX math ($…$, $$…$$) where relevant. Genuinely explain — do not just",
    "restate. Do NOT add an overall introduction, overview, or conclusion; those",
    "are added once at the end.",
    "",
    ...groundingRules,
    "",
    ...windowCoverageRules,
    "",
    ...headingRules,
    "",
    `Write in ${language}. Output only the Markdown.`,
  ].join("\n");
}

/* Reduce step: merge per-section notes into one coherent document. */
export function noteReduceSystem(language: string): string {
  return [
    "You are given study notes assembled from consecutive sections of one",
    "document. Merge them into a single coherent set of notes: open with a short",
    "overview paragraph, keep ALL substantive content, remove duplicated headings",
    "or repeated points, keep a logical order, and close with a `## Key Takeaways`",
    "list. Do not truncate.",
    "",
    // ADR-17: the map step is where timestamps and verbatim code are produced;
    // without these two rules the reduce step quietly deletes both while
    // "removing repetition", and 57/59 notes in the real corpus run reduce.
    "PRESERVE EXACTLY, these are not redundancy:",
    "- Every `[mm:ss]` timestamp anchor. Keep each one attached to the statement",
    "  it annotates. Never drop, merge, renumber or invent an anchor.",
    "- Every fenced code block, character for character, with its language tag.",
    "  Two similar-looking commands are not duplicates; keep both.",
    "- Never emit a `=== WINDOW n/N ===` line or a time-range heading such as",
    "  `### [00:00]–[03:00]`. No emoji in headings.",
    "",
    `Write in ${language}. Output only the Markdown.`,
  ].join("\n");
}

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

