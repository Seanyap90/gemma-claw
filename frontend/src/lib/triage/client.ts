/* API client over the existing /cko proxy (ckoFetch adds the key; no proxy change). */
import { ckoFetch, CkoError } from "../cko/client";
import type { TriageExplanation, TriageDrill, TriageGrade, TriageAnchor, TriageFamilies, TriageLintIssue, TriagePackSummary, TriageRow } from "./types";

/* Every triage call can fail because media-worker is stopped or runs an image without the vertical:
   callers show one clear state for that, never a crash. */
export class TriageUnavailable extends Error {
  constructor(message: string) {
    super(message);
    this.name = "TriageUnavailable";
  }
}

async function getJson<T>(path: string): Promise<T> {
  try {
    const res = await ckoFetch(path);
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof CkoError) {
      throw new TriageUnavailable(
        e.status === 404
          ? "The server does not have the Triage feature yet."
          : e.status
            ? `Triage is unavailable (server said ${e.status}).`
            : "Triage is unavailable: the server cannot be reached.",
      );
    }
    throw new TriageUnavailable("Triage is unavailable.");
  }
}

export const triagePacks = async (): Promise<TriagePackSummary[]> =>
  (await getJson<{ packs: TriagePackSummary[] }>("/triage/packs")).packs;

export const triageFamilies = (pack: string): Promise<TriageFamilies> =>
  getJson<TriageFamilies>(`/triage/families?pack=${encodeURIComponent(pack)}`);

export const triageRows = async (pack: string, status?: string): Promise<TriageRow[]> =>
  (await getJson<{ rows: TriageRow[] }>(`/triage/rows?pack=${encodeURIComponent(pack)}${status ? `&status=${status}` : ""}`)).rows;

export const triageAnchors = async (pack: string): Promise<TriageAnchor[]> =>
  (await getJson<{ anchors: TriageAnchor[] }>(`/triage/anchors?pack=${encodeURIComponent(pack)}`)).anchors;

/* Write calls keep the server's own message (lint failures, a refused second run) instead of a generic one. */
async function sendJson<T>(path: string, method: string, body: unknown): Promise<{ status: number; data: T }> {
  try {
    const res = await ckoFetch(path, { method, body: JSON.stringify(body) });
    return { status: res.status, data: (await res.json()) as T };
  } catch (e) {
    if (e instanceof CkoError && e.status) return { status: e.status, data: { error: e.message } as T };
    throw new TriageUnavailable("Triage is unavailable: the server cannot be reached.");
  }
}

export const triagePutRow = (row: Partial<TriageRow> & { id: string; pack: string; create_only?: boolean }) =>
  sendJson<{ row: TriageRow; lint: TriageLintIssue[]; demoted: boolean; error?: string }>(
    `/triage/rows/${row.id}`, "PUT", row);

export const triageSetStatus = (pack: string, id: string, status: TriageRow["status"]) =>
  sendJson<{ row?: TriageRow; lint?: TriageLintIssue[]; error?: string }>(`/triage/rows/${id}/status`, "POST", { pack, status });

export const triageStartDraft = (body: { source_id?: string; text?: string; trial?: boolean }) =>
  sendJson<{ run_id?: string; notice?: string; error?: string }>("/triage/draft", "POST", body);

/* lint issues for every row of a pack (POST because it computes; nothing is stored) */
export const triageLint = async (pack: string): Promise<TriageLintIssue[]> =>
  (await sendJson<{ issues: TriageLintIssue[] }>(`/triage/lint?pack=${encodeURIComponent(pack)}`, "POST", {})).data.issues ?? [];

export const triageDrills = (pack: string, opts: { family?: string; stage: number; n: number }) =>
  getJson<{ seed: string; drills: TriageDrill[] }>(
    `/triage/drills?pack=${encodeURIComponent(pack)}&stage=${opts.stage}&n=${opts.n}${opts.family ? `&family=${encodeURIComponent(opts.family)}` : ""}`);

export const triageGrade = (pack: string, drillId: string, answer: unknown, ms: number) =>
  sendJson<TriageGrade & { error?: string }>("/triage/drills/grade", "POST", { pack, drill_id: drillId, answer, ms });

export const triageExplain = (pack: string, row: string, other: string) =>
  getJson<TriageExplanation>(`/triage/explain?pack=${encodeURIComponent(pack)}&row=${encodeURIComponent(row)}&other=${encodeURIComponent(other)}`);

export const triageExplainProgress = (pack: string) =>
  getJson<{ total: number; ready: number }>(`/triage/explain/progress?pack=${encodeURIComponent(pack)}`);

/* only whitespace changes (see the server's tidy.py): run-together terminal text gets neat lines */
export const triageTidy = async (text: string): Promise<string> =>
  (await sendJson<{ text?: string }>("/triage/tidy", "POST", { text })).data.text ?? text;
