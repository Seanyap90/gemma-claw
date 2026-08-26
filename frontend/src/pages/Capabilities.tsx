import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight, FlaskConical, Layers, Lightbulb, Loader2, Play } from "lucide-react";
import {
  ckoListCapabilities,
  ckoListCapabilityRuns,
  ckoListCapabilityGaps,
  ckoRunCapability,
  ckoRunReasoningCapability,
  ckoPromoteCapability,
  ckoPollCapabilityRun,
  ckoGetSources,
  ckoGetSource,
  ckoRetrieve,
  ckoUpdateCapabilityGapDrafts,
  ckoDiscardCapabilityGapDrafts,
  ckoAuthorCapabilityGap,
  type CkoSourceSummary,
  type CapabilityGapRecord,
} from "../lib/cko/client";
import { capabilityLabel } from "../lib/cko/capabilityLabels";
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

/* Ship 2 items 3-4 (CAPABILITY-GAP-LOOP-SHIPS.md): review a Gemma-drafted
 *  manifest/prompt/schema attached to a gap. Editable before authoring --
 *  [Author] saves any pending edits then writes the files to the registry
 *  as `proposed` (I-CR13's human authoring action); [Discard] clears the
 *  drafts but keeps the gap itself (the demand signal is still real). */
function DraftReview({
  record,
  onChanged,
}: {
  record: CapabilityGapRecord;
  onChanged: () => void;
}) {
  const [manifestText, setManifestText] = useState(record.draft_manifest ?? "");
  const [promptText, setPromptText] = useState(record.draft_prompt ?? "");
  const [schemaText, setSchemaText] = useState(record.draft_schema ?? "");
  const [busy, setBusy] = useState<"author" | "discard" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleAuthor() {
    setBusy("author");
    setError(null);
    try {
      await ckoUpdateCapabilityGapDrafts(record.id, {
        draft_manifest: manifestText,
        draft_prompt: promptText,
        draft_schema: schemaText,
      });
      await ckoAuthorCapabilityGap(record.id);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Author failed.");
    } finally {
      setBusy(null);
    }
  }

  async function handleDiscard() {
    setBusy("discard");
    setError(null);
    try {
      await ckoDiscardCapabilityGapDrafts(record.id);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Discard failed.");
    } finally {
      setBusy(null);
    }
  }

  if (record.authored_at) {
    return (
      <div className="rounded-lg border border-emerald-600/30 bg-emerald-500/10 px-3 py-2 text-xs font-semibold text-emerald-600">
        Authored as &quot;{record.draft_name}&quot; on {formatTime(record.authored_at)} — see it under
        Registry → Awaiting promotion.
      </div>
    );
  }

  return (
    <div className="space-y-2 rounded-lg border border-amber-600/30 bg-amber-500/5 p-3">
      <p className="text-xs font-semibold text-ink-dim">
        Drafted capability{record.draft_name ? `: ${record.draft_name}` : ""}
      </p>
      <label className="block text-xs font-semibold text-ink-faint">
        Manifest (JSON)
        <textarea
          value={manifestText}
          onChange={(e) => setManifestText(e.target.value)}
          rows={8}
          spellCheck={false}
          className="mt-1 block w-full rounded-lg border border-edge bg-card p-2 font-mono text-xs"
        />
      </label>
      <label className="block text-xs font-semibold text-ink-faint">
        Prompt (markdown)
        <textarea
          value={promptText}
          onChange={(e) => setPromptText(e.target.value)}
          rows={6}
          spellCheck={false}
          className="mt-1 block w-full rounded-lg border border-edge bg-card p-2 font-mono text-xs"
        />
      </label>
      <label className="block text-xs font-semibold text-ink-faint">
        Output schema (JSON)
        <textarea
          value={schemaText}
          onChange={(e) => setSchemaText(e.target.value)}
          rows={5}
          spellCheck={false}
          className="mt-1 block w-full rounded-lg border border-edge bg-card p-2 font-mono text-xs"
        />
      </label>
      <div className="flex items-center gap-2">
        <button
          onClick={() => void handleAuthor()}
          disabled={busy !== null}
          className="rounded-lg bg-accent px-3 py-1.5 text-xs font-bold text-white transition hover:bg-accent-hover disabled:opacity-50"
        >
          {busy === "author" ? "Authoring…" : "Author"}
        </button>
        <button
          onClick={() => void handleDiscard()}
          disabled={busy !== null}
          className="rounded-lg border border-edge px-3 py-1.5 text-xs font-semibold text-ink-dim transition hover:bg-card-hover disabled:opacity-50"
        >
          {busy === "discard" ? "Discarding…" : "Discard"}
        </button>
      </div>
      {error && <p className="text-xs text-danger-ink">{error}</p>}
    </div>
  );
}

/* F-5 (CR-SPEC §11.4, ADR-CR8b, I-CR14): operator-only demand backlog
 *  aggregated from capability_gaps. Ranks by frequency of identical
 *  requested_name. Read-only — nothing here triggers a run, promotion,
 *  or training step (AC-20). Ship 2's DraftReview (above) is the one
 *  exception, gated on a draft actually being present, and is still an
 *  explicit operator click, never automatic. */
function DemandBacklog() {
  const [gaps, setGaps] = useState<CapabilityGapRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedGap, setExpandedGap] = useState<string | null>(null);

  const load = useCallback(() => {
    ckoListCapabilityGaps(200)
      .then((g) => setGaps(g))
      .catch(() => setGaps([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  if (loading) {
    return (
      <div className="mt-16 flex justify-center text-ink-faint">
        <Loader2 className="size-6 animate-spin" />
      </div>
    );
  }

  if (gaps.length === 0) {
    return (
      <div className="mt-16 flex flex-col items-center gap-1 py-16 text-center">
        <p className="font-display text-lg font-semibold text-ink-dim">No capability requests yet</p>
        <p className="text-sm text-ink-faint">
          When users describe capabilities the system doesn&apos;t have, they appear here ranked by demand.
        </p>
      </div>
    );
  }

  const grouped = new Map<string, CapabilityGapRecord[]>();
  for (const g of gaps) {
    const key = g.description || g.requested_name;
    const list = grouped.get(key) || [];
    list.push(g);
    grouped.set(key, list);
  }
  const ranked = [...grouped.entries()].sort((a, b) => b[1].length - a[1].length);

  return (
    <div className="mt-6 space-y-3">
      {ranked.map(([desc, records]) => {
        const latest = records[0];
        const isExpanded = expandedGap === desc;
        return (
          <div key={desc} className="rounded-xl border border-edge bg-card px-4 py-3">
            <button
              onClick={() => setExpandedGap(isExpanded ? null : desc)}
              className="flex w-full items-start gap-3 text-left"
            >
              <Lightbulb className="mt-0.5 size-4 shrink-0 text-sky-600" />
              <div className="min-w-0 flex-1">
                <p className="font-semibold text-ink">{desc}</p>
                <div className="mt-0.5 flex items-center gap-3 text-xs text-ink-faint">
                  <span>{records.length} request{records.length > 1 ? "s" : ""}</span>
                  {latest.desired_input_scope && <span>Scope: {latest.desired_input_scope}</span>}
                  {latest.desired_output_type && <span>Output: {latest.desired_output_type}</span>}
                  <span>Latest: {formatTime(latest.created_at)}</span>
                </div>
              </div>
              {isExpanded ? (
                <ChevronDown className="mt-1 size-4 shrink-0 text-ink-faint" />
              ) : (
                <ChevronRight className="mt-1 size-4 shrink-0 text-ink-faint" />
              )}
            </button>
            {isExpanded && (
              <div className="ml-7 mt-3 space-y-3 border-t border-edge pt-3">
                {latest.example && (
                  <div>
                    <p className="text-xs font-semibold text-ink-dim">Example</p>
                    <p className="mt-0.5 text-sm text-ink">{latest.example}</p>
                  </div>
                )}
                {(() => {
                  const draftRecord = records.find((r) => r.draft_manifest) ?? null;
                  return draftRecord ? (
                    <DraftReview record={draftRecord} onChanged={load} />
                  ) : null;
                })()}
                <div>
                  <p className="text-xs font-semibold text-ink-dim">All requests ({records.length})</p>
                  <div className="mt-1 space-y-1">
                    {records.map((r) => (
                      <div key={r.id} className="flex items-center gap-2 text-xs text-ink-faint">
                        <span className="font-mono">{r.id.slice(0, 8)}</span>
                        <span>{formatTime(r.created_at)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/* Ship 1 items 1-2 (CAPABILITY-GAP-LOOP-SHIPS.md): operator-triggered trial
 *  run + promote for a `proposed` manifest, replacing curl/DevTools with a
 *  UI button. Deliberately separate from DemandBacklog above (which stays
 *  read-only telemetry, AC-20) -- there is no stored link between a demand
 *  row and a manifest name, so a drafted manifest is picked by the operator
 *  directly rather than inferred. */
function DraftedCapabilityRow({
  cap,
  sources,
  sourceTitles,
  onPromoted,
}: {
  cap: Capability;
  sources: CkoSourceSummary[];
  sourceTitles: Record<string, string>;
  onPromoted: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [selectedSource, setSelectedSource] = useState("");
  const [question, setQuestion] = useState("");
  const [running, setRunning] = useState(false);
  const [lastRun, setLastRun] = useState<CapabilityRun | null>(null);
  const [promoting, setPromoting] = useState(false);
  const [promoted, setPromoted] = useState(false);
  const [promoteError, setPromoteError] = useState<string | null>(null);

  const label = capabilityLabel(cap.name);
  const canTrial = cap.input.scope === "source" || cap.input.scope === "passage_set";

  async function handleTrialRun() {
    if (!selectedSource || running) return;
    if (cap.input.scope === "passage_set" && !question.trim()) return;
    setRunning(true);
    setLastRun(null);
    setPromoted(false);
    setPromoteError(null);
    try {
      const { run_id } =
        cap.input.scope === "passage_set"
          ? await ckoRunReasoningCapability(
              cap.name,
              { scope: "passage_set", passages: await ckoRetrieve(question, { sourceId: selectedSource, n: 8 }), question },
              { trial: true },
            )
          : await ckoRunCapability(cap.name, selectedSource, { trial: true });
      setLastRun(await ckoPollCapabilityRun(run_id));
    } catch (e) {
      setLastRun({
        run_id: "",
        manifest_name: cap.name,
        manifest_version: 0,
        source_id: selectedSource,
        state: "failed",
        stages: [],
        output: null,
        error: e instanceof Error ? e.message : "Trial run failed.",
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      });
    } finally {
      setRunning(false);
    }
  }

  async function handlePromote() {
    if (!lastRun || !lastRun.run_id || promoting) return;
    setPromoting(true);
    setPromoteError(null);
    try {
      await ckoPromoteCapability(cap.name, lastRun.run_id);
      setPromoted(true);
      onPromoted();
    } catch (e) {
      setPromoteError(e instanceof Error ? e.message : "Promote failed.");
    } finally {
      setPromoting(false);
    }
  }

  const canPromote = lastRun && (lastRun.state === "succeeded" || lastRun.state === "degraded") && lastRun.run_id;

  return (
    <div className="rounded-xl border border-edge bg-card px-4 py-3">
      <button onClick={() => setExpanded((p) => !p)} className="flex w-full items-start gap-3 text-left">
        <FlaskConical className="mt-0.5 size-4 shrink-0 text-amber-600" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-ink">{label.title}</p>
          <p className="mt-0.5 text-xs text-ink-faint">
            {cap.name} &middot; scope: {cap.input.scope} &middot; output: {cap.output.type}
          </p>
        </div>
        {expanded ? <ChevronDown className="mt-1 size-4 shrink-0 text-ink-faint" /> : <ChevronRight className="mt-1 size-4 shrink-0 text-ink-faint" />}
      </button>

      {expanded && (
        <div className="ml-7 mt-3 space-y-3 border-t border-edge pt-3">
          {!canTrial ? (
            <p className="text-xs text-ink-faint">
              Trial run for answer-scoped capabilities isn&apos;t supported from this UI yet — use the API directly.
            </p>
          ) : (
            <>
              <label className="block text-xs font-semibold text-ink-dim">
                Source
                <select
                  value={selectedSource}
                  onChange={(e) => setSelectedSource(e.target.value)}
                  className="mt-1 block w-full max-w-md rounded-lg border border-edge bg-card px-2 py-1.5 text-sm"
                >
                  <option value="">Select a source…</option>
                  {sources.map((s) => (
                    <option key={s.source_id} value={s.source_id}>
                      {sourceTitles[s.source_id] || s.source_id}
                    </option>
                  ))}
                </select>
              </label>

              {cap.input.scope === "passage_set" && (
                <label className="block text-xs font-semibold text-ink-dim">
                  Question
                  <input
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    placeholder="What do you want to ask about this source?"
                    className="mt-1 block w-full max-w-md rounded-lg border border-edge bg-card px-2 py-1.5 text-sm"
                  />
                </label>
              )}

              <button
                onClick={() => void handleTrialRun()}
                disabled={!selectedSource || running || (cap.input.scope === "passage_set" && !question.trim())}
                className="flex items-center gap-2 rounded-lg bg-accent px-3 py-1.5 text-xs font-bold text-white transition hover:bg-accent-hover disabled:opacity-50"
              >
                {running ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
                Trial run
              </button>

              {lastRun && (
                <div>
                  <p className="mb-1 text-xs font-semibold text-ink-faint">Trial output</p>
                  <RunOutput run={lastRun} />
                </div>
              )}

              {promoted ? (
                <p className="flex items-center gap-1.5 text-xs font-semibold text-emerald-600">
                  <CheckCircle2 className="size-3.5" /> Promoted — now active.
                </p>
              ) : canPromote ? (
                <button
                  onClick={() => void handlePromote()}
                  disabled={promoting}
                  className="flex items-center gap-2 rounded-lg border border-emerald-600 px-3 py-1.5 text-xs font-bold text-emerald-600 transition hover:bg-emerald-500/10 disabled:opacity-50"
                >
                  {promoting ? <Loader2 className="size-3.5 animate-spin" /> : <CheckCircle2 className="size-3.5" />}
                  Promote
                </button>
              ) : null}
              {promoteError && <p className="text-xs text-danger-ink">{promoteError}</p>}
            </>
          )}
        </div>
      )}
    </div>
  );
}

function DraftedCapabilities({
  sources,
  sourceTitles,
}: {
  sources: CkoSourceSummary[];
  sourceTitles: Record<string, string>;
}) {
  const [proposed, setProposed] = useState<Capability[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    ckoListCapabilities()
      .then((caps) => setProposed(caps.filter((c) => c.status === "proposed")))
      .catch(() => setProposed([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  if (loading) {
    return (
      <div className="mt-4 flex justify-center text-ink-faint">
        <Loader2 className="size-5 animate-spin" />
      </div>
    );
  }

  return (
    <div className="mt-8">
      <h2 className="font-display text-base font-bold text-ink">Awaiting promotion</h2>
      <p className="mt-0.5 text-xs text-ink-faint">
        Manifests authored offline (or via Author, below) but not yet promoted. Trial-run one against
        real data, then promote if the output looks right.
      </p>
      {proposed.length === 0 ? (
        <p className="mt-3 text-sm text-ink-faint">Nothing drafted yet.</p>
      ) : (
        <div className="mt-3 space-y-2">
          {proposed.map((cap) => (
            <DraftedCapabilityRow
              key={cap.name}
              cap={cap}
              sources={sources}
              sourceTitles={sourceTitles}
              onPromoted={load}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export default function Capabilities() {
  const [tab, setTab] = useState<"registry" | "backlog">("registry");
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
  const [sourceTitles, setSourceTitles] = useState<Record<string, string>>({});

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
        if (srcs.length > 0 && !selectedSource) setSelectedSource(srcs[0].source_id);
        const titles: Record<string, string> = {};
        await Promise.all(
          srcs.map(async (s) => {
            try {
              const full = await ckoGetSource(s.source_id);
              titles[s.source_id] = full.manifest?.title || s.source_id;
            } catch {
              titles[s.source_id] = s.source_id;
            }
          }),
        );
        if (!cancelled) setSourceTitles(titles);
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
        What this system can do. Source-scoped capabilities run from the note — open a note and use <span className="font-semibold">Do more with this note</span>.
      </p>

      <div className="mt-4 flex gap-1 border-b border-edge">
        <button
          onClick={() => setTab("registry")}
          className={`px-4 py-2 text-sm font-semibold transition-colors ${
            tab === "registry"
              ? "border-b-2 border-accent text-accent"
              : "text-ink-faint hover:text-ink-dim"
          }`}
        >
          Registry
        </button>
        <button
          onClick={() => setTab("backlog")}
          className={`px-4 py-2 text-sm font-semibold transition-colors ${
            tab === "backlog"
              ? "border-b-2 border-accent text-accent"
              : "text-ink-faint hover:text-ink-dim"
          }`}
        >
          Demand Backlog
        </button>
      </div>

      {tab === "backlog" ? (
        <>
          <DemandBacklog />
          <DraftedCapabilities sources={sources} sourceTitles={sourceTitles} />
        </>
      ) : (
      <>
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
          {/* Source-scoped capabilities — overview only, run from the note */}
          {capabilities.some((c) => c.input.scope === "source") && (
            <div className="mt-6">
              <h2 className="font-display text-base font-bold text-ink">Source-scoped</h2>
              <p className="mt-0.5 text-xs text-ink-faint">
                Run these from a note — open it and use &quot;Do more with this note.&quot;
              </p>
              <div className="mt-3 space-y-2">
                {capabilities.filter((c) => c.input.scope === "source").map((cap) => {
                  const label = capabilityLabel(cap.name);
                  return (
                    <div key={cap.name} className="rounded-card border border-edge bg-card p-4 shadow-soft">
                      <h3 className="font-display text-sm font-bold">{label.title}</h3>
                      {label.blurb && <p className="mt-0.5 text-xs text-ink-faint">{label.blurb}</p>}
                      <p className="mt-1 text-xs text-ink-faint">
                        output: {cap.output.type}
                      </p>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Passage-set / answer-scoped capabilities — keep the source picker */}
          {capabilities.some((c) => c.input.scope === "passage_set" || c.input.scope === "answer") && (
            <div className="mt-8">
              <h2 className="font-display text-base font-bold text-ink">Reasoning capabilities</h2>
              <p className="mt-0.5 text-xs text-ink-faint">
                These operate on passages or answers and need a source and question.
              </p>

              <div className="mt-3">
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
                        {sourceTitles[s.source_id] || s.source_id}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="mt-3">
                <label className="block text-sm font-semibold text-ink-dim">
                  Question
                  <input
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    placeholder="What do you want to ask about this source?"
                    className="mt-1 block w-full max-w-md rounded-xl border border-edge bg-card px-3 py-2 text-sm shadow-soft"
                  />
                </label>
              </div>

              <div className="mt-4 space-y-3">
                {capabilities.filter((c) => c.input.scope === "passage_set" || c.input.scope === "answer").map((cap) => {
                  const label = capabilityLabel(cap.name);
                  return (
                    <div key={cap.name} className="rounded-card border border-edge bg-card p-4 shadow-soft">
                      <div className="flex items-center gap-3">
                        <div className="min-w-0 flex-1">
                          <h3 className="font-display text-sm font-bold">{label.title}</h3>
                          {label.blurb && <p className="mt-0.5 text-xs text-ink-faint">{label.blurb}</p>}
                          <p className="mt-1 text-xs text-ink-faint">
                            scope: {cap.input.scope} &middot; output: {cap.output.type}
                          </p>
                        </div>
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
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}
      </>
      )}
    </div>
  );
}
