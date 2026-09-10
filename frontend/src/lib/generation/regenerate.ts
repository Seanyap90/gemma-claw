/* Regeneration merge (P3-5, NITRO-CKO-BACKLOG.md; I-NC9, I-NC10, I-NC18,
   I-NC19, SPEC §3.4/§6.6).

   Resequenced ahead of P3-3 (same rationale as identity.ts/P3-2b): merge is a
   pure function over `Block[]`/`Flashcard[]` and needs nothing from the HTTP
   store P3-3 has not shipped yet. What P3-3 will still own once it lands: the
   `/regenerate`-style route that fetches fresh content, calls the functions
   below, and persists the result -- not implemented here.

   THIS MODULE CLASSIFIES, MERGES AND RETIRES. identity.ts only captures
   (genHash/stableKey at generation time); this is the "revisit" its own
   comment on `blockStableKeyFor` points to. */

import type { Block } from "../types";
import { blockStableKeyFor, duplicateStableKeys, genHashFor } from "./identity";

/* ---- Blocks --------------------------------------------------------------- */

export type BlockOrigin = "generated-untouched" | "generated-then-edited" | "user-authored";

/** I-NC18's three-way split. A block with no `genHash` was never generated
 *  (user-authored, including hand-added-to-a-generated-note per AC-18) and is
 *  distinguished from an edited one by re-hashing its CURRENT `type`/`text`
 *  against the hash taken at generation. */
export function classifyBlock(block: Block): BlockOrigin {
  if (block.genHash == null) return "user-authored";
  return genHashFor(block) === block.genHash ? "generated-untouched" : "generated-then-edited";
}

/** AC-11: a note with user edits is never overwritten without confirmation.
 *  Only `generated-then-edited` blocks gate this -- `user-authored` (hand-
 *  written) blocks are never overwritten AT ALL by `mergeBlocks` below (I-NC18
 *  applies unconditionally, not only "without confirmation"), so their
 *  presence alone doesn't need to interrupt the caller (AC-18: no prompt). */
export function regenerationNeedsConfirmation(oldBlocks: Block[]): boolean {
  return oldBlocks.some((b) => classifyBlock(b) === "generated-then-edited");
}

/** Merges freshly generated blocks with a note's existing blocks, matching by
 *  `stableKeyFor` (I-NC19; ids don't survive a regeneration and can't be
 *  used).
 *
 *  - `generated-untouched` old blocks are replaced by the matching new block
 *    -- there is nothing of the user's to lose.
 *  - `generated-then-edited` and `user-authored` old blocks are NEVER
 *    replaced, moved or dropped by this function, matched or not (I-NC10,
 *    I-NC18). Call `regenerationNeedsConfirmation` first if the caller wants
 *    to warn before calling this at all (AC-11) -- once called, protection is
 *    unconditional.
 *  - A protected old block whose key doesn't appear among the new blocks (or
 *    whose key collides with another old block's, per `duplicateStableKeys`
 *    -- an ambiguous match is treated as no match, never a guess) is appended
 *    at the end, in its original relative order. I-NC18 requires it survive;
 *    a full regeneration has no other position to offer it. */
export function mergeBlocks(oldBlocks: Block[], newBlocks: Block[]): Block[] {
  const dupOldKeys = new Set(duplicateStableKeys(oldBlocks));
  const oldByKey = new Map<string, Block>();
  oldBlocks.forEach((b, i) => {
    const key = blockStableKeyFor(oldBlocks, i);
    if (!dupOldKeys.has(key)) oldByKey.set(key, b);
  });

  const newKeys = new Set(newBlocks.map((_, i) => blockStableKeyFor(newBlocks, i)));

  const merged = newBlocks.map((nb, i) => {
    const key = blockStableKeyFor(newBlocks, i);
    const old = oldByKey.get(key);
    if (old && classifyBlock(old) !== "generated-untouched") return old;
    return nb;
  });

  const orphanedProtected = oldBlocks.filter((b, i) => {
    if (classifyBlock(b) === "generated-untouched") return false;
    const key = blockStableKeyFor(oldBlocks, i);
    return dupOldKeys.has(key) || !newKeys.has(key);
  });

  return [...merged, ...orphanedProtected];
}

/* mergeCards moved to lib/learning/generation.ts under
   FLASHCARDS-BACKEND-SEPARATION.md Phase 1-3. */
