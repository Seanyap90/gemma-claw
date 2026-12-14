/* Renderer for capability outputs shaped like drafted triage rows (draft_triage_rows). Registered by the
   vertical's bootstrap; the shape check is `triage_rows[]`, which no other renderer claims. */
import type { TriageDraft } from "./types";

export function TriageRowsOutput({ output }: { output: unknown }) {
  const o = output as { triage_rows?: TriageDraft[]; dropped?: { quote?: number; no_proof?: number } };
  const rows = o.triage_rows ?? [];
  if (rows.length === 0) return <p className="text-sm text-ink-faint">No triage rows could be drafted from this source.</p>;
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold text-ink-dim">
        {rows.length} drafted row{rows.length !== 1 ? "s" : ""}
        {o.dropped ? ` · dropped: ${(o.dropped.quote ?? 0) + (o.dropped.no_proof ?? 0)} not backed by the source` : ""}
      </p>
      {rows.map((r) => (
        <div key={r.id} className="rounded-lg border border-edge bg-card/50 px-3 py-2">
          <p className="text-sm font-semibold text-ink">{r.symptom}</p>
          <p className="text-sm text-ink-dim">Cause: {r.cause}</p>
          <p className="text-xs text-ink-faint">
            Proof: {r.proves_it.map((p) => (p.kind === "absent" ? `absent: ${p.text} (in ${p.within})` : p.text)).join(" + ")}
          </p>
          {(r.lint_issues?.length ?? 0) > 0 && <p className="text-xs text-danger-ink">Needs work: {r.lint_issues!.map((i) => i.message).join("; ")}</p>}
        </div>
      ))}
    </div>
  );
}
