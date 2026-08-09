/* One-time bridge for sources that entered the CKO before the product
   surface could write a Note for them (goclaw's bash pipeline, the
   playlist-ingest CLI) -- P2-2's live ingest path only creates a Note at the
   moment of a NEW /ingest call, so anything ingested earlier is invisible in
   the Dashboard until backfilled here. Idempotent: a source_id that already
   has a Note is left alone.

   P2-3 note bodies (optional `engine`): when an engine is passed, each
   backfilled note is grounded on the digest exactly like a live CKO ingest
   (ckoDigestContent + generateNoteBody) instead of shipping with empty
   blocks. A digest/generation failure is treated the same as any other
   per-source failure here -- recorded in `failed`, no Note written (I-NC8:
   no note with unexplained empty content masquerading as complete). Callers
   that don't pass an engine keep the original stub-note behavior
   unchanged. */

import type { Repo } from "../db";
import type { Note } from "../types";
import type { Engine } from "../engine/types";
import { uuid } from "../ids";
import { ckoGetSource, ckoGetSources, sourceStampFrom } from "./client";
import { ckoDigestContent } from "./content";
import { embedFramesAndProvenance } from "./embedFrames";
import { generateNoteBody } from "../generation";
import { stampGeneratedBlocks } from "../generation/identity";

export interface BackfillResult {
  total: number;
  created: number;
  skipped: number;
  failed: Array<{ sourceId: string; error: string }>;
}

function epochMs(iso: string | null | undefined, fallback: number): number {
  if (!iso) return fallback;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? fallback : t;
}

export async function backfillCkoNotes(
  repo: Repo,
  onProgress?: (done: number, total: number) => void,
  engine?: Engine,
  language = "English",
): Promise<BackfillResult> {
  const [existing, sources] = await Promise.all([repo.listNotes(), ckoGetSources()]);
  const known = new Set(existing.map((n) => n.sourceId).filter(Boolean));
  const missing = sources.filter((s) => !known.has(s.source_id));

  const result: BackfillResult = { total: sources.length, created: 0, skipped: sources.length - missing.length, failed: [] };
  let done = 0;

  await Promise.all(
    missing.map(async (summary) => {
      try {
        const source = await ckoGetSource(summary.source_id);
        const createdAt = epochMs(source.manifest.ingest_timestamp as string | undefined, Date.now());
        let blocks = engine
          ? await generateNoteBody(engine, await ckoDigestContent(summary.source_id), language)
          : [];
        // P2-5: frames + provenance are enrichment on top of an already-
        // valid body; a failure here degrades to "no frames," same as the
        // live-ingest path in pipeline.ts.
        if (engine) {
          try {
            blocks = await embedFramesAndProvenance(summary.source_id, blocks);
          } catch {
            /* keep the plain generated blocks */
          }
          // P3-2b: outside the try, for the reason pipeline.ts gives -- an
          // unstamped block is an unregenerable block under I-NC18.
          blocks = stampGeneratedBlocks(blocks);
        }
        // P3-2b: only a note that was actually generated from the digest gets
        // a stamp. Without an engine this backfill creates an empty-bodied
        // note (blocks = []); stamping that would claim a body was generated
        // against this ETag when none was generated at all, and P3-4 would
        // then report it as up to date forever.
        const stamp = engine ? sourceStampFrom(source) : undefined;
        const note: Note = {
          id: uuid(),
          title: source.manifest.title || summary.source_id,
          sourceKind: "youtube",
          sourceText: "",
          sourceId: summary.source_id,
          sourceMeta: { visualStatus: source.visual_status },
          blocks,
          createdAt,
          updatedAt: createdAt,
          lastOpenedAt: createdAt,
          ...stamp,
        };
        await repo.putNote(note);
        result.created++;
      } catch (e) {
        result.failed.push({
          sourceId: summary.source_id,
          error: e instanceof Error ? e.message : "Unknown error",
        });
      } finally {
        done++;
        onProgress?.(done, missing.length);
      }
    }),
  );

  return result;
}
