/* HTTP client for media-worker's CKO API. SPEC §2.1 names the real route as
   /api/cko/* behind the (still-deferred, P0-5) reverse proxy; until that
   ships this talks directly to the dev debug port (P2-2,
   NITRO-CKO-BACKLOG.md) via an operator-entered base URL + API key (see
   ./config.ts). Every call carries whatever X-API-Key is configured (P0-6's
   trust boundary) -- an empty key is sent as-is and it's the server's call
   whether that's accepted (MEDIA_WORKER_REQUIRE_AUTH=0, P2-5 follow-up) or
   401s, same as a wrong one would. */

import { loadCkoConfig } from "./config";
import { uuid } from "../ids";
import type { Capability, CapabilityRun, SourceStampParts } from "../types";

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

/* P3-2b: the ETag's four inputs, as media-worker sends them (snake_case wire
   shape, like every other type in this file). `sourceStampFrom` maps this to
   the camelCase SourceStampParts that gets stored on a Note. */
export interface CkoEtagParts {
  manifest_digest: string;
  corrections_digest: string;
  sidecar_digest: string;
  generation: number;
}

export interface CkoSource {
  source_id: string;
  manifest: CkoManifest;
  corrections: { count: number; active: number; proposed: number };
  visual_status: VisualStatus;
  /* P3-2b, additive. Optional because this client may be talking to a
     media-worker that predates the field -- absent then means "no stamp
     available", which is exactly the absence a Note records. The ETag is a
     response header too, but the P2-2 dev CORS bridge sets no
     Access-Control-Expose-Headers, so cross-origin JS cannot read it there;
     the body is the only route that works in every deployment. */
  etag?: string;
  etag_parts?: CkoEtagParts;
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

/* Exported (P3-1) because this is really the *media-worker* transport, not a
   CKO-specific one: base URL, X-API-Key and error shaping are per-container,
   and artifacts.db's routes (lib/artifacts/client.ts) live on the same
   container behind the same P0-6 auth. Shared rather than re-implemented so
   the trust boundary has exactly one client-side expression. */
/* No "unconfigured" gate: the default base URL is the same-origin /cko proxy,
   which is always reachable and carries the key server-side, so there is no
   setup step left to refuse on. An unreachable or 401ing server surfaces as
   the errors below instead, which say what actually went wrong. */
export async function ckoFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const { baseUrl, apiKey } = loadCkoConfig();

  /* IV2-3-3: a FormData body (multipart upload) must NOT get an explicit
     Content-Type here -- fetch/the browser sets one itself, including the
     multipart boundary parameter, which is impossible to know in advance.
     A hardcoded "application/json" would make the server unable to parse
     the multipart body at all. */
  const isFormData = typeof FormData !== "undefined" && init.body instanceof FormData;

  let res: Response;
  try {
    res = await fetch(`${baseUrl}${path}`, {
      ...init,
      headers: {
        ...(isFormData ? {} : { "Content-Type": "application/json" }),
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
  opts: { visual?: boolean; force?: boolean; sourceType?: string } = {},
): Promise<CkoJob> {
  const res = await ckoFetch("/ingest", {
    method: "POST",
    body: JSON.stringify({
      url,
      visual: opts.visual ?? true,
      force: opts.force ?? false,
      /* IV2-2-4: additive. Explicit source_type lets the server skip its own
         URL-shape inference (media-worker's _infer_source_type) and is
         required for any non-youtube_video ingest -- omitted here keeps
         today's youtube-only callers byte-identical. */
      ...(opts.sourceType ? { source_type: opts.sourceType } : {}),
    }),
  });
  return res.json() as Promise<CkoJob>;
}

/* IV2-3-3 (INGESTION-V2-BACKLOG.md, INGESTION-V2-SPEC.md §2.1): the upload
   counterpart to ckoIngest. media-worker's /ingest reads the file from a
   multipart "upload" part (not a "url" field) plus form fields for
   source_type/force -- see server.py's ingest() route. sourceType defaults
   to "pdf_born" since that is the only upload-shaped source_type today. */
export async function ckoIngestUpload(
  file: File | Blob,
  filename: string,
  opts: { force?: boolean; sourceType?: string } = {},
): Promise<CkoJob> {
  const form = new FormData();
  form.append("upload", file, filename);
  form.append("source_type", opts.sourceType ?? "pdf_born");
  if (opts.force) form.append("force", "true");
  const res = await ckoFetch("/ingest", { method: "POST", body: form });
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
  etag_parts?: CkoEtagParts; // P3-2b, additive -- see CkoSource
  visual_status: VisualStatus;
  chunk_counts: { total: number; [contentType: string]: number };
  ingest_timestamp: string | null;
}

/** P3-2b: the (sourceStamp, sourceStampParts) pair a generated Note records,
 *  built from whichever of the two source reads the caller already made --
 *  `/source/{sid}` or a `/sources` row. Neither is fetched specially for this;
 *  every generation path already reads one of them.
 *
 *  Returns undefined unless BOTH halves are present. A stamp without its parts
 *  would be a stamp P3-4 cannot classify, which is the entire problem the
 *  parts exist to solve -- better absent (= "unknown", never stale) than
 *  present-but-uninterpretable. */
export function sourceStampFrom(
  source: Pick<CkoSource, "etag" | "etag_parts">,
): { sourceStamp: string; sourceStampParts: SourceStampParts } | undefined {
  if (!source.etag || !source.etag_parts) return undefined;
  const p = source.etag_parts;
  return {
    sourceStamp: source.etag,
    sourceStampParts: {
      manifestDigest: p.manifest_digest,
      correctionsDigest: p.corrections_digest,
      sidecarDigest: p.sidecar_digest,
      generation: p.generation,
    },
  };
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

/* P4-6 (I-NC14, I-NC15, AC-14/AC-15): one tag per browser tab load, not per
   correction -- "a session version" (I-NC14), the same role a run version
   plays for the oracle pipeline (server.py's _write_correction_record docstring:
   "an external oracle pass tags every record it writes with the same version
   string"). `author` is a fixed "user:app" -- there is no multi-user identity
   in this app (single operator, per SPEC's own "single user on Tailscale is a
   deployment fact" framing) -- distinct only in that it starts with "user:",
   which is the one thing P4-2's server-side enforcement (author.startswith
   ("user:")) actually checks. Regenerated on reload, which is fine: a
   "session" ending on reload is the correct granularity here. */
const CORRECTION_AUTHOR = "user:app";
const CORRECTION_SESSION_VERSION = `user-session-${uuid()}`;

export interface CkoCorrectResult {
  status: string;
  chunk_index: number | null;
  correction_status?: string;
  answer: string;
}

/* Submits a write-back correction (P4-6). Never called for `verbatim: false`
   content -- that gate lives in the caller (BlockEditor.tsx), per I-NC15's
   "the user is not asked, and nothing is written": this function issuing no
   request is what AC-14 asserts at the network layer, so the gate has to be
   before the call, not inside it. author/version are fixed here, not
   parameters -- every write-back from this app's note editor is the same
   "who" (I-NC14: user-initiated, attributed as `user:*`), so there is
   nothing for a caller to legitimately vary. */
export async function ckoCorrect(
  sourceId: string,
  contentType: string,
  originalText: string,
  correctedText: string,
  reason: string,
): Promise<CkoCorrectResult> {
  const res = await ckoFetch("/correct", {
    method: "POST",
    body: JSON.stringify({
      source_id: sourceId,
      content_type: contentType,
      original_text: originalText,
      corrected_text: correctedText,
      reason,
      author: CORRECTION_AUTHOR,
      version: CORRECTION_SESSION_VERSION,
    }),
  });
  return res.json() as Promise<CkoCorrectResult>;
}

/* R1: POST /retrieve — frontend pre-fetches passages before the goclaw turn so
   the model synthesizes from evidence rather than deciding to call retrieve.sh.
   Field name is `q` (not `query`) — confirmed live during PoC. Default n=8
   matches what the grounding investigation proved was actually needed.
   md_path and locator are mutually exclusive (server-flag-gated). */
export interface CkoRetrieveResult {
  source_id: string;
  timestamp: string | null;
  content_type: string;
  text: string;
  frame_path: string | null;
  chunk_index: number;
  /** Server-flag-gated: present when the server returns filesystem paths. */
  md_path?: string;
  /** Server-flag-gated: present when the server returns locator strings (mutually exclusive with md_path). */
  locator?: string;
  corrected?: boolean;
  corrections?: unknown;
}

export async function ckoRetrieve(
  q: string,
  opts: { sourceId?: string; sourceIds?: string[]; n?: number; frames?: boolean } = {},
): Promise<CkoRetrieveResult[]> {
  const res = await ckoFetch("/retrieve", {
    method: "POST",
    body: JSON.stringify({
      q,
      ...(opts.sourceIds ? { source_ids: opts.sourceIds } : opts.sourceId ? { source_id: opts.sourceId } : {}),
      n: opts.n ?? 8,
      ...(opts.frames === false ? { frames: false } : {}),
    }),
  });
  const body = (await res.json()) as { results: CkoRetrieveResult[] };
  return body.results;
}

/* Authenticated frame fetch (P2-5): an <img src> can't carry X-API-Key, so
   frame images are fetched here and handed back as an object URL. Caller owns
   revoking it (URL.revokeObjectURL) once done. relPath is a manifest-relative
   frame_path as media-worker actually returns it -- e.g.
   "frames/abc123/abc123-visual-001.jpg" -- i.e. relative to the memory
   volume root, not to the /frames route's own mount point. server.py's
   `/frames/<rel>` route resolves <rel> under FRAMES_ROOT, which IS that
   volume's frames/ subdirectory, so the leading "frames/" segment already
   present in the stored value must be stripped here, not repeated -- found
   404ing in the real UI (P2-5 was the first caller to ever exercise this
   path; nothing here rewrites the frame_path value itself, I-NC23). */
export async function ckoFrameObjectUrl(relPath: string): Promise<string> {
  const res = await ckoFetch(`/frames/${relPath.replace(/^\/+/, "").replace(/^frames\//, "")}`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

/* CR-SPEC Phase B: capability listing + run history. */

export async function ckoListCapabilities(): Promise<Capability[]> {
  const res = await ckoFetch("/capabilities");
  const body = (await res.json()) as { capabilities: Capability[] };
  return body.capabilities;
}

export async function ckoListCapabilityRuns(
  name: string,
  opts: { sourceId?: string; limit?: number } = {},
): Promise<CapabilityRun[]> {
  const params = new URLSearchParams();
  if (opts.sourceId) params.set("source_id", opts.sourceId);
  if (opts.limit) params.set("limit", String(opts.limit));
  const qs = params.toString();
  const res = await ckoFetch(
    `/capabilities/${encodeURIComponent(name)}/runs${qs ? `?${qs}` : ""}`,
  );
  const body = (await res.json()) as { runs: CapabilityRun[] };
  return body.runs;
}

/* CR-SPEC Phase A: capability run API. trial: true bypasses the active-only
   gate (ADR-19) — needed for first runs before promotion. */
export async function ckoRunCapability(
  name: string,
  sourceId: string,
  opts: { trial?: boolean } = {},
): Promise<{ run_id: string }> {
  const res = await ckoFetch(`/capabilities/${encodeURIComponent(name)}/run`, {
    method: "POST",
    body: JSON.stringify({ source_id: sourceId, trial: opts.trial ?? false }),
  });
  return res.json() as Promise<{ run_id: string }>;
}

/* One note generator (2026-11-23): a document the CKO does not hold -- pasted
   text, a docx read in the browser, transcribed audio -- runs the SAME source-
   scope capability by sending its text instead of a source_id (manifest
   input.text_input; the server skips the digest stages). A text over the
   manifest's max_chars is rejected by the server with `text_too_long`. */
export async function ckoRunCapabilityOnText(
  name: string,
  text: string,
  opts: { trial?: boolean } = {},
): Promise<{ run_id: string }> {
  const res = await ckoFetch(`/capabilities/${encodeURIComponent(name)}/run`, {
    method: "POST",
    body: JSON.stringify({ text, trial: opts.trial ?? false }),
  });
  return res.json() as Promise<{ run_id: string }>;
}

/* C-2 (CR-SPEC §5.1/ADR-CR4): the passage_set/answer-scope counterpart of
   ckoRunCapability above. Distinct function rather than an overload -- the
   two scopes' bodies share no fields with `source` scope's (no source_id),
   so a single signature would need every field optional and lose the
   "which capability wants what" clarity at call sites. */
export async function ckoRunReasoningCapability(
  name: string,
  body:
    | { scope: "passage_set"; passages: CkoRetrieveResult[]; question: string }
    | { scope: "answer"; passages: CkoRetrieveResult[]; answerText: string }
    // ADR-CR9: knowledge scope carries no passages -- a bare question the
    // model answers from its own parametric knowledge.
    | { scope: "knowledge"; question: string },
  opts: { trial?: boolean } = {},
): Promise<{ run_id: string }> {
  const payload =
    body.scope === "passage_set"
      ? { passages: body.passages, question: body.question, trial: opts.trial ?? false }
      : body.scope === "knowledge"
        ? { question: body.question, trial: opts.trial ?? false }
        : { passages: body.passages, answer_text: body.answerText, trial: opts.trial ?? false };
  const res = await ckoFetch(`/capabilities/${encodeURIComponent(name)}/run`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return res.json() as Promise<{ run_id: string }>;
}

export async function ckoGetCapabilityRun(runId: string): Promise<CapabilityRun> {
  const res = await ckoFetch(`/capabilities/runs/${encodeURIComponent(runId)}`);
  return res.json() as Promise<CapabilityRun>;
}

const CAPABILITY_POLL_INTERVAL_MS = 3_000;
const CAPABILITY_POLL_MAX_MS = 900_000; // generate_notes v2 writes the note section by section (several model calls): 2-5 min on long videos

export async function ckoPollCapabilityRun(
  runId: string,
  signal?: AbortSignal,
): Promise<CapabilityRun> {
  const start = Date.now();
  while (true) {
    if (signal?.aborted) throw new CkoError("Cancelled");
    const run = await ckoGetCapabilityRun(runId);
    if (run.state !== "queued" && run.state !== "running") return run;
    if (Date.now() - start > CAPABILITY_POLL_MAX_MS) {
      throw new CkoError("Capability run timed out waiting for completion.");
    }
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(resolve, CAPABILITY_POLL_INTERVAL_MS);
      signal?.addEventListener("abort", () => { clearTimeout(timer); reject(new CkoError("Cancelled")); }, { once: true });
    });
  }
}

/* F-5 (CR-SPEC §11.4, ADR-CR8b): capability gap listing for the operator
 *  backlog view. Read-only — never triggers run, promotion, or training. */

export interface CapabilityGapRecord {
  id: string;
  requested_name: string;
  arguments: unknown;
  description: string | null;
  desired_input_scope: string | null;
  desired_output_type: string | null;
  example: string | null;
  one_shot_trace: string | null;
  /* Ship 2 (CAPABILITY-GAP-LOOP-SHIPS.md): Gemma-drafted content, data on
   *  the gap row until an operator clicks Author (I-CR13). */
  draft_name: string | null;
  draft_manifest: string | null;
  draft_prompt: string | null;
  draft_schema: string | null;
  authored_at: string | null;
  created_at: string;
}

export async function ckoListCapabilityGaps(limit = 100): Promise<CapabilityGapRecord[]> {
  const res = await ckoFetch(`/capability_gaps?limit=${limit}`);
  const body = (await res.json()) as { gaps: CapabilityGapRecord[] };
  return body.gaps;
}

/* Ship 2 item 3: operator inline-edits a draft, or discards it. */
export async function ckoUpdateCapabilityGapDrafts(
  gapId: string,
  fields: Partial<Pick<CapabilityGapRecord, "draft_name" | "draft_manifest" | "draft_prompt" | "draft_schema">>,
): Promise<void> {
  await ckoFetch(`/capability_gaps/${encodeURIComponent(gapId)}`, {
    method: "PATCH",
    body: JSON.stringify(fields),
  });
}

export async function ckoDiscardCapabilityGapDrafts(gapId: string): Promise<void> {
  await ckoFetch(`/capability_gaps/${encodeURIComponent(gapId)}`, {
    method: "PATCH",
    body: JSON.stringify({ discard: true }),
  });
}

/* Ship 2 item 4: the `[Author]` action -- writes the gap's drafts to the
 *  registry as `proposed`. The human authoring action ADR-10/I-CR13
 *  require; never sets `active` (that is still only ever /promote). */
export async function ckoAuthorCapabilityGap(
  gapId: string,
): Promise<{ id: string; name: string; status: string; authored_at: string }> {
  const res = await ckoFetch(`/capability_gaps/${encodeURIComponent(gapId)}/author`, {
    method: "POST",
    body: JSON.stringify({}),
  });
  return res.json() as Promise<{ id: string; name: string; status: string; authored_at: string }>;
}

/* Ship 1 (CAPABILITY-GAP-LOOP-SHIPS.md): operator-triggered promotion of a
 *  manifest that already has a succeeded run as evidence. This calls the
 *  same /promote route an operator would otherwise curl -- I-CR13's
 *  "operator promotion" requirement is satisfied by the human click, not
 *  weakened by giving it a button. */
export async function ckoPromoteCapability(
  name: string,
  runId: string,
): Promise<{ status: string; id?: string; version: number }> {
  const res = await ckoFetch(`/capabilities/${encodeURIComponent(name)}/promote`, {
    method: "POST",
    body: JSON.stringify({ run_id: runId }),
  });
  return res.json() as Promise<{ status: string; id?: string; version: number }>;
}

/* One synchronous decide readout (POST /v1/systemone): {state, questions} -> per-question probabilities.
   Question ids and option keys are opaque to the substrate. */
export interface CkoDecision {
  id: string;
  answer?: string;
  probabilities?: Record<string, number>;
  abstained?: boolean | string;
  /* set only for a calibrated decision with an imported policy (decide.py decision_policies) */
  zone?: "act" | "gather" | "skip" | null;
}

/* A declared decision (media-worker/decisions/<id>.json): the question, the state template's NAME, and what each
   zone means as an action + learner-facing notice. Fetched, never hardcoded; cached per page load. */
export interface DecisionDeclaration {
  id: string;
  question: { id: string; kind: "choice"; text: string; options: Array<{ key: string; text: string }> };
  state_template: string;
  zones: Partial<Record<"act" | "gather" | "skip", { action: string; notice?: string }>>;
}
const declarationCache = new Map<string, Promise<DecisionDeclaration>>();
export function ckoDecisionDeclaration(id: string): Promise<DecisionDeclaration> {
  let p = declarationCache.get(id);
  if (!p) {
    p = ckoFetch(`/v1/decisions/${encodeURIComponent(id)}`)
      .then((r) => r.json())
      .then((b: { declaration: DecisionDeclaration }) => b.declaration);
    p.catch(() => declarationCache.delete(id)); // a failed fetch is retried next time
    declarationCache.set(id, p);
  }
  return p;
}
export async function ckoDecide(
  state: string,
  questions: Array<{ id: string; kind: "choice"; text: string; options: Array<{ key: string; text: string }> }>,
  caller: string,
): Promise<CkoDecision[]> {
  const res = await ckoFetch("/v1/systemone", { method: "POST", body: JSON.stringify({ state, questions, caller }) });
  const body = (await res.json()) as { decisions: CkoDecision[] };
  return body.decisions;
}
