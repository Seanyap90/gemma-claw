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

/** Fix (P3-2b FINDING, identity.test.ts): the pre-fix key for a heading
 *  block resolved `headingPathFor` against itself (a heading is its own
 *  nearest preceding heading), giving it the SAME text as its first child
 *  and an ordinal that terminated at 0 exactly when the section before it
 *  was empty -- colliding with that child's `#0` key, most visibly on a
 *  note's very first heading. The same ordinal also counted CONTENT blocks
 *  in the previous section, so inserting a paragraph anywhere before a
 *  heading renamed every heading after it.
 *
 *  Fixed by giving heading keys their own numberspace: `#H<n>` where `n` is
 *  the heading's 0-based position among ALL headings before it. `H` never
 *  appears in a content key's ordinal (always plain digits), so a heading
 *  can never collide with a content block again -- and `n` counts headings,
 *  never content, so inserting/removing paragraphs cannot shift it. */
function headingKeyFor(blocks: Block[], index: number): string {
  const heading = blocks[index].text.trim();
  let ordinal = 0;
  for (let i = 0; i < index; i++) {
    if (HEADING_TYPES.has(blocks[i].type)) ordinal++;
  }
  return `${heading}#H${ordinal}`;
}

/** I-NC19's "else" branch: heading-path + ordinal (the Nth block since the
 *  nearest preceding heading, 0-based) for content blocks; `headingKeyFor`
 *  for a heading block itself. Purely positional -- recomputes identically
 *  before and after a markdown round trip, as long as block order/count/
 *  heading text survive it (already true for every existing block type;
 *  do-not-modify boundary). */
export function stableKeyFor(blocks: Block[], index: number): string {
  if (HEADING_TYPES.has(blocks[index].type)) return headingKeyFor(blocks, index);
  const heading = headingPathFor(blocks, index);
  let ordinal = 0;
  for (let i = index - 1; i >= 0; i--) {
    if (HEADING_TYPES.has(blocks[i].type)) break;
    ordinal++;
  }
  return `${heading}#${ordinal}`;
}

/** Pre-fix key, kept ONLY so `applyProvenance` can still resolve a companion
 *  JSON exported before this fix -- those files were written with the buggy
 *  key, and changing the key format must not orphan them (backlog Rule 3:
 *  additive, not a replacement). Never used by `extractProvenance`, which
 *  always writes the fixed key going forward. */
function legacyStableKeyFor(blocks: Block[], index: number): string {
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
 *  ids, per I-NC19) by recomputed positional key. Falls back to the legacy
 *  (pre-fix) key when the fixed key misses, so a bundle exported before this
 *  fix still round-trips instead of silently losing provenance. A frame
 *  block's own framePath round-trips through its markdown image syntax
 *  directly and isn't touched here. */
export function applyProvenance(blocks: Block[], map: ProvenanceMap): Block[] {
  return blocks.map((b, i) => {
    const p = map[stableKeyFor(blocks, i)] ?? map[legacyStableKeyFor(blocks, i)];
    return p ? { ...b, ...p } : b;
  });
}
