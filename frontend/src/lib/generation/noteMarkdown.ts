/* Pure, dependency-light note-markdown generation. This is the map-reduce that
   turns any source text into study-note Markdown. It is deliberately free of
   browser-only imports (no DOMPurify/marked/katex) so it can run in BOTH the
   React app AND a headless Node CLI (scripts/playlist-ingest.ts). The app's
   generateNoteBody() wraps this + markdownToBlocks(); the CLI ships the raw
   markdown in a bundle and lets the app do the blocks conversion at import. */

import type { Engine, TokenHandler } from "../engine/types";
import { chunkByTokens, estimateTokens } from "./chunk";
import { noteReduceSystem, noteSectionSystem, noteSystem, noteUser } from "../prompts";

/* Token budgets — kept in sync with the values generateNoteBody used inline.
   Sized so a single request stays well under a low free-tier TPM even after
   the model's own output; the engine's 429 backoff handles the edges. */
const NOTE_CHUNK_TOKENS = 6000; // input per map request
const NOTE_MAX_TOKENS = 16000; // output cap for a single-pass note

/* Strip a code fence that wraps the ENTIRE string — models often wrap their
   markdown answer in ```markdown … ```. Mirrors markdown.ts's stripFence, kept
   local so this module stays free of that module's DOM-bound imports. */
function stripFence(md: string): string {
  const t = md.trim();
  const m = t.match(/^```[\w+-]*\r?\n([\s\S]*?)\r?\n```$/);
  return m ? m[1] : md;
}

/** Turn source text into a single coherent study-note Markdown string.
 *  Small docs: one streaming pass. Large docs: map notes per section
 *  (sequential, to respect TPM limits), then reduce into one document. */
export async function generateNoteMarkdown(
  engine: Engine,
  sourceText: string,
  language = "English",
  onToken?: TokenHandler,
): Promise<string> {
  const chunks = chunkByTokens(sourceText, NOTE_CHUNK_TOKENS, 150);

  // Small document: one streaming pass.
  if (chunks.length <= 1) {
    const md = await engine.complete(
      {
        system: noteSystem(language),
        messages: [{ role: "user", content: noteUser(sourceText) }],
        tier: "strong",
        temperature: 0.2,
        maxTokens: NOTE_MAX_TOKENS,
      },
      onToken,
    );
    return stripFence(md);
  }

  // Large document: MAP — notes per section (sequential to respect TPM limits).
  const parts: string[] = [];
  for (let i = 0; i < chunks.length; i++) {
    const md = await engine.complete({
      system: noteSectionSystem(language, i + 1, chunks.length),
      messages: [{ role: "user", content: noteUser(chunks[i]) }],
      tier: "strong",
      temperature: 0.2,
      maxTokens: 4000,
    });
    parts.push(stripFence(md).trim());
    onToken?.(md);
  }

  // REDUCE — merge into one coherent note if the combined notes fit a request;
  // otherwise keep the concatenated section notes (still complete, just longer).
  let combined = parts.join("\n\n");
  if (estimateTokens(combined) <= NOTE_CHUNK_TOKENS) {
    try {
      combined = stripFence(
        await engine.complete({
          system: noteReduceSystem(language),
          messages: [{ role: "user", content: combined }],
          tier: "strong",
          temperature: 0.2,
          maxTokens: 6000,
        }),
      );
    } catch {
      /* keep the mapped section notes as-is */
    }
  }
  return combined;
}
