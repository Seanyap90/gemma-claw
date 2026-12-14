import { useMemo, useRef, useState } from "react";
import { useEffect } from "react";
import { triageDrills, triageExplain, triageGrade, TriageUnavailable } from "./client";
import type { TriageCardRow, TriageDrill, TriageExplanation, TriageFamilies, TriageGrade } from "./types";

type Answer = { row?: string; quote?: string; command?: string; rows?: Record<string, string>; differs?: string };

function Card({ rows }: { rows: TriageCardRow[] }) {
  return (
    <ul className="rounded border border-line p-2 text-xs text-ink-muted" aria-label="Family card">
      {rows.map((r) => (
        <li key={r.id}>{r.rank}. {r.cause} — proof: <code>{r.proves_it.join(" + ")}</code></li>
      ))}
    </ul>
  );
}

function Player({ drill, answer, set }: { drill: TriageDrill; answer: Answer; set: (a: Answer) => void }) {
  if (drill.type === "A")
    return (
      <div className="flex flex-col gap-2">
        <p className="text-sm font-medium">{drill.prompt}</p>
        <div role="group" aria-label="Evidence" className="rounded border border-line p-2 font-mono text-xs">
          {drill.paste.split("\n").map((line, i) => (
            <button
              key={i}
              type="button"
              disabled={!line.trim()}
              aria-pressed={answer.quote === line.trim()}
              onClick={() => set({ ...answer, quote: line.trim() })}
              className={`block w-full whitespace-pre-wrap text-left ${answer.quote === line.trim() ? "bg-accent-soft" : ""}`}
            >
              {line || " "}
            </button>
          ))}
        </div>
        <p className="text-xs text-ink-muted">Click the one line that proves the cause, then pick the cause.</p>
        {drill.options.map((o) => (
          <label key={o.id} className="text-sm">
            <input type="radio" name="cause" checked={answer.row === o.id} onChange={() => set({ ...answer, row: o.id })} /> {o.cause}
          </label>
        ))}
      </div>
    );
  if (drill.type === "B")
    return (
      <div className="flex flex-col gap-2">
        <p className="whitespace-pre-wrap text-sm font-medium">{drill.prompt}</p>
        <input
          aria-label="First command"
          value={answer.command ?? ""}
          onChange={(e) => set({ command: e.target.value })}
          className="rounded border border-line p-1 font-mono text-sm"
        />
      </div>
    );
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm font-medium">{drill.prompt}</p>
      {drill.pastes.map((p) => (
        <div key={p.slot} className="flex flex-col gap-1">
          <pre className="whitespace-pre-wrap rounded border border-line p-2 text-xs">{p.text}</pre>
          <select
            aria-label={`Cause for paste ${p.slot + 1}`}
            value={answer.rows?.[String(p.slot)] ?? ""}
            onChange={(e) => set({ ...answer, rows: { ...answer.rows, [String(p.slot)]: e.target.value } })}
            className="rounded border border-line p-1 text-sm"
          >
            <option value="">Which cause?</option>
            {drill.options.map((o) => <option key={o.id} value={o.id}>{o.cause}</option>)}
          </select>
        </div>
      ))}
      {drill.differences.map((d) => (
        <label key={d} className="text-sm">
          <input type="radio" name="differs" checked={answer.differs === d} onChange={() => set({ ...answer, differs: d })} /> {d}
        </label>
      ))}
    </div>
  );
}

const ready = (d: TriageDrill, a: Answer) =>
  d.type === "A" ? !!a.row && !!a.quote
  : d.type === "B" ? !!a.command?.trim()
  : !!a.differs && d.pastes.every((p) => a.rows?.[String(p.slot)]);

export default function DrillTab({ pack, data }: { pack: string; data: TriageFamilies }) {
  const [family, setFamily] = useState("");
  const [stage, setStage] = useState(1);
  const [n, setN] = useState(5);
  const [drills, setDrills] = useState<TriageDrill[] | null>(null);
  const [i, setI] = useState(0);
  const [answer, setAnswer] = useState<Answer>({});
  const [result, setResult] = useState<TriageGrade | null>(null);
  const [score, setScore] = useState<Array<{ ok: boolean; ms: number }>>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const started = useRef(0);

  const start = async () => {
    setMsg(null);
    try {
      const r = await triageDrills(pack, { family: family || undefined, stage, n });
      setDrills(r.drills);
      setI(0); setAnswer({}); setResult(null); setScore([]);
      started.current = Date.now();
      if (r.drills.length === 0) setMsg("No drills for that choice yet. Accept more rows in the Pack tab.");
    } catch (e) {
      setMsg(e instanceof TriageUnavailable ? e.message : "Could not load drills.");
    }
  };

  const submit = async () => {
    if (!drills) return;
    const ms = Date.now() - started.current;
    try {
      const { status, data: g } = await triageGrade(pack, drills[i].id, answer, ms);
      if (status !== 200) return setMsg(g.error ?? "Could not grade that.");
      setResult(g);
      setScore((s) => [...s, { ok: g.correct, ms }]);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Could not grade that.");
    }
  };

  const top = useRef<HTMLParagraphElement>(null);
  const next = () => {
    setI(i + 1); setAnswer({}); setResult(null); setMsg(null); started.current = Date.now();
    /* the new drill starts at the top of the panel: bring it into view so the change is visible */
    requestAnimationFrame(() => top.current?.scrollIntoView?.({ block: "start" }));
  };

  const summary = useMemo(() => {
    const t = score.map((s) => s.ms).sort((a, b) => a - b);
    return { ok: score.filter((s) => s.ok).length, median: t.length ? Math.round(t[Math.floor(t.length / 2)] / 1000) : 0 };
  }, [score]);

  if (!drills || (drills.length === 0))
    return (
      <div className="flex flex-col gap-3">
        {msg && <p role="status" className="rounded border border-line p-2 text-sm">{msg}</p>}
        <label className="text-sm">Family{" "}
          <select aria-label="Family" value={family} onChange={(e) => setFamily(e.target.value)} className="rounded border border-line p-1">
            <option value="">Mixed</option>
            {data.families.map((f) => <option key={f.family} value={f.family}>{f.symptom}</option>)}
          </select>
        </label>
        <label className="text-sm">Stage{" "}
          <select aria-label="Stage" value={stage} onChange={(e) => setStage(Number(e.target.value))} className="rounded border border-line p-1">
            <option value={1}>1 · with the family card</option>
            <option value={2}>2 · card hidden</option>
            <option value={3}>3 · card hidden, answer faster</option>
          </select>
        </label>
        <label className="text-sm">How many{" "}
          <input aria-label="How many" type="number" min={1} max={50} value={n} onChange={(e) => setN(Math.max(1, Math.min(50, Number(e.target.value) || 1)))} className="w-16 rounded border border-line p-1" />
        </label>
        <button onClick={start} className="self-start rounded bg-accent-soft px-3 py-1">Start drill</button>
      </div>
    );

  if (i >= drills.length)
    return (
      <div className="flex flex-col gap-2">
        <h2 className="font-semibold">Done</h2>
        <p>{summary.ok} of {drills.length} correct · median {summary.median}s per drill</p>
        <button onClick={() => setDrills(null)} className="self-start rounded bg-accent-soft px-3 py-1">Another round</button>
      </div>
    );

  const d = drills[i];
  return (
    <div className="flex flex-col gap-3">
      {msg && <p role="status" className="rounded border border-line p-2 text-sm">{msg}</p>}
      <p ref={top} className="text-sm font-semibold">Drill {i + 1} of {drills.length} <span className="font-normal text-ink-muted">· {summary.ok} correct so far</span></p>
      {d.card && <Card rows={d.card} />}
      <Player drill={d} answer={answer} set={setAnswer} />
      {!result ? (
        <button onClick={submit} disabled={!ready(d, answer)} className="self-start rounded bg-accent-soft px-3 py-1">Check</button>
      ) : (
        <div role="status" aria-label="Result" className="rounded border border-line p-3 text-sm">
          <p className="font-semibold">{result.correct ? "Correct" : "Not quite"}</p>
          <ExpectedView expected={result.expected} />
          {result.deciding_line && <p className="text-ink-muted">The deciding line: <code>{result.deciding_line}</code></p>}
          {!result.correct && result.explanation_ref && <Why key={drills[i].id} pack={pack} ref_={result.explanation_ref} />}
          <button onClick={next} className="mt-2 rounded bg-accent-soft px-3 py-1">{i + 1 < drills.length ? "Next" : "Finish"}</button>
        </div>
      )}
    </div>
  );
}

/* "Why?": a cached explanation by the local model. Asking never blocks grading or Next; while the model works
   we look again every few seconds. */
function Why({ pack, ref_ }: { pack: string; ref_: { row: string; other: string } }) {
  const [asked, setAsked] = useState(false);
  const [e, setE] = useState<TriageExplanation | null>(null);
  useEffect(() => {
    if (!asked) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const look = async () => {
      try {
        const r = await triageExplain(pack, ref_.row, ref_.other);
        if (!alive) return;
        setE(r);
        if (r.state === "pending" || r.state === "busy") timer = setTimeout(look, 3000);
      } catch {
        if (alive) setE({ state: "failed", reason: "The server could not be reached." });
      }
    };
    void look();
    return () => { alive = false; clearTimeout(timer); };
  }, [asked, pack, ref_.row, ref_.other]);
  if (!asked) return <button onClick={() => setAsked(true)} className="mt-2 mr-2 rounded border border-line px-3 py-1">Why?</button>;
  if (!e || e.state === "pending" || e.state === "busy")
    return <p className="mt-2 text-ink-muted">{e?.state === "busy" ? "Another model job is running; waiting…" : "The local model is writing an explanation… (you can carry on)"}</p>;
  if (e.state === "ready")
    return <div className="mt-2 rounded bg-card/50 p-2"><p>{e.explanation}</p><p className="text-xs text-ink-muted">{e.label}</p></div>;
  return <p className="mt-2 text-ink-muted">{e.state === "none" ? "No explanation is stored for this pair." : `No explanation: ${e.reason ?? "it failed"}.`}</p>;
}

function ExpectedView({ expected }: { expected: Record<string, unknown> }) {
  const cause = expected.cause as string | undefined;
  const command = expected.command as string | undefined;
  const differs = expected.differs as string | undefined;
  return (
    <>
      {cause && <p>The cause: {cause}</p>}
      {command && <p>The first command: <code>{command}</code></p>}
      {differs && <p>What tells them apart: {differs}</p>}
    </>
  );
}
