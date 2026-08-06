/* One-time enrichment pass (P2-5 follow-up, NITRO-CKO-BACKLOG.md): notes
   imported before embedFramesAndProvenance existed -- e.g. via the Node
   backend script + bundle-import backfill path, which only ever produced
   plain text -- have no frames or provenance on their blocks. This re-runs
   the same literal-occurrence matching against each note's EXISTING blocks:
   no LLM call, no regeneration of the text itself, just matching + a write.
   Idempotent: a note whose blocks already carry provenance is skipped. */

import type { Repo } from "../db";
import type { Block } from "../types";
import { now } from "../ids";
import { embedFramesAndProvenance } from "./embedFrames";

export interface EnrichResult {
  total: number; // CKO-backed notes with a body, considered
  enriched: number; // notes updated with new provenance/frames
  skipped: number; // already enriched (idempotent re-run)
  failed: Array<{ noteId: string; sourceId: string; error: string }>;
}

function alreadyEnriched(blocks: Block[]): boolean {
  return blocks.some((b) => b.verbatim != null || b.type === "frame");
}

export interface ResetResult {
  total: number; // CKO-backed notes with a body, considered
  reset: number; // notes that had provenance/frames to strip
  unchanged: number; // notes with nothing to strip
}

/** Undoes enrichCkoNotesWithFrames / embedFramesAndProvenance's annotations:
 *  drops every "frame" block and strips sourceId/contentType/chunkIndex/
 *  verbatim from the rest. Needed because enrichment's idempotency check
 *  (alreadyEnriched) can't tell "matched under the old matching rules" from
 *  "matched under improved ones" -- a plain re-run after a matching-logic
 *  change (e.g. P2-5's code-block fix) would otherwise skip every note that
 *  was already touched, even the ones a better match would now catch. Run
 *  this once, then re-run enrichCkoNotesWithFrames. */
export async function resetCkoFrameEnrichment(repo: Repo): Promise<ResetResult> {
  const notes = (await repo.listNotes()).filter((n) => n.sourceId && n.blocks.length > 0);
  const result: ResetResult = { total: notes.length, reset: 0, unchanged: 0 };

  for (const note of notes) {
    if (!alreadyEnriched(note.blocks)) {
      result.unchanged++;
      continue;
    }
    const blocks = note.blocks
      .filter((b) => b.type !== "frame")
      .map(({ sourceId: _s, contentType: _c, chunkIndex: _i, verbatim: _v, ...rest }) => rest);
    await repo.putNote({ ...note, blocks, updatedAt: now() });
    result.reset++;
  }

  return result;
}

export async function enrichCkoNotesWithFrames(
  repo: Repo,
  onProgress?: (done: number, total: number) => void,
): Promise<EnrichResult> {
  const notes = (await repo.listNotes()).filter((n) => n.sourceId && n.blocks.length > 0);
  const result: EnrichResult = { total: notes.length, enriched: 0, skipped: 0, failed: [] };
  let done = 0;

  await Promise.all(
    notes.map(async (note) => {
      try {
        if (alreadyEnriched(note.blocks)) {
          result.skipped++;
          return;
        }
        const blocks = await embedFramesAndProvenance(note.sourceId!, note.blocks);
        await repo.putNote({ ...note, blocks, updatedAt: now() });
        result.enriched++;
      } catch (e) {
        result.failed.push({
          noteId: note.id,
          sourceId: note.sourceId!,
          error: e instanceof Error ? e.message : "Unknown error",
        });
      } finally {
        done++;
        onProgress?.(done, notes.length);
      }
    }),
  );

  return result;
}
