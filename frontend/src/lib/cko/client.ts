/* HTTP client for media-worker's CKO API. SPEC §2.1 names the real route as
   /api/cko/* behind the (still-deferred, P0-5) reverse proxy; until that
   ships this talks directly to the dev debug port (P2-2,
   NITRO-CKO-BACKLOG.md) via an operator-entered base URL + API key (see
   ./config.ts). Every call carries X-API-Key, matching P0-6's trust
   boundary -- there is no unauthenticated path here. */

import { loadCkoConfig } from "./config";

export type CkoJobState = "queued" | "running" | "succeeded" | "failed" | "already_ingested";

export interface CkoJobStageRecord {
  name: string;
  started_at: string;
  ended_at: string | null;
}

export interface CkoJob {
  job_id: string;
  source_id: string;
  state: CkoJobState;
  stage: string | null;
  stages: CkoJobStageRecord[];
  error: string | null;
  created_at: string;
  updated_at: string;
  url?: string;
  want_visual?: boolean;
}

export type VisualStatus = "complete" | "partial" | "absent" | "unknown";

export interface CkoManifest {
  source_id: string;
  source_type: string;
  title: string;
  [key: string]: unknown;
}

export interface CkoSource {
  source_id: string;
  manifest: CkoManifest;
  corrections: { count: number; active: number; proposed: number };
  visual_status: VisualStatus;
}

export interface CkoDigestChunk {
  timestamp: string | null;
  content_type: string;
  text: string;
  frame_path: string | null;
  chunk_index: number;
  corrected?: boolean;
}

export interface CkoDigest {
  source_id: string;
  chunks: CkoDigestChunk[];
  n_chunks: number;
  /* Only present when the deployment has DIGEST_WINDOWED=1 (P2-1). */
  windowed?: string;
}

export class CkoError extends Error {
  readonly status?: number;
  /* True when there's no base URL/key configured at all -- distinct from a
     configured-but-failing connection, so callers can point the user at
     Settings instead of a generic network error. */
  readonly unconfigured: boolean;

  constructor(message: string, opts: { status?: number; unconfigured?: boolean } = {}) {
    super(message);
    this.name = "CkoError";
    this.status = opts.status;
    this.unconfigured = opts.unconfigured ?? false;
  }
}

async function ckoFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const { baseUrl, apiKey } = loadCkoConfig();
  if (!apiKey) {
    throw new CkoError("No knowledge-source API key configured. Add it in Settings.", {
      unconfigured: true,
    });
  }

  let res: Response;
  try {
    res = await fetch(`${baseUrl}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        "X-API-Key": apiKey,
        ...(init.headers ?? {}),
      },
    });
  } catch {
    throw new CkoError(`Couldn't reach the knowledge source at ${baseUrl}.`);
  }

  if (!res.ok) {
    let detail = "";
    try {
      const body = (await res.json()) as { error?: string };
      detail = body.error ?? "";
    } catch {
      /* not JSON */
    }
    throw new CkoError(detail || `Knowledge source request failed (${res.status}).`, {
      status: res.status,
    });
  }
  return res;
}

export async function ckoIngest(
  url: string,
  opts: { visual?: boolean; force?: boolean } = {},
): Promise<CkoJob> {
  const res = await ckoFetch("/ingest", {
    method: "POST",
    body: JSON.stringify({ url, visual: opts.visual ?? true, force: opts.force ?? false }),
  });
  return res.json() as Promise<CkoJob>;
}

export async function ckoGetJob(jobId: string): Promise<CkoJob> {
  const res = await ckoFetch(`/jobs/${encodeURIComponent(jobId)}`);
  return res.json() as Promise<CkoJob>;
}

export async function ckoGetSource(sourceId: string): Promise<CkoSource> {
  const res = await ckoFetch(`/source/${encodeURIComponent(sourceId)}`);
  return res.json() as Promise<CkoSource>;
}

export interface CkoSourceSummary {
  source_id: string;
  etag: string;
  visual_status: VisualStatus;
  chunk_counts: { total: number; [contentType: string]: number };
  ingest_timestamp: string | null;
}

/* Side-effect-free and authenticated -- used by Settings to validate a
   base URL + API key pair without needing a real source_id to probe. */
export async function ckoGetSources(): Promise<CkoSourceSummary[]> {
  const res = await ckoFetch("/sources");
  const body = (await res.json()) as { sources: CkoSourceSummary[] };
  return body.sources;
}

export async function ckoDigest(sourceId: string): Promise<CkoDigest> {
  const res = await ckoFetch("/digest", {
    method: "POST",
    body: JSON.stringify({ source_id: sourceId }),
  });
  return res.json() as Promise<CkoDigest>;
}

/* Authenticated frame fetch (P2-5): an <img src> can't carry X-API-Key, so
   frame images are fetched here and handed back as an object URL. Caller owns
   revoking it (URL.revokeObjectURL) once done. relPath is a manifest-relative
   frame_path, e.g. "abc123/frame_0007.jpg". */
export async function ckoFrameObjectUrl(relPath: string): Promise<string> {
  const res = await ckoFetch(`/frames/${relPath.replace(/^\/+/, "")}`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}
