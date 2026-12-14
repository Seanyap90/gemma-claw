import { useCallback, useEffect, useState } from "react";
import { ckoGetSource, ckoGetSources, ckoPollCapabilityRun, type CkoSourceSummary } from "../cko/client";
import {
  triageAnchors, triageExplainProgress, triageLint, triagePutRow, triageRows, triageSetStatus, triageStartDraft, triageTidy, TriageUnavailable,
} from "./client";
import type { TriageAnchor, TriageDraft, TriageLintIssue, TriageRow } from "./types";

/* source id -> the video's own title (its CKO manifest title), kept for the session so the picker does not refetch */
const TITLES = new Map<string, string>();

async function loadTitles(ids: string[], onTitle: () => void) {
  const todo = ids.filter((id) => !TITLES.has(id));
  let next = 0;
  const worker = async () => {
    while (next < todo.length) {
      const id = todo[next++];
      try {
        const t = (await ckoGetSource(id)).manifest?.title?.trim();
        if (t) { TITLES.set(id, t); onTitle(); }
      } catch { /* keep the id as the label */ }
    }
  };
  await Promise.all(Array.from({ length: 6 }, worker));
}

const proofText = (p: TriageRow["proves_it"][number]) =>
  p.kind === "absent" ? `absent: ${p.text} (in ${p.within})` : (p.text ?? p.pattern ?? `${p.key} = ${p.equals}`);

const ACTIONS: Array<{ label: string; status: TriageRow["status"] }> = [
  { label: "Accept", status: "active" },
  { label: "Quarantine", status: "quarantined" },
  { label: "Retire", status: "retired" },
];

function DraftEditor({ draft, onDone, onCancel }: { draft: TriageDraft; onDone: (d: TriageDraft) => void; onCancel: () => void }) {
  const [symptom, setSymptom] = useState(draft.symptom);
  const [cause, setCause] = useState(draft.cause);
  const [fix, setFix] = useState(draft.fix);
  const [check, setCheck] = useState(draft.next_command.join("\n"));
  const [proof, setProof] = useState(draft.proves_it.filter((p) => p.kind === "contains").map((p) => p.text ?? "").join("\n"));
  const [example, setExample] = useState(draft.examples[0]?.text ?? "");
  const lines = (s: string) => s.split("\n").map((l) => l.trim()).filter(Boolean);
  const field = "w-full rounded border border-line p-1 text-sm";
  const done = () => {
    const kept = draft.proves_it.filter((p) => p.kind !== "contains");
    const proves = [...lines(proof).map((text) => ({ kind: "contains", text })), ...kept];
    const examples = example.trim() ? [{ ...(draft.examples[0] ?? { from: "authored" }), text: example }, ...draft.examples.slice(1)] : draft.examples.slice(1);
    /* the server lints again when the row is saved, so the old lint result is dropped */
    onDone({ ...draft, symptom, cause, fix, next_command: lines(check), proves_it: proves, examples, lint_issues: undefined });
  };
  return (
    <div className="mt-2 flex flex-col gap-2" aria-label="Edit draft">
      <label className="text-xs">Symptom<input aria-label="Symptom" value={symptom} onChange={(e) => setSymptom(e.target.value)} className={field} /></label>
      <label className="text-xs">Cause<input aria-label="Cause" value={cause} onChange={(e) => setCause(e.target.value)} className={field} /></label>
      <label className="text-xs">Proof phrases (one per line; all must be in the paste)
        <textarea aria-label="Proof phrases" value={proof} onChange={(e) => setProof(e.target.value)} rows={2} className={`${field} font-mono`} /></label>
      <label className="text-xs">Check (one command per line)
        <textarea aria-label="Check" value={check} onChange={(e) => setCheck(e.target.value)} rows={2} className={`${field} font-mono`} /></label>
      <label className="text-xs">Fix
        <textarea aria-label="Fix" value={fix} onChange={(e) => setFix(e.target.value)} rows={2} className={field} /></label>
      <label className="text-xs">Example output
        <textarea aria-label="Example output" value={example} onChange={(e) => setExample(e.target.value)} rows={6} className={`${field} font-mono`} /></label>
      <div className="flex gap-2">
        <button type="button" onClick={async () => setExample(await triageTidy(example).catch(() => example))}>Tidy lines</button>
        <button type="button" onClick={done}>Done</button>
        <button type="button" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

export default function PackTab({ pack, onChanged }: { pack: string; onChanged: () => void }) {
  const [rows, setRows] = useState<TriageRow[]>([]);
  const [explainP, setExplainP] = useState<{ total: number; ready: number } | null>(null);
  const [issues, setIssues] = useState<Record<string, TriageLintIssue[]>>({});
  const [drafts, setDrafts] = useState<TriageDraft[]>([]);
  const [sources, setSources] = useState<CkoSourceSummary[]>([]);
  const [sourceId, setSourceId] = useState("");
  const [, setTitleTick] = useState(0);
  const [pasted, setPasted] = useState("");
  const [running, setRunning] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [anchors, setAnchors] = useState<TriageAnchor[] | null>(null);
  const [editing, setEditing] = useState<{ id: string; json: string } | null>(null);
  const [editingDraft, setEditingDraft] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      setRows(await triageRows(pack));
      const byRow: Record<string, TriageLintIssue[]> = {};
      for (const i of await triageLint(pack).catch(() => [])) (byRow[i.row] ??= []).push(i);
      setIssues(byRow);
      setExplainP(await triageExplainProgress(pack).catch(() => null));
    } catch (e) {
      setMsg(e instanceof TriageUnavailable ? e.message : "Could not load rows.");
    }
  }, [pack]);

  useEffect(() => {
    setDrafts([]); // drafts belong to the pack they were made for
    void reload();
    ckoGetSources()
      .then((s) => { setSources(s); void loadTitles(s.map((x) => x.source_id), () => setTitleTick((n) => n + 1)); })
      .catch(() => undefined);
  }, [reload]);

  const draft = async () => {
    if (running) return; // second click while a run is in flight: ignored here, and refused by the server too
    setMsg(null);
    setRunning(true);
    try {
      const { status, data } = await triageStartDraft(sourceId ? { source_id: sourceId } : { text: pasted });
      if (status !== 202 || !data.run_id) {
        setMsg(status === 409 && data.error?.includes("not_runnable") ? "Drafting is not promoted yet." : (data.error ?? `Could not start (${status}).`));
        return;
      }
      setMsg(data.notice ?? null);
      const run = await ckoPollCapabilityRun(data.run_id);
      const out = run.output as { triage_rows?: TriageDraft[] } | null;
      setDrafts(run.state === "succeeded" && out?.triage_rows ? out.triage_rows : []);
      setMsg(run.state === "succeeded" ? `${out?.triage_rows?.length ?? 0} row(s) drafted.` : `Draft run ${run.state}.`);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Draft failed.");
    } finally {
      setRunning(false);
    }
  };

  const guarded = (fn: () => Promise<void>) => async () => {
    try {
      await fn();
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Something went wrong.");
    }
  };

  /* create_only: a drafted row never replaces an existing row with the same id (the server answers 409) */
  const saveDraft = (d: TriageDraft, status: TriageRow["status"]) => guarded(async () => {
    const { lint_issues: _ignored, ...row } = d;
    const { status: http, data } = await triagePutRow({ ...row, pack, status, create_only: true });
    if (http !== 200) return setMsg(data.error ?? "Save failed.");
    setMsg(data.demoted ? `Saved as draft: ${data.lint.map((i) => i.message).join("; ")}` : `Saved as ${data.row.status}.`);
    setDrafts((ds) => ds.filter((x) => x.id !== d.id));
    await reload();
    onChanged();
  });

  const setStatus = (r: TriageRow, status: TriageRow["status"]) => guarded(async () => {
    const { status: http, data } = await triageSetStatus(pack, r.id, status);
    setMsg(http === 200 ? null : (data.error ?? "Failed."));
    await reload();
    onChanged();
  });

  const saveEdit = async () => {
    if (!editing) return;
    try {
      const { status: http, data } = await triagePutRow({ ...JSON.parse(editing.json), pack, id: editing.id });
      setMsg(http === 200 ? (data.demoted ? `Saved as draft: ${data.lint.map((i) => i.message).join("; ")}` : "Saved.") : (data.error ?? "Save failed."));
      if (http === 200) setEditing(null);
      await reload();
      onChanged();
    } catch {
      setMsg("That is not valid JSON.");
    }
  };

  const bad = (anchors ?? []).filter((a) => a.state !== "ok" && a.state !== "authored");
  const unreadable = bad.some((a) => a.state === "unreadable");

  return (
    <div className="flex flex-col gap-6">
      {msg && <p role="status" className="rounded border border-line p-2 text-sm">{msg}</p>}

      <section aria-label="Draft rows" className="flex flex-col gap-2">
        <h2 className="font-semibold">Draft rows</h2>
        <p className="text-sm text-ink-muted">The local model drafts rows from a source or pasted text; you accept them. Chat will be slower while a draft runs.</p>
        <select aria-label="Course source" value={sourceId} onChange={(e) => setSourceId(e.target.value)} className="rounded border border-line p-1">
          <option value="">Pasted text instead…</option>
          {[...sources]
            .sort((a, b) => (TITLES.get(a.source_id) ?? a.source_id).localeCompare(TITLES.get(b.source_id) ?? b.source_id))
            .map((s) => <option key={s.source_id} value={s.source_id}>{TITLES.get(s.source_id) ?? s.source_id}</option>)}
        </select>
        {!sourceId && <textarea aria-label="Pasted text" value={pasted} onChange={(e) => setPasted(e.target.value)} rows={5} className="rounded border border-line p-2" />}
        <button onClick={draft} disabled={running || (!sourceId && !pasted.trim())} className="self-start rounded bg-accent-soft px-3 py-1">
          {running ? "Drafting…" : "Draft rows"}
        </button>
        {drafts.map((d) => (
          <article key={d.id} className="rounded border border-line p-3 text-sm">
            <h3 className="font-medium">{d.symptom} → {d.cause}</h3>
            <p className="text-ink-muted">Proof: {d.proves_it.map((p) => p.text).join(" + ")}</p>
            <p className="text-ink-muted">Check: {d.next_command.length ? d.next_command.map((c) => <code key={c} className="mr-2">{c}</code>) : "none found in the source"}</p>
            <p className="text-ink-muted">Fix: {d.fix || "none found in the source"}</p>
            {d.examples.map((e, i) => <pre key={i} className="overflow-x-auto rounded bg-card/50 p-2 text-xs">{e.text}</pre>)}
            <p className="text-ink-muted">Source: “{d.sources[0]?.quote}”</p>
            {(d.lint_issues?.length ?? 0) > 0 && <p className="text-danger-ink">Lint: {d.lint_issues!.map((i) => i.message).join("; ")}</p>}
            {editingDraft === d.id ? (
              <DraftEditor draft={d} onCancel={() => setEditingDraft(null)}
                onDone={(nd) => { setDrafts((ds) => ds.map((x) => (x.id === d.id ? nd : x))); setEditingDraft(null); }} />
            ) : (
            <div className="mt-2 flex gap-2">
              <button disabled={(d.lint_issues?.length ?? 0) > 0} onClick={saveDraft(d, "active")}>Accept</button>
              <button onClick={() => setEditingDraft(d.id)}>Edit</button>
              <button onClick={saveDraft(d, "draft")}>Keep as draft</button>
              <button onClick={() => setDrafts((ds) => ds.filter((x) => x.id !== d.id))}>Reject</button>
            </div>
            )}
          </article>
        ))}
      </section>

      <section aria-label="Stored rows" className="flex flex-col gap-2">
        <h2 className="font-semibold">Rows in this pack</h2>
        {explainP && explainP.total > 0 && (
          <p className="text-xs text-ink-muted">Explanations ready: {explainP.ready} of {explainP.total} (written one at a time after you accept a row)</p>
        )}
        {rows.length === 0 && <p className="text-ink-muted">No rows yet.</p>}
        {rows.map((r) => {
          const problems = (issues[r.id] ?? []).filter((i) => i.code !== "family-first-command" || r.rank === 1);
          return (
            <article key={r.id} className="rounded border border-line p-3 text-sm">
              <h3 className="font-medium">
                {r.symptom} → {r.cause} <span className="text-ink-muted">· {r.status} · v{r.version}</span>
              </h3>
              <p className="text-xs text-ink-muted">{r.id}</p>
              {r.seed_update && <p className="text-callout-ink">A newer seed version of this row is available (yours is kept).</p>}
              <p className="mt-1 text-ink-muted">Proof: <code>{r.proves_it.map(proofText).join(" + ")}</code></p>
              <p className="text-ink-muted">Check: {r.next_command.length ? r.next_command.map((c) => <code key={c} className="mr-2">{c}</code>) : "none"}</p>
              <p className="text-ink-muted">Fix: {r.fix || "none"}</p>
              {problems.length > 0 && (
                <p className="text-danger-ink">Needs work: {problems.map((i) => i.message).join("; ")}</p>
              )}
              <div className="mt-1 flex flex-wrap gap-2">
                {ACTIONS.filter((a) => a.status !== r.status).map((a) => (
                  <button key={a.status} onClick={setStatus(r, a.status)}>{a.label}</button>
                ))}
                <button onClick={() => setEditing({ id: r.id, json: JSON.stringify(r, null, 2) })}>Edit</button>
              </div>
            </article>
          );
        })}
        {editing && (
          <div className="flex flex-col gap-2">
            <textarea aria-label="Row JSON" value={editing.json} onChange={(e) => setEditing({ ...editing, json: e.target.value })} rows={14} className="rounded border border-line p-2 font-mono text-xs" />
            <div className="flex gap-2">
              <button onClick={saveEdit}>Save row</button>
              <button onClick={guarded(async () => {
                try {
                  const row = JSON.parse(editing.json) as TriageRow;
                  const examples = await Promise.all(row.examples.map(async (e) => ({ ...e, text: await triageTidy(e.text) })));
                  setEditing({ ...editing, json: JSON.stringify({ ...row, examples }, null, 2) });
                } catch { setMsg("That is not valid JSON."); }
              })}>Tidy example lines</button>
              <button onClick={() => setEditing(null)}>Cancel</button>
            </div>
          </div>
        )}
      </section>

      <section aria-label="Anchors" className="flex flex-col gap-2">
        <h2 className="font-semibold">Source anchors</h2>
        <button className="self-start" onClick={guarded(async () => setAnchors(await triageAnchors(pack)))}>Check anchors</button>
        {anchors && (bad.length === 0 ? <p className="text-ink-muted">All anchors resolve.</p> : (
          <>
            {unreadable && <p className="text-ink-muted">Some sources could not be read just now; check again before acting on those.</p>}
            <ul>{bad.map((a, i) => <li key={i}>{a.row}: {a.state} ({a.source_id})</li>)}</ul>
          </>
        ))}
      </section>
    </div>
  );
}
