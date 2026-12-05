/* P3-4/P3-5: the caller that was missing. classifyBlock/mergeBlocks/
   mergeCards (regenerate.ts, P3-5) are pure functions over Block[]/
   Flashcard[] with nothing to call them during a live regeneration until
   now -- this fetches fresh content, generates the same way note creation
   does (pipeline.ts), and merges rather than replaces.

   Deliberately entirely client-side, no new server route: the original
   P3-5 framing assumed the write path had to move server-side, but that was
   about ADR-1 (the CKO WRITE path), not the artifacts store -- and P3-3's
   HTTP store (with If-Match, P3-3b) already makes repo.putNote/putCards
   safe over HTTP. Generation itself is server-side: the generate_notes
   capability, the same single note generator every ingest path uses. */

import type { Engine } from "../engine/types";
import type { Repo } from "../db";
import type { Note } from "../types";
import { now, uuid } from "../ids";
import { ckoGetSource, ckoRunCapability, ckoPollCapabilityRun, sourceStampFrom } from "../cko/client";
import { embedFramesAndProvenance } from "../cko/embedFrames";
import { markdownToBlocks } from "../markdown";
import { stampGeneratedBlocks, stampGeneratedCards } from "./identity";
// Transitional imports from the learning vertical (ADR-28, Phase 1-3):
// regenerateNote orchestrates both the note-body path (substrate) and the
// card-regeneration path (vertical). Phase 2 inverts these into a
// vertical-registered handler; the boundary test's allow-list references
// this file until then.
import { newCardState } from "../learning/fsrs";
import { mergeCards } from "../learning/generation";
import { mergeBlocks, regenerationNeedsConfirmation } from "./regenerate";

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
  _engine: Engine,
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

  const stamp = await ckoGetSource(note.sourceId).then(sourceStampFrom).catch(() => undefined);

  const { run_id } = await ckoRunCapability("generate_notes", note.sourceId, { trial: true });
  const capRun = await ckoPollCapabilityRun(run_id);
  if (capRun.state === "failed" || capRun.state === "cancelled") {
    throw new Error(capRun.error ?? "Note regeneration capability failed.");
  }
  const capOutput = capRun.output as { markdown: string } | null;
  if (!capOutput?.markdown) throw new Error("No markdown in capability output.");
  let freshBlocks = markdownToBlocks(capOutput.markdown);
  try {
    freshBlocks = await embedFramesAndProvenance(note.sourceId!, freshBlocks);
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
    const { run_id: cardRunId } = await ckoRunCapability("generate_flashcards", note.sourceId, { trial: true });
    const cardRun = await ckoPollCapabilityRun(cardRunId);
    if (cardRun.state !== "failed" && cardRun.state !== "cancelled" && cardRun.output) {
      interface CapCard { front: string; back: string; topic: string; source_id?: string; content_type?: string; chunk_index?: number; frame_path?: string | null; verbatim?: boolean }
      const cardOutput = cardRun.output as { cards: CapCard[] };
      const freshCards = stampGeneratedCards(cardOutput.cards.map((c) => ({
        id: uuid(),
        noteId: note.id,
        front: c.front,
        back: c.back,
        topic: c.topic || "General",
        sourceId: c.source_id,
        contentType: c.content_type,
        chunkIndex: c.chunk_index,
        framePath: c.frame_path,
        verbatim: c.verbatim,
        ...newCardState(),
      })));
      const mergedCards = mergeCards(existingCards, freshCards);
      await repo.putCards(mergedCards);
    }
  }

  return { note: updatedNote, needsConfirmation: false };
}
