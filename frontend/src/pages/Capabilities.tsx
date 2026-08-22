import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Layers, Loader2, Play } from "lucide-react";
import {
  ckoListCapabilities,
  ckoListCapabilityRuns,
  ckoRunCapability,
  ckoRunReasoningCapability,
  ckoPollCapabilityRun,
  ckoGetSources,
  ckoRetrieve,
  type CkoSourceSummary,
} from "../lib/cko/client";
import type { Capability, CapabilityRun } from "../lib/types";

function RunOutput({ run }: { run: CapabilityRun }) {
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
  if (typeof output === "string") {
    return <pre className="whitespace-pre-wrap rounded-lg bg-card p-3 text-sm">{output}</pre>;
  }
  return (
    <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-lg border border-edge bg-card p-3 text-sm">
      {JSON.stringify(output, null, 2)}
    </pre>
  );
}

function formatTime(iso: string): string {
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function stateColor(state: string): string {
  if (state === "succeeded") return "text-emerald-600 bg-emerald-500/10";
  if (state === "failed") return "text-danger-ink bg-danger-soft";
  if (state === "running" || state === "queued") return "text-accent bg-accent-softer";
  return "text-ink-faint bg-card";
}

function RunHistorySection({
  capabilityName,
  sourceId,
}: {
  capabilityName: string;
  sourceId: string;
}) {
  const [runs, setRuns] = useState<CapabilityRun[]>([]);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [expandedRun, setExpandedRun] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await ckoListCapabilityRuns(capabilityName, {
        sourceId,
        limit: 20,
      });
      setRuns(result);
    } catch {
      setRuns([]);
    } finally {
      setLoading(false);
    }
  }, [capabilityName, sourceId]);

  useEffect(() => {
    if (expanded) void load();
  }, [expanded, load]);

  return (
    <div className="mt-2">
      <button
        onClick={() => setExpanded((p) => !p)}
        className="flex items-center gap-1 text-xs font-semibold text-ink-faint hover:text-ink-dim"
      >
        {expanded ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        Past runs
      </button>
      {expanded && (
        <div className="mt-1 space-y-1">
          {loading ? (
            <Loader2 className="size-4 animate-spin text-ink-faint" />
          ) : runs.length === 0 ? (
            <p className="text-xs text-ink-faint">No runs for this source yet.</p>
          ) : (
            runs.map((r) => (
              <div key={r.run_id} className="rounded-lg border border-edge bg-card/50 px-3 py-2">
                <button
                  onClick={() => setExpandedRun((p) => (p === r.run_id ? null : r.run_id))}
                  className="flex w-full items-center gap-2 text-left"
                >
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-semibold ${stateColor(r.state)}`}
                  >
                    {r.state}
                  </span>
                  <span className="flex-1 text-xs text-ink-faint">{formatTime(r.created_at)}</span>
                  {expandedRun === r.run_id ? (
                    <ChevronDown className="size-3 text-ink-faint" />
                  ) : (
                    <ChevronRight className="size-3 text-ink-faint" />
                  )}
                </button>
                {expandedRun === r.run_id && (
                  <div className="mt-2">
                    <RunOutput run={r} />
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}

export default function Capabilities() {
  const [capabilities, setCapabilities] = useState<Capability[]>([]);
  const [sources, setSources] = useState<CkoSourceSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedSource, setSelectedSource] = useState<string>("");
  const [runningCap, setRunningCap] = useState<string | null>(null);
  const [lastRun, setLastRun] = useState<CapabilityRun | null>(null);
  const [historyKey, setHistoryKey] = useState(0);
  /* C-8 (AC-11/AC-12): passage_set-scoped capabilities (decompose_and_answer,
     coverage_report) need a question, not just a source -- retrieved here
     against the selected source, same n=8 pre-fetch R1 uses, then handed to
     the capability as an already-fetched passage set (this route never
     retrieves server-side on the caller's behalf). */
  const [question, setQuestion] = useState<string>("");

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const [caps, srcs] = await Promise.all([ckoListCapabilities(), ckoGetSources()]);
        if (cancelled) return;
        setCapabilities(caps.filter((c) => c.runnable));
        setSources(srcs);
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load capabilities.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleRun(cap: Capability) {
    if (!selectedSource || runningCap) return;
    if (cap.input.scope === "passage_set" && !question.trim()) return;
    setRunningCap(cap.name);
    setLastRun(null);
    try {
      const { run_id } =
        cap.input.scope === "passage_set"
          ? await ckoRunReasoningCapability(cap.name, {
              scope: "passage_set",
              passages: await ckoRetrieve(question, { sourceId: selectedSource, n: 8 }),
              question,
            })
          : await ckoRunCapability(cap.name, selectedSource);
      const result = await ckoPollCapabilityRun(run_id);
      setLastRun(result);
      setHistoryKey((k) => k + 1);
    } catch (e) {
      setLastRun({
        run_id: "",
        manifest_name: cap.name,
        manifest_version: 0,
        source_id: selectedSource,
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
    <div className="px-4 py-6 sm:px-6 lg:px-10 lg:py-8">
      <div className="flex items-center gap-3">
        <Layers className="size-6 shrink-0 text-accent" />
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl lg:text-4xl">Capabilities</h1>
      </div>
      <p className="mt-1 text-base text-ink-faint lg:text-lg">
        Browse, run, and review capability runs against your knowledge sources.
      </p>

      {error && (
        <div className="mt-4 rounded-xl border border-danger-ink/30 bg-danger-soft px-4 py-3 text-sm font-semibold text-danger-ink">
          {error}
        </div>
      )}

      {loading ? (
        <div className="mt-16 flex justify-center text-ink-faint">
          <Loader2 className="size-6 animate-spin" />
        </div>
      ) : capabilities.length === 0 ? (
        <div className="mt-16 flex flex-col items-center gap-1 py-16 text-center">
          <p className="font-display text-lg font-semibold text-ink-dim">No active capabilities</p>
          <p className="text-sm text-ink-faint">
            Capabilities need to be promoted to active before they appear here.
          </p>
        </div>
      ) : (
        <>
          <div className="mt-6">
            <label className="block text-sm font-semibold text-ink-dim">
              Source
              <select
                value={selectedSource}
                onChange={(e) => {
                  setSelectedSource(e.target.value);
                  setLastRun(null);
                }}
                className="mt-1 block w-full max-w-md rounded-xl border border-edge bg-card px-3 py-2 text-sm shadow-soft"
              >
                <option value="">Select a source…</option>
                {sources.map((s) => (
                  <option key={s.source_id} value={s.source_id}>
                    {s.source_id}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {capabilities.some((c) => c.input.scope === "passage_set") && (
            <div className="mt-3">
              <label className="block text-sm font-semibold text-ink-dim">
                Question (for decomposition / coverage capabilities)
                <input
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  placeholder="What do you want to ask about this source?"
                  className="mt-1 block w-full max-w-md rounded-xl border border-edge bg-card px-3 py-2 text-sm shadow-soft"
                />
              </label>
            </div>
          )}

          <div className="mt-6 space-y-3">
            {capabilities.map((cap) => (
              <div
                key={cap.name}
                className="rounded-card border border-edge bg-card p-4 shadow-soft"
              >
                <div className="flex items-center gap-3">
                  <div className="min-w-0 flex-1">
                    <h2 className="font-display text-sm font-bold">{cap.name}</h2>
                    <p className="text-xs text-ink-faint">
                      scope: {cap.input.scope} &middot; output: {cap.output.type}
                    </p>
                  </div>
                  {(cap.input.scope === "source" || cap.input.scope === "passage_set") && (
                    <button
                      onClick={() => void handleRun(cap)}
                      disabled={
                        !selectedSource ||
                        runningCap !== null ||
                        (cap.input.scope === "passage_set" && !question.trim())
                      }
                      className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 font-display text-sm font-bold text-white transition hover:bg-accent-hover disabled:opacity-50"
                    >
                      {runningCap === cap.name ? (
                        <Loader2 className="size-4 animate-spin" />
                      ) : (
                        <Play className="size-4" />
                      )}
                      Run
                    </button>
                  )}
                </div>

                {lastRun && lastRun.manifest_name === cap.name && (
                  <div className="mt-3">
                    <p className="mb-1 text-xs font-semibold text-ink-faint">Latest result</p>
                    <RunOutput run={lastRun} />
                  </div>
                )}

                {selectedSource && (
                  <RunHistorySection
                    key={`${cap.name}-${selectedSource}-${historyKey}`}
                    capabilityName={cap.name}
                    sourceId={selectedSource}
                  />
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
