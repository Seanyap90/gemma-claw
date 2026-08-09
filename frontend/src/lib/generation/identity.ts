/* Merge-key capture (P3-2b, NITRO-CKO-BACKLOG.md; I-NC9, I-NC18, I-NC19,
   SPEC §6.6).

   Regeneration (P3-5) has to answer three questions about content it is about
   to replace: was this generated or written by the user, has the user edited
   it since, and which new item corresponds to which old one. None of those are
   answerable from a Block or Flashcard as they exist today -- `id` is
   regenerated on every markdown parse, and nothing records what the model
   originally produced. SPEC §6.6 fixes the answer as three stored fields:
   `genHash` per block, `stableKey` per block and card. "Stored, not
   recomputed" is the operative phrase -- a key recomputed at regeneration time
   would be derived from content the user may already have changed, which is
   precisely the case it has to detect.

   THIS MODULE ONLY CAPTURES. Nothing here classifies, merges or retires; that
   is P3-5. Capture lands first and separately on purpose: these fields are
   written into the user's library once and are then load-bearing forever, and
   right now IndexedDB is still authoritative (P3-3 has not shipped), so a
   mistake costs a regeneration rather than the library. */

import type { Block, Flashcard } from "../types";
import { stableKeyFor } from "../cko/blockProvenance";
import { sha256Hex } from "./sha256";

/* A separator that cannot occur in either field, so ("paragraph", "a\nb") and
   ("paragraph\na", "b") cannot collide. Block types are a fixed enum of
   lowercase ASCII identifiers; note text is user- and model-authored and can
   contain anything printable, but never NUL. */
const FIELD_SEP = "\u0000";

/** I-NC18's generation hash: what the model produced, hashed at generation and
 *  never rewritten afterwards.
 *
 *  Covers `type` and `text` and deliberately nothing else.
 *
 *  `checked` is excluded because I-NC10 makes todo state user state: hashing it
 *  would make ticking a checkbox read as "the user edited this block", which
 *  would then require confirmation before regenerating a block whose content
 *  nobody touched.
 *
 *  `id` is excluded because it is regenerated on every markdown parse -- the
 *  whole reason I-NC19 exists.
 *
 *  The provenance fields are excluded because they are recomputed by frame
 *  enrichment against the live digest, so including them would make a reindex
 *  look like a user edit and, under I-NC18, freeze the block permanently.
 *
 *  `rows`, `language`, `emoji` and `framePath` are excluded, which is a real
 *  and accepted limitation: editing a table cell or a code block's language
 *  reads as untouched and will be replaced by regeneration without
 *  confirmation. That is the operator's recorded choice (P3-2b escalation),
 *  taken because `framePath` is owned and rewritten by media-worker
 *  (P0-4/I-NC23) and hashing it would let a routine reindex freeze blocks. */
export function genHashFor(block: Pick<Block, "type" | "text">): string {
  return sha256Hex(`${block.type}${FIELD_SEP}${block.text}`);
}

/** I-NC19's merge key, in full: the provenance triple when `verbatim: true`,
 *  otherwise heading-path + ordinal.
 *
 *  The positional branch is `stableKeyFor` in cko/blockProvenance.ts, which
 *  P2-5 wrote and left as the only branch -- its own comment says the triple
 *  half "only pays off once a regeneration feature (I-NC9/I-NC10) exists to
 *  exploit it. Revisit when I-NC9/I-NC10 land." This is that revisit.
 *
 *  A caveat P3-5 must handle rather than this function: NEITHER branch is
 *  guaranteed unique. Two blocks can quote the same chunk verbatim, and two
 *  sections can share a heading, so duplicate keys are possible in a valid
 *  note. `duplicateStableKeys` below makes that detectable, and a merge that
 *  cannot tell two candidates apart must retire rather than replace.
 *
 *  AND ONE COLLISION IS NOT OCCASIONAL BUT UNIVERSAL, verified against the
 *  shipped code and pinned in identity.test.ts: stableKeyFor gives a heading
 *  and the FIRST BLOCK BENEATH IT the same key, in every note that has a
 *  heading. It also derives a heading's own ordinal from the length of the
 *  previous section, so inserting a paragraph in section 1 renames section 2's
 *  heading key. Both are defects in P2-5's function, not in this one, and both
 *  already corrupt the P2-5 companion provenance map on a markdown round trip
 *  (AC-8) independently of regeneration. Left unfixed here deliberately:
 *  changing the format changes the keys in every bundle already exported, and
 *  P2-5's behaviour is a do-not-modify boundary. P3-5 cannot match blocks by
 *  key alone until this is resolved. */
export function blockStableKeyFor(blocks: Block[], index: number): string {
  const b = blocks[index];
  if (
    b.verbatim === true &&
    b.sourceId != null &&
    b.contentType != null &&
    b.chunkIndex != null
  ) {
    return `${b.sourceId}:${b.contentType}:${b.chunkIndex}`;
  }
  return stableKeyFor(blocks, index);
}

/** Stamps freshly generated blocks with `genHash` and `stableKey`.
 *
 *  MUST run after frame enrichment, not before: `stableKey`'s verbatim branch
 *  reads provenance that `embedFramesAndProvenance` is what attaches. It must
 *  also run whether or not that enrichment succeeded -- enrichment is
 *  non-fatal by design (pipeline.ts degrades to "no frames" when the digest is
 *  unreachable), and if a digest outage left blocks unstamped, I-NC18 would
 *  read those blocks as user-authored and exempt the whole note from
 *  regeneration forever. Stamping is therefore unconditional and depends on
 *  nothing over the network.
 *
 *  Never overwrites an existing `genHash`: that field records what the model
 *  produced originally, and re-stamping an already-stamped block would erase
 *  the evidence of a user's edit. `stableKey` IS refreshed, because it is
 *  positional for most blocks and must describe where the block is now. */
export function stampGeneratedBlocks(blocks: Block[]): Block[] {
  return blocks.map((b, i) => ({
    ...b,
    genHash: b.genHash ?? genHashFor(b),
    stableKey: blockStableKeyFor(blocks, i),
  }));
}

/** Keys that appear more than once in a block list. Empty is the normal case;
 *  a non-empty result is a note where positional or verbatim keys collide and
 *  P3-5's merge cannot safely match by key alone. */
export function duplicateStableKeys(blocks: Block[]): string[] {
  const seen = new Map<string, number>();
  blocks.forEach((_, i) => {
    const k = blockStableKeyFor(blocks, i);
    seen.set(k, (seen.get(k) ?? 0) + 1);
  });
  return [...seen.entries()].filter(([, n]) => n > 1).map(([k]) => k);
}

/* ---- Cards -------------------------------------------------------------- */

/** I-NC9's "stable identity derived from content and provenance", resolved to
 *  a formula: the provenance triple plus an ordinal distinguishing multiple
 *  cards drawn from the same chunk.
 *
 *  Content is deliberately NOT hashed in. Regeneration re-runs a
 *  nondeterministic model, which rewords cards; a content-derived key would
 *  therefore fail to match on essentially every regeneration, every card would
 *  be unmatched, and the FSRS history AC-10 protects would retire along with
 *  them. The triple is the part of a card's identity that a rerun preserves.
 *
 *  Returns undefined when the triple did not resolve -- a non-CKO note, or a
 *  card whose text matched no chunk literally (I-NC6 makes both valid absent
 *  states). Absent is the safe answer: an unkeyed card never auto-matches, so
 *  P3-5 retires it instead of replacing it. Losing review history is
 *  recoverable from a retired card; silently attaching one card's history to a
 *  different card's content is not, and is invisible when it happens. */
export function cardStableKeys(
  cards: readonly Pick<Flashcard, "sourceId" | "contentType" | "chunkIndex">[],
): (string | undefined)[] {
  const ordinals = new Map<string, number>();
  return cards.map((c) => {
    if (c.sourceId == null || c.contentType == null || c.chunkIndex == null) {
      return undefined;
    }
    const triple = `${c.sourceId}:${c.contentType}:${c.chunkIndex}`;
    const n = ordinals.get(triple) ?? 0;
    ordinals.set(triple, n + 1);
    return `${triple}#${n}`;
  });
}

/** Stamps freshly generated cards with `stableKey`. Ordinals are assigned in
 *  generation order, which is the model's output order -- stable within one
 *  generation, and the only ordering available. A card whose triple did not
 *  resolve keeps no key at all rather than a fabricated one (I-NC6). */
export function stampGeneratedCards(cards: Flashcard[]): Flashcard[] {
  const keys = cardStableKeys(cards);
  return cards.map((c, i) =>
    keys[i] === undefined ? c : { ...c, stableKey: keys[i] },
  );
}
