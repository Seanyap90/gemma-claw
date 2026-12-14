/* Wire types for /cko/triage/* (TRIAGE-SPEC §4.1, §4.3). Vertical-local: the substrate types are untouched (BC-11). */

export interface TriageDoc {
  url: string;
  title: string;
  version: string;
}

export interface TriageSource {
  source_id: string;
  t_sec: number;
  quote: string;
}

export interface TriageRow {
  id: string;
  pack: string;
  version: number;
  status: "draft" | "active" | "quarantined" | "retired";
  layer: string;
  family: string;
  rank: number;
  symptom: string;
  cause: string;
  proves_it: Array<{ kind: string; text?: string; pattern?: string; key?: string; equals?: string; within?: string }>;
  confused_with?: Array<{ row: string; differs: string }>;
  next_command: string[];
  fix: string;
  verify: string;
  docs: TriageDoc[] | "none-known";
  sources: TriageSource[];
  examples: Array<{ text: string; from: unknown }>;
  family_meta?: { first_command?: string[] };
  seed_update?: boolean;
}

export interface TriageFamily {
  family: string;
  layer: string;
  symptom: string;
  first_command: string[];
  rows: TriageRow[];
}

export interface TriageFamilies {
  pack: string;
  layers: string[];
  families: TriageFamily[];
}

export interface TriagePackSummary {
  pack: string;
  counts: Record<string, number>;
  seed_updates: number;
}

export interface TriageLintIssue {
  row: string;
  code: string;
  message: string;
}

export interface TriageAnchor {
  row: string;
  source_id: string;
  recorded_t_sec: number;
  found_t_sec: number | null;
  state: "ok" | "moved" | "changed" | "detached" | "unreadable" | "authored";
}

/* a draft from draft_triage_rows: a row plus the lint issues the stage found */
export type TriageDraft = TriageRow & { lint_issues?: TriageLintIssue[] };

export interface TriageCardRow {
  id: string;
  rank: number;
  cause: string;
  proves_it: string[];
}

interface DrillBase {
  id: string;
  prompt: string;
  card?: TriageCardRow[];
}
export type TriageDrill =
  | (DrillBase & { type: "A"; paste: string; options: Array<{ id: string; cause: string }> })
  | (DrillBase & { type: "B"; family: string })
  | (DrillBase & {
      type: "C";
      pastes: Array<{ slot: number; text: string }>;
      options: Array<{ id: string; cause: string }>;
      differences: string[];
    });

export interface TriageGrade {
  correct: boolean;
  expected: Record<string, unknown>;
  deciding_line: string | null;
  explanation_ref?: { row: string; other: string } | null;
}

export interface TriageExplanation {
  state: "ready" | "pending" | "busy" | "failed" | "none";
  explanation?: string;
  label?: string;
  reason?: string;
}
