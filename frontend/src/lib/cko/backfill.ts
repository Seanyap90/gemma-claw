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
   unchanged.

   P3-3f: the actual write goes through createNoteForSource (POST
   /artifacts/notes), not Repo.putNote. repo.listNotes() below is still used
   to skip sources that already have a note -- a pure optimization now
   (avoids the LLM call for an already-backfilled source), not the
   correctness mechanism. Correctness against two devices backfilling
   concurrently is closed structurally, server-side, by the partial UNIQUE
   index create_note_for_source targets: if this device's candidate loses the
   race, the winning note is returned and this device's freshly generated
   blocks are discarded, counted as `skipped` rather than `created`. */

import type { Repo } from "../db";
import type { Note } from "../types";
import type { Engine } from "../engine/types";
import { uuid } from "../ids";
import { ckoGetSource, ckoGetSources, sourceStampFrom } from "./client";
import { createNoteForSource } from "../artifacts/client";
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

/* P3-3f's secondary ask: bound the fan-out rather than launching every
   missing source's digest/generation call at once -- unbounded parallelism
   here means one backfill run can open dozens of simultaneous LLM/digest
   requests. */
const BACKFILL_CONCURRENCY = 4;

async function runPooled<T>(
  items: T[],
  limit: number,
  worker: (item: T) => Promise<void>,
): Promise<void> {
  let next = 0;
  async function runNext(): Promise<void> {
    while (next < items.length) {
      const item = items[next++];
      await worker(item);
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, runNext));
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

  await runPooled(missing, BACKFILL_CONCURRENCY, async (summary) => {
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
      const { created } = await createNoteForSource(note);
      if (created) result.created++;
      else result.skipped++;
    } catch (e) {
      result.failed.push({
        sourceId: summary.source_id,
        error: e instanceof Error ? e.message : "Unknown error",
      });
    } finally {
      done++;
      onProgress?.(done, missing.length);
    }
  });

  return result;
}
