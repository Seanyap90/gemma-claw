import { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Loader2,
  Play,
  Wand2,
} from "lucide-react";
import {
  ckoListCapabilities,
  ckoListCapabilityRuns,
  ckoRunCapability,
  ckoPollCapabilityRun,
} from "../lib/cko/client";
import { capabilityLabel } from "../lib/cko/capabilityLabels";
import { renderMarkdown } from "../lib/markdown";
import { ClaimVerificationCard } from "./chat/ChatWidgets";
import type { Capability, CapabilityRun, AnnotatedAnswer, CoverageReport, DecomposedAnswer } from "../lib/types";

/* ---- Typed output renderers (spec §3.2) -------------------------------- */

function RenderedOutput({ run }: { run: CapabilityRun }) {
  const [showRaw, setShowRaw] = useState(false);

  if (run.state === "failed") {
    return (
      <div className="rounded-lg border border-danger-ink/30 bg-danger-soft px-3 py-2 text-sm text-danger-ink">
        {run.error || "Capability run failed."}
      </div>
    );
  }
  if (run.state !== "succeeded" && run.state !== "degraded") return null;
  const output = run.output;
  if (!output) return <p className="text-sm text-ink-faint">No output.</p>;

  const outputType = guessOutputType(run);

  return (
    <div className="space-y-2">
      {outputType === "note_markdown" && <NoteMarkdownOutput output={output} />}
      {outputType === "flashcard_set" && <FlashcardSetOutput output={output} />}
      {outputType === "annotated_answer" && <AnnotatedAnswerOutput output={output} />}
      {outputType === "coverage_report" && <CoverageReportOutput output={output} />}
      {outputType === "decomposed_answer" && <DecomposedAnswerOutput output={output} />}
      {outputType === "unknown" && <FallbackOutput output={output} />}

      {outputType !== "unknown" && (
        <div>
          <button
            onClick={() => setShowRaw((p) => !p)}
            className="flex items-center gap-1 text-xs text-ink-faint hover:text-ink-dim"
          >
            {showRaw ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
            View raw
          </button>
          {showRaw && (
            <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap rounded-lg border border-edge bg-card p-3 text-xs">
              {JSON.stringify(output, null, 2)}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

function guessOutputType(run: CapabilityRun): string {
  const label = capabilityLabel(run.manifest_name);
  const hint = label.outputHint;
  const output = run.output as Record<string, unknown> | null;
  if (!output || typeof output !== "object") return "unknown";

  if (hint === "note_markdown" || typeof (output as Record<string, unknown>).markdown === "string") return "note_markdown";
  if (hint === "flashcard_set" || Array.isArray((output as Record<string, unknown>).cards)) return "flashcard_set";
  if (hint === "annotated_answer" || (Array.isArray((output as Record<string, unknown>).claims) && typeof (output as Record<string, unknown>).answer === "string")) return "annotated_answer";
  if (hint === "coverage_report" || (Array.isArray((output as Record<string, unknown>).covered) && Array.isArray((output as Record<string, unknown>).not_covered))) return "coverage_report";
  if (hint === "decomposed_answer" || (Array.isArray((output as Record<string, unknown>).sub_questions) && typeof (output as Record<string, unknown>).merged === "string")) return "decomposed_answer";
  return "unknown";
}

function NoteMarkdownOutput({ output }: { output: unknown }) {
  const md = (output as Record<string, unknown>).markdown as string ?? JSON.stringify(output);
  return (
    <div
      className="prose-nitro max-w-none text-sm leading-relaxed text-ink"
      dangerouslySetInnerHTML={{ __html: renderMarkdown(md) }}
    />
  );
}

function FlashcardSetOutput({ output }: { output: unknown }) {
  const cards = ((output as Record<string, unknown>).cards as { front: string; back: string; topic?: string }[]) ?? [];
  if (cards.length === 0) return <p className="text-sm text-ink-faint">No cards generated.</p>;
  return (
    <div className="space-y-2">
      <p className="text-xs font-semibold text-ink-dim">{cards.length} card{cards.length !== 1 ? "s" : ""}</p>
      {cards.map((c, i) => (
        <div key={i} className="rounded-lg border border-edge bg-card/50 px-3 py-2">
          <p className="text-sm font-semibold text-ink">{c.front}</p>
          <p className="mt-1 text-sm text-ink-dim">{c.back}</p>
          {c.topic && <p className="mt-0.5 text-xs text-ink-faint">{c.topic}</p>}
        </div>
      ))}
    </div>
  );
}

function AnnotatedAnswerOutput({ output }: { output: unknown }) {
  const result = output as AnnotatedAnswer;
  return (
    <div className="space-y-2">
      <div
        className="prose-nitro max-w-none text-sm leading-relaxed text-ink"
        dangerouslySetInnerHTML={{ __html: renderMarkdown(result.answer ?? "") }}
      />
      <ClaimVerificationCard result={result} />
    </div>
  );
}

function CoverageReportOutput({ output }: { output: unknown }) {
  const report = output as CoverageReport;
  return (
    <div className="space-y-3 text-sm">
      {report.covered?.length > 0 && (
        <div>
          <p className="font-semibold text-emerald-600">Covered ({report.covered.length})</p>
          <ul className="mt-1 space-y-0.5 text-ink-dim">
            {report.covered.map((item, i) => <li key={i}>- {item}</li>)}
          </ul>
        </div>
      )}
      {report.partial?.length > 0 && (
        <div>
          <p className="font-semibold text-amber-600">Partial ({report.partial.length})</p>
          <ul className="mt-1 space-y-0.5 text-ink-dim">
            {report.partial.map((item, i) => <li key={i}>- {item}</li>)}
          </ul>
        </div>
      )}
      {report.not_covered?.length > 0 && (
        <div>
          <p className="font-semibold text-red-600">Not covered ({report.not_covered.length})</p>
          <ul className="mt-1 space-y-0.5 text-ink-dim">
            {report.not_covered.map((item, i) => <li key={i}>- {item}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

function DecomposedAnswerOutput({ output }: { output: unknown }) {
  const result = output as DecomposedAnswer;
  return (
    <div className="space-y-3 text-sm">
      {result.sub_questions?.map((q, i) => (
        <div key={i} className="rounded-lg border border-edge bg-card/50 px-3 py-2">
          <p className="font-semibold text-ink">{q}</p>
          {result.sub_answers?.[i] && (
            <p className="mt-1 text-ink-dim">{result.sub_answers[i]}</p>
          )}
        </div>
      ))}
      {result.merged && (
        <div className="border-t border-edge pt-3">
          <p className="text-xs font-semibold text-ink-dim">Merged answer</p>
          <div
            className="prose-nitro mt-1 max-w-none text-sm leading-relaxed text-ink"
            dangerouslySetInnerHTML={{ __html: renderMarkdown(result.merged) }}
          />
        </div>
      )}
    </div>
  );
}

function FallbackOutput({ output }: { output: unknown }) {
  return (
    <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg border border-edge bg-card p-3 text-sm">
      {typeof output === "string" ? output : JSON.stringify(output, null, 2)}
    </pre>
  );
}

/* ---- Note-scoped run history (spec §3.3) -------------------------------- */

function NoteRunHistory({ sourceId }: { sourceId: string }) {
  const [expanded, setExpanded] = useState(false);
  const [runs, setRuns] = useState<CapabilityRun[]>([]);
  const [loading, setLoading] = useState(false);
  const [expandedRun, setExpandedRun] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const caps = await ckoListCapabilities();
      const sourceScoped = caps.filter((c) => c.runnable && c.input.scope === "source");
      const allRuns: CapabilityRun[] = [];
      for (const cap of sourceScoped) {
        try {
          const r = await ckoListCapabilityRuns(cap.name, { sourceId, limit: 10 });
          allRuns.push(...r);
        } catch { /* skip */ }
      }
      allRuns.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
      setRuns(allRuns);
    } catch {
      setRuns([]);
    } finally {
      setLoading(false);
    }
  }, [sourceId]);

  useEffect(() => {
    if (expanded) void load();
  }, [expanded, load]);

  return (
    <div className="mt-4 border-t border-edge pt-3">
      <button
        onClick={() => setExpanded((p) => !p)}
        className="flex items-center gap-1.5 text-sm font-semibold text-ink-dim hover:text-ink"
      >
        {expanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
        Past runs on this note
      </button>
      {expanded && (
        <div className="mt-2 space-y-2">
          {loading ? (
            <Loader2 className="size-4 animate-spin text-ink-faint" />
          ) : runs.length === 0 ? (
            <p className="text-xs text-ink-faint">No capability runs for this source yet.</p>
          ) : (
            runs.map((r) => {
              const label = capabilityLabel(r.manifest_name);
              const isExpanded = expandedRun === r.run_id;
              return (
                <div key={r.run_id} className="rounded-lg border border-edge bg-card/50 px-3 py-2">
                  <button
                    onClick={() => setExpandedRun(isExpanded ? null : r.run_id)}
                    className="flex w-full items-center gap-2 text-left"
                  >
                    <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${stateColor(r.state)}`}>
                      {r.state}
                    </span>
                    <span className="flex-1 text-sm font-semibold text-ink">{label.title}</span>
                    <span className="text-xs text-ink-faint">{formatTime(r.created_at)}</span>
                    {isExpanded ? <ChevronDown className="size-3 text-ink-faint" /> : <ChevronRight className="size-3 text-ink-faint" />}
                  </button>
                  {isExpanded && (
                    <div className="mt-2">
                      <RenderedOutput run={r} />
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      )}
    </div>
  );
}

function formatTime(iso: string): string {
  try { return new Date(iso).toLocaleString(); } catch { return iso; }
}

function stateColor(state: string): string {
  if (state === "succeeded") return "text-emerald-600 bg-emerald-500/10";
  if (state === "failed") return "text-danger-ink bg-danger-soft";
  if (state === "running" || state === "queued") return "text-accent bg-accent-softer";
  return "text-ink-faint bg-card";
}

/* ---- "Do more with this note" primary affordance (spec §3.1) ------------ */

export default function NoteCapabilities({
  note,
}: {
  note: { sourceId?: string | null; title: string };
}) {
  const sourceId = note.sourceId;
  if (!sourceId) return null;

  return <NoteCapabilitiesInner sourceId={sourceId} noteTitle={note.title} />;
}

function NoteCapabilitiesInner({
  sourceId,
  noteTitle,
}: {
  sourceId: string;
  noteTitle: string;
}) {
  const [open, setOpen] = useState(false);
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [loading, setLoading] = useState(false);
  const [runningCap, setRunningCap] = useState<string | null>(null);
  const [lastRun, setLastRun] = useState<CapabilityRun | null>(null);
  const [historyKey, setHistoryKey] = useState(0);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setLoading(true);
    ckoListCapabilities()
      .then((caps) => {
        if (!cancelled) {
          setCapabilities(caps.filter((c) => c.runnable && c.input.scope === "source"));
        }
      })
      .catch(() => { if (!cancelled) setCapabilities([]); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open]);

  async function handleRun(cap: Capability) {
    if (runningCap) return;
    setRunningCap(cap.name);
    setLastRun(null);
    try {
      const { run_id } = await ckoRunCapability(cap.name, sourceId);
      const result = await ckoPollCapabilityRun(run_id);
      setLastRun(result);
      setHistoryKey((k) => k + 1);
    } catch (e) {
      setLastRun({
        run_id: "",
        manifest_name: cap.name,
        manifest_version: 0,
        source_id: sourceId,
        state: "failed",
        stages: [],
        output: null,
        error: e instanceof Error ? e.message : "Run failed.",
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      });
    } finally {
      setRunningCap(null);
    }
  }

  return (
    <div className="space-y-0">
      {/* The trigger */}
      <button
        onClick={() => setOpen((p) => !p)}
        className="flex items-center gap-2 rounded-xl border border-edge bg-card px-3 py-2 text-sm font-semibold text-ink-dim shadow-soft hover:bg-card-hover hover:text-ink"
      >
        <Wand2 className="size-4" />
        Do more with this note
        <ChevronDown className={`size-3.5 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>

      {/* Capability list + results */}
      {open && (
        <div className="mt-3 rounded-xl border border-edge bg-card p-4 shadow-soft">
          <p className="mb-1 text-xs text-ink-faint">
            Source: <span className="font-semibold text-ink-dim">{noteTitle}</span>
          </p>

          {loading ? (
            <div className="flex items-center gap-2 py-4 text-ink-faint">
              <Loader2 className="size-4 animate-spin" />
              <span className="text-sm">Loading capabilities…</span>
            </div>
          ) : capabilities.length === 0 ? (
            <p className="py-4 text-sm text-ink-faint">No source-scoped capabilities available.</p>
          ) : (
            <div className="mt-2 space-y-2">
              {capabilities.map((cap) => {
                const label = capabilityLabel(cap.name);
                const isRunning = runningCap === cap.name;
                return (
                  <div key={cap.name}>
                    <button
                      onClick={() => void handleRun(cap)}
                      disabled={runningCap !== null}
                      className="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left transition hover:bg-card-hover disabled:opacity-50"
                    >
                      {isRunning ? (
                        <Loader2 className="size-4 shrink-0 animate-spin text-accent" />
                      ) : (
                        <Play className="size-4 shrink-0 text-accent" />
                      )}
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-semibold text-ink">{label.title}</p>
                        {label.blurb && <p className="text-xs text-ink-faint">{label.blurb}</p>}
                      </div>
                    </button>

                    {lastRun && lastRun.manifest_name === cap.name && (
                      <div className="ml-7 mt-2 mb-2">
                        <RenderedOutput run={lastRun} />
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <NoteRunHistory key={historyKey} sourceId={sourceId} />
        </div>
      )}
    </div>
  );
}
