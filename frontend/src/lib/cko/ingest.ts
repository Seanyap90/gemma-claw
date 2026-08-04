/* Ingest a single URL through media-worker's real CKO job pipeline (P1-2..
   P1-4) rather than the client-side scrape ingest/ paths use (P2-2,
   NITRO-CKO-BACKLOG.md). visual is always requested (I-NC2: a frameless CKO
   ingest is a product defect, not a variant) — there's no UI opt-out. */

import type { CkoJob, VisualStatus } from "./client";
import { ckoGetSource, ckoIngest } from "./client";
import { pollCkoJob } from "./job";

export interface CkoIngestResult {
  sourceId: string;
  title: string;
  visualStatus: VisualStatus;
  /* AC-4 / P1-4: a source that landed "absent" or "unknown" was still
     accepted (I-NC3 forbids silently reporting it complete) but the caller
     must surface that, not treat the ingest as clean. */
  degraded: boolean;
}

export async function ingestCkoSource(
  url: string,
  onUpdate?: (job: CkoJob) => void,
  signal?: AbortSignal,
): Promise<CkoIngestResult> {
  const started = await ckoIngest(url, { visual: true });
  onUpdate?.(started);

  const final = await pollCkoJob(started.job_id, onUpdate, signal);
  if (final.state === "failed") {
    throw new Error(final.error || "Ingestion failed.");
  }

  const source = await ckoGetSource(final.source_id);
  const degraded = source.visual_status === "absent" || source.visual_status === "unknown";
  return {
    sourceId: final.source_id,
    title: source.manifest.title || "Untitled",
    visualStatus: source.visual_status,
    degraded,
  };
}
