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

import type { Block, Flashcard } from "../types";
import { blockStableKeyFor, cardStableKeys, duplicateStableKeys, genHashFor, stampGeneratedCards } from "./identity";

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

/* ---- Cards ------------------------------------------------------------------ */

/** I-NC9: merges freshly generated cards with a note's existing ones, matched
 *  by `cardStableKeys` (the provenance triple + ordinal). A matched card
 *  keeps every scheduling field (and `id`) from the OLD card -- so its FSRS
 *  history survives (AC-10) -- and takes content fields from the NEW card. A
 *  new card with no match is a genuinely new card. An old card with no match,
 *  including one whose triple never resolved (`stableKey` absent -- I-NC9:
 *  "an absent key never auto-matches"), is retired rather than deleted, by
 *  setting `retiredAt` if not already set. */
export function mergeCards(oldCards: Flashcard[], newCards: Flashcard[]): Flashcard[] {
  const oldKeys = cardStableKeys(oldCards);
  const oldByKey = new Map<string, Flashcard>();
  oldKeys.forEach((k, i) => {
    if (k != null) oldByKey.set(k, oldCards[i]);
  });

  const stampedNew = stampGeneratedCards(newCards);
  const matchedOldKeys = new Set<string>();
  const merged = stampedNew.map((nc) => {
    const old = nc.stableKey != null ? oldByKey.get(nc.stableKey) : undefined;
    if (!old) return nc;
    matchedOldKeys.add(nc.stableKey!);
    return {
      ...nc,
      id: old.id,
      due: old.due,
      stability: old.stability,
      difficulty: old.difficulty,
      reps: old.reps,
      lapses: old.lapses,
      lastReview: old.lastReview,
      state: old.state,
      retiredAt: undefined, // a card matched again is back in use
    };
  });

  const retired = oldCards
    .filter((c, i) => (oldKeys[i] == null || !matchedOldKeys.has(oldKeys[i]!)) && c.retiredAt == null)
    .map((c) => ({ ...c, retiredAt: Date.now() }));

  return [...merged, ...retired];
}
