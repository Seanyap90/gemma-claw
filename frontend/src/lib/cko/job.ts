/* Maps media-worker's CKO job records onto the app's existing Job model
   (types.ts). Do-not-modify boundary (P2-2, NITRO-CKO-BACKLOG.md): the
   existing stage vocabulary is retained and CKO ingestion maps onto it,
   rather than growing new stage strings. media-worker's own stages
   (transcript/enrichment/write/projection, server.py's _run_ingest_job) are
   all still "acquiring the source" from the product's point of view — none of
   them is the app writing the user's note body, which stays "notes" and only
   happens later (P2-3). */

import type { JobStage, JobStatus } from "../types";
import { ckoGetJob, type CkoJob } from "./client";

export function ckoStageToJobStage(stage: string | null): JobStage {
  return stage === "transcript" ? "transcribe" : "ingest";
}

export function ckoStateToJobStatus(state: CkoJob["state"]): JobStatus {
  switch (state) {
    case "queued":
      return "queued";
    case "running":
      return "running";
    case "succeeded":
    case "already_ingested":
      return "done";
    case "failed":
      return "error";
  }
}

const POLL_INTERVAL_MS = 1500;

const TERMINAL_STATES: ReadonlySet<CkoJobState> = new Set([
  "succeeded",
  "failed",
  "already_ingested",
]);

type CkoJobState = CkoJob["state"];

/* Polls GET /jobs/{id} until a terminal state, calling onUpdate on every
   observed record. Resolves with the final record; never rejects on a
   "failed" job (the caller decides what that means), only on abort or a
   transport error from ckoGetJob itself. */
export async function pollCkoJob(
  jobId: string,
  onUpdate?: (job: CkoJob) => void,
  signal?: AbortSignal,
): Promise<CkoJob> {
  for (;;) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const job = await ckoGetJob(jobId);
    onUpdate?.(job);
    if (TERMINAL_STATES.has(job.state)) return job;
    await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
  }
}
