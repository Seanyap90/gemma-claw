/* P3-4/P3-5: the caller that was missing. classifyBlock/mergeBlocks/
   mergeCards (regenerate.ts, P3-5) are pure functions over Block[]/
   Flashcard[] with nothing to call them during a live regeneration until
   now -- this fetches fresh content, generates the same way note creation
   does (pipeline.ts), and merges rather than replaces.

   Deliberately entirely client-side, no new server route: the original
   P3-5 framing assumed the write path had to move server-side, but that was
   about ADR-1 (the CKO WRITE path), not the artifacts store -- and P3-3's
   HTTP store (with If-Match, P3-3b) already makes repo.putNote/putCards
   safe over HTTP. A dedicated `/regenerate` endpoint would only duplicate
   generation logic the client already has. */

import type { Engine } from "../engine/types";
import type { Repo } from "../db";
import type { Note } from "../types";
import { now } from "../ids";
import { ckoGetSource, sourceStampFrom } from "../cko/client";
import { ckoDigestContent } from "../cko/content";
import { embedFramesAndProvenance } from "../cko/embedFrames";
import { generateFlashcards, generateNoteBody } from "./index";
import { stampGeneratedBlocks } from "./identity";
import { mergeBlocks, mergeCards, regenerationNeedsConfirmation } from "./regenerate";

export interface RegenerateOptions {
  /** Set once the caller has shown regenerationNeedsConfirmation's warning
   *  and the user chose to proceed. Purely informational -- mergeBlocks
   *  protects edited/user-authored blocks unconditionally either way (I-NC10/
   *  I-NC18); this only gates whether the caller is told about it first. */
  confirmed?: boolean;
  language?: string;
}

export interface RegenerateResult {
  note: Note;
  /** True and note left untouched when the note has protected edits and the
   *  caller didn't pass confirmed: true -- call again with confirmed: true
   *  to actually regenerate. */
  needsConfirmation: boolean;
}

/** Regenerates one CKO-backed note in place: fresh content merged with
 *  whatever the user has already touched, never a wholesale replace. Cards
 *  are only regenerated if the note already has some -- a note nobody has
 *  generated flashcards for yet doesn't silently gain them here (that stays
 *  the Flashcards tab's own explicit action, P2-6). */
export async function regenerateNote(
  repo: Repo,
  engine: Engine,
  note: Note,
  opts: RegenerateOptions = {},
): Promise<RegenerateResult> {
  if (!note.sourceId) {
    throw new Error("This note has no source to regenerate from.");
  }

  const needsConfirmation = regenerationNeedsConfirmation(note.blocks);
  if (needsConfirmation && !opts.confirmed) {
    return { note, needsConfirmation: true };
  }

  // Same ordering as pipeline.ts's own comment: the stamp is read BEFORE
  // the digest this regeneration grounds on, so a source that changes
  // mid-regeneration leaves the note stamped as older than it actually is
  // (P3-4 flags it stale again next sweep) rather than falsely current.
  const stamp = await ckoGetSource(note.sourceId).then(sourceStampFrom).catch(() => undefined);
  const content = await ckoDigestContent(note.sourceId);
  let freshBlocks = await generateNoteBody(engine, content, opts.language ?? "English");
  try {
    freshBlocks = await embedFramesAndProvenance(note.sourceId, freshBlocks);
  } catch {
    /* degrade to no frames, same as pipeline.ts and backfill.ts */
  }
  freshBlocks = stampGeneratedBlocks(freshBlocks);

  const mergedBlocks = mergeBlocks(note.blocks, freshBlocks);
  const updatedNote: Note = {
    ...note,
    blocks: mergedBlocks,
    updatedAt: now(),
    ...stamp,
  };
  await repo.putNote(updatedNote);

  const existingCards = (await repo.allCards()).filter((c) => c.noteId === note.id);
  if (existingCards.length > 0) {
    const freshCards = await generateFlashcards(engine, updatedNote);
    const mergedCards = mergeCards(existingCards, freshCards);
    await repo.putCards(mergedCards);
  }

  return { note: updatedNote, needsConfirmation: false };
}
