/* Q-5 resolution (P2-5, NITRO-CKO-BACKLOG.md): markdown has no native carrier
   for a block's chunkIndex/verbatim/sourceId/contentType, so they travel in a
   companion JSON alongside the markdown rather than embedded inline -- HTML
   comments would be lost if the markdown were pasted elsewhere, and a fenced
   sidecar risks accidental user edits. Decision confirmed with the user
   before writing code (same pattern as P2-1's Q-6 resolution).

   Keyed by position (heading-path + ordinal), not Block.id -- ids are
   regenerated on every markdown parse. I-NC19 additionally specifies the
   provenance triple itself as the key for `verbatim: true` blocks, so a
   regeneration pass can re-match a block to its source chunk even after
   reordering; that's deliberately not implemented here, since it only pays
   off once a regeneration feature (I-NC9/I-NC10) exists to exploit it, and
   position-based keying alone already satisfies this task's own acceptance
   test (AC-8: round trip, not regeneration). Revisit when I-NC9/I-NC10 land. */

import type { Block } from "../types";

export interface BlockProvenance {
  sourceId?: string;
  contentType?: string;
  chunkIndex?: number;
  verbatim?: boolean;
}

export type ProvenanceMap = Record<string, BlockProvenance>;

const HEADING_TYPES = new Set(["heading1", "heading2", "heading3"]);

function headingPathFor(blocks: Block[], index: number): string {
  for (let i = index; i >= 0; i--) {
    if (HEADING_TYPES.has(blocks[i].type)) return blocks[i].text.trim();
  }
  return "";
}

/** I-NC19's "else" branch: heading-path + ordinal (the Nth block since the
 *  nearest preceding heading, 0-based). Purely positional -- recomputes
 *  identically before and after a markdown round trip, as long as block
 *  order/count/heading text survive it (already true for every existing
 *  block type; do-not-modify boundary). */
export function stableKeyFor(blocks: Block[], index: number): string {
  const heading = headingPathFor(blocks, index);
  let ordinal = 0;
  for (let i = index - 1; i >= 0; i--) {
    if (HEADING_TYPES.has(blocks[i].type)) break;
    ordinal++;
  }
  return `${heading}#${ordinal}`;
}

function hasProvenance(b: Block): boolean {
  return b.sourceId != null || b.contentType != null || b.chunkIndex != null || b.verbatim != null;
}

/** Splits a block's provenance fields into a companion map keyed by
 *  position. The inverse of applyProvenance. */
export function extractProvenance(blocks: Block[]): ProvenanceMap {
  const map: ProvenanceMap = {};
  blocks.forEach((b, i) => {
    if (!hasProvenance(b)) return;
    map[stableKeyFor(blocks, i)] = {
      sourceId: b.sourceId,
      contentType: b.contentType,
      chunkIndex: b.chunkIndex,
      verbatim: b.verbatim,
    };
  });
  return map;
}

/** Re-attaches a companion provenance map onto freshly-parsed blocks (fresh
 *  ids, per I-NC19) by recomputed positional key. A frame block's own
 *  framePath round-trips through its markdown image syntax directly and
 *  isn't touched here. */
export function applyProvenance(blocks: Block[], map: ProvenanceMap): Block[] {
  return blocks.map((b, i) => {
    const p = map[stableKeyFor(blocks, i)];
    return p ? { ...b, ...p } : b;
  });
}
