/* Ingest a single URL through media-worker's real CKO job pipeline (P1-2..
   P1-4) rather than the client-side scrape ingest/ paths use (P2-2,
   NITRO-CKO-BACKLOG.md). visual is always requested for youtube_video
   (I-NC2: a frameless video CKO ingest is a product defect, not a variant)
   — there's no UI opt-out for that source_type. */

import type { CkoJob, VisualStatus } from "./client";
import { ckoGetSource, ckoIngest, ckoIngestUpload } from "./client";
import { pollCkoJob } from "./job";

export interface CkoIngestResult {
  sourceId: string;
  title: string;
  visualStatus: VisualStatus;
  /* AC-4 / P1-4: a source that landed "absent" or "unknown" was still
     accepted (I-NC3 forbids silently reporting it complete) but the caller
     must surface that, not treat the ingest as clean. Only meaningful for
     youtube_video: visual_status is media-worker's Qwen3-VL frame-pass
     status, which has no equivalent for any other source_type -- an
     article's manifest never carries visual_distinct_count at all, so
     visual_status is always "unknown" for one (server.py's
     visual_status_for, first branch). Treating that as "degraded" would
     incorrectly flag every successful article ingest. */
  degraded: boolean;
}

/* IV2-2-4: sourceType is optional and defaults to youtube_video's existing
   behavior (visual:true always requested) when omitted, so every existing
   caller (the "youtube" kind) is byte-identical. Passing "article" (or any
   other non-youtube_video type) sends visual:false and source_type through,
   and excludes visual_status from the degraded computation. */
export async function ingestCkoSource(
  url: string,
  onUpdate?: (job: CkoJob) => void,
  signal?: AbortSignal,
  sourceType?: string,
): Promise<CkoIngestResult> {
  const isVideo = !sourceType || sourceType === "youtube_video";
  const started = await ckoIngest(url, { visual: isVideo, sourceType });
  onUpdate?.(started);

  const final = await pollCkoJob(started.job_id, onUpdate, signal);
  if (final.state === "failed") {
    throw new Error(final.error || "Ingestion failed.");
  }

  const source = await ckoGetSource(final.source_id);
  const degraded =
    isVideo && (source.visual_status === "absent" || source.visual_status === "unknown");
  return {
    sourceId: final.source_id,
    title: source.manifest.title || "Untitled",
    visualStatus: source.visual_status,
    degraded,
  };
}

/* IV2-3-3: the upload counterpart to ingestCkoSource above -- same
   ingest -> poll -> read-source shape, but for a File instead of a URL.
   No isVideo/degraded concept applies to any upload-shaped source_type
   today (mirrors ingestCkoSource's own "article" branch, which also never
   reports degraded -- pdf_born's manifest carries no visual_distinct_count
   either). */
export async function ingestCkoUpload(
  file: File | Blob,
  filename: string,
  onUpdate?: (job: CkoJob) => void,
  signal?: AbortSignal,
  sourceType = "pdf_born",
): Promise<CkoIngestResult> {
  const started = await ckoIngestUpload(file, filename, { sourceType });
  onUpdate?.(started);

  const final = await pollCkoJob(started.job_id, onUpdate, signal);
  if (final.state === "failed") {
    throw new Error(final.error || "Ingestion failed.");
  }

  const source = await ckoGetSource(final.source_id);
  return {
    sourceId: final.source_id,
    title: source.manifest.title || "Untitled",
    visualStatus: source.visual_status,
    degraded: false,
  };
}
