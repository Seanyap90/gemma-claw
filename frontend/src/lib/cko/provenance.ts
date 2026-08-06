/* Computes the I-NC6 provenance triple for generated flashcards, by literal-
   occurrence check against a CKO source's raw digest chunks (P2-4,
   NITRO-CKO-BACKLOG.md). Never asserted by the model -- the SPEC's own
   words: "verbatim: boolean stating whether its text occurs literally in
   the source chunk." Synthesized (non-matching) text is verbatim: false and
   carries no chunk key (no source_id/content_type/chunk_index/frame_path).

   Scope note: I-NC6 also names "block" alongside "card", but AC-7 -- the
   acceptance test this task is actually gated on -- reads "100% of
   generated CARDS carry the triple". Block-level provenance is a separate,
   larger migration (a markdown provenance carrier, BlockEditor/markdown.ts/
   export.ts/import.ts changes, round-trip tests) explicitly blocked on Q-5
   ("Decide before any block work begins") under the backlog's P3-0. This
   module is scoped to cards only, matching AC-7's literal text and not
   pre-empting Q-5's still-open decision. */

import type { CkoDigestChunk } from "./client";
import { ckoDigest } from "./client";

function normalize(s: string): string {
  return s.replace(/\s+/g, " ").trim().toLowerCase();
}

export interface Provenance {
  sourceId: string;
  contentType?: string;
  chunkIndex?: number;
  framePath?: string | null;
  verbatim: boolean;
}

/* First chunk whose text contains `text` verbatim (whitespace/case
   normalized substring match). */
function matchChunk(text: string, chunks: CkoDigestChunk[]): CkoDigestChunk | undefined {
  const needle = normalize(text);
  if (!needle) return undefined;
  return chunks.find((c) => normalize(c.text).includes(needle));
}

/* Checks `texts` in order (caller's priority) against `chunks`, returning
   the first match's provenance, or verbatim:false if none match. */
export function provenanceFor(sourceId: string, texts: string[], chunks: CkoDigestChunk[]): Provenance {
  for (const t of texts) {
    const hit = matchChunk(t, chunks);
    if (hit) {
      return {
        sourceId,
        contentType: hit.content_type,
        chunkIndex: hit.chunk_index,
        framePath: hit.frame_path,
        verbatim: true,
      };
    }
  }
  return { sourceId, verbatim: false };
}

/* Batch entry point: fetches the source's raw chunks once, then computes
   provenance for each card against them (back checked before front -- the
   answer is more often a directly quotable phrase than the question). */
export async function provenanceForCards<T extends { front: string; back: string }>(
  sourceId: string,
  cards: readonly T[],
): Promise<Provenance[]> {
  const digest = await ckoDigest(sourceId);
  return cards.map((c) => provenanceFor(sourceId, [c.back, c.front], digest.chunks));
}
