/* P3-4: staleness review queue (NITRO-CKO-BACKLOG.md; AC-13, AC-19, AC-20).
   One reviewable list for every note whose CKO source has moved underneath
   it, not a modal per note (AC-13). Regeneration itself (P3-5's merge,
   called via lib/generation/regenerateNote.ts) runs client-side -- no new
   server route, see that module's own comment. */

import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, Loader2, RefreshCw, X } from "lucide-react";
import { useApp } from "../lib/app";
import { sweepStaleness, type StaleNote } from "../lib/cko/staleness";
import { dismissMany, isDismissed } from "../lib/db/staleDismissals";
import { regenerateNote } from "../lib/generation/regenerateNote";
import { regenerationNeedsConfirmation } from "../lib/generation/regenerate";
import { runPooled } from "../lib/pool";

const REGENERATE_CONCURRENCY = 3;

type RowState = "pending" | "running" | "done" | "error";

export default function StaleQueue() {
  const { repo, engine, bump } = useApp();
  const navigate = useNavigate();
  const [loading, setLoading] = useState(true);
  const [outage, setOutage] = useState<string | null>(null);
  const [items, setItems] = useState<StaleNote[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [rowStates, setRowStates] = useState<Record<string, RowState>>({});
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!repo) return;
    setLoading(true);
    setOutage(null);
    try {
      const stale = await sweepStaleness(repo);
      const undismissed = stale.filter((s) => !isDismissed(s.note.id, s.currentEtag));
      setItems(undismissed);
      setSelected(new Set(undismissed.map((s) => s.note.id)));
      setRowStates({});
    } catch (e) {
      setOutage(e instanceof Error ? e.message : "Can't reach the server.");
    } finally {
      setLoading(false);
    }
  }, [repo]);

  useEffect(() => {
    void load();
  }, [load]);

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll() {
    setSelected((prev) => (prev.size === items.length ? new Set() : new Set(items.map((i) => i.note.id))));
  }

  async function handleRegenerate() {
    if (!repo || !engine) return;
    const targets = items.filter((i) => selected.has(i.note.id));
    if (targets.length === 0) return;

    // AC-13: one combined check, not a modal per note. mergeBlocks protects
    // edited/user-authored content unconditionally either way (I-NC10/
    // I-NC18) -- this is informational, not a safety gate.
    const editedCount = targets.filter((t) => regenerationNeedsConfirmation(t.note.blocks)).length;
    if (editedCount > 0) {
      const proceed = window.confirm(
        `${editedCount} of these ${targets.length} note${targets.length === 1 ? "" : "s"} ` +
          `${editedCount === 1 ? "has" : "have"} content you've edited. Your edits are never ` +
          `overwritten by regeneration — only the untouched, generated parts update.\n\nContinue?`,
      );
      if (!proceed) return;
    }

    setBusy(true);
    setSummary(null);
    let ok = 0;
    let failed = 0;
    await runPooled(targets, REGENERATE_CONCURRENCY, async (t) => {
      setRowStates((prev) => ({ ...prev, [t.note.id]: "running" }));
      try {
        await regenerateNote(repo, engine, t.note, { confirmed: true });
        setRowStates((prev) => ({ ...prev, [t.note.id]: "done" }));
        ok++;
      } catch {
        setRowStates((prev) => ({ ...prev, [t.note.id]: "error" }));
        failed++;
      }
    });
    setBusy(false);
    bump();
    setSummary(
      failed === 0
        ? `Regenerated ${ok} note${ok === 1 ? "" : "s"}.`
        : `Regenerated ${ok}, ${failed} failed — those stay in the queue to retry.`,
    );
    // Re-sweep rather than optimistically filtering the list here: a note
    // that succeeded is genuinely fresh now (the sweep will agree and drop
    // it), and one that failed must still show up, which a naive "drop
    // everything I attempted" filter would get wrong.
    await load();
  }

  function handleDismiss() {
    const targets = items.filter((i) => selected.has(i.note.id));
    if (targets.length === 0) return;
    dismissMany(targets.map((t) => ({ noteId: t.note.id, currentEtag: t.currentEtag })));
    setItems((prev) => prev.filter((i) => !selected.has(i.note.id)));
    setSelected(new Set());
    setSummary(`Dismissed ${targets.length} note${targets.length === 1 ? "" : "s"}.`);
  }

  return (
    <div className="px-4 py-6 sm:px-6 lg:px-10 lg:py-8">
      <div className="flex items-center gap-3">
        <RefreshCw className="size-6 shrink-0 text-accent" />
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl lg:text-4xl">Stale Notes</h1>
      </div>
      <p className="mt-1 text-base text-ink-faint lg:text-lg">
        Notes whose source changed in the knowledge base since they were generated. Regenerating
        preserves your edits and review history — it merges, never replaces.
      </p>

      {!engine && (
        <div className="mt-4 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm font-semibold text-amber-700">
          Set up your engine in Settings first to regenerate notes.
        </div>
      )}

      {outage && (
        <div className="mt-4 rounded-xl border border-danger-ink/30 bg-danger-soft px-4 py-3 text-sm font-semibold text-danger-ink">
          Can't reach the server — the staleness check couldn't run. Try again once the connection
          is back.
        </div>
      )}

      {summary && (
        <div data-testid="stale-summary" className="mt-4 rounded-xl border border-edge bg-card px-4 py-3 text-sm font-semibold text-ink-dim shadow-soft">
          {summary}
        </div>
      )}

      {loading ? (
        <div className="mt-16 flex justify-center text-ink-faint">
          <Loader2 className="size-6 animate-spin" />
        </div>
      ) : items.length === 0 && !outage ? (
        <div className="mt-16 flex flex-col items-center gap-1 py-16 text-center">
          <p className="font-display text-lg font-semibold text-ink-dim">Everything's up to date</p>
          <p className="text-sm text-ink-faint">
            No note is stale against its knowledge-base source right now.
          </p>
        </div>
      ) : items.length > 0 ? (
        <>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-sm font-semibold text-ink-dim">
              <input
                data-testid="stale-select-all"
                type="checkbox"
                checked={selected.size === items.length && items.length > 0}
                onChange={toggleAll}
                className="size-4 rounded border-edge"
              />
              Select all ({items.length})
            </label>
            <button
              data-testid="stale-regenerate-selected"
              onClick={() => void handleRegenerate()}
              disabled={busy || !engine || selected.size === 0}
              className="ml-auto flex items-center gap-2 rounded-xl bg-accent px-4 py-2 font-display text-sm font-bold text-white transition hover:bg-accent-hover disabled:opacity-50"
            >
              {busy && <Loader2 className="size-4 animate-spin" />}
              Regenerate selected ({selected.size})
            </button>
            <button
              data-testid="stale-dismiss"
              onClick={handleDismiss}
              disabled={busy || selected.size === 0}
              className="flex items-center gap-2 rounded-xl border border-edge bg-card px-4 py-2 text-sm font-semibold text-ink-dim shadow-soft hover:bg-card-hover disabled:opacity-50"
            >
              <X className="size-4" />
              Dismiss
            </button>
          </div>

          <div className="mt-4 space-y-2">
            {items.map((item) => {
              const state = rowStates[item.note.id];
              return (
                <div
                  key={item.note.id}
                  className="flex items-center gap-3 rounded-card border border-edge bg-card p-3 shadow-soft sm:p-4"
                >
                  <input
                    data-testid={`stale-row-checkbox-${item.note.id}`}
                    type="checkbox"
                    checked={selected.has(item.note.id)}
                    onChange={() => toggle(item.note.id)}
                    disabled={busy}
                    className="size-4 shrink-0 rounded border-edge"
                  />
                  <button
                    data-testid={`stale-row-title-${item.note.id}`}
                    onClick={() => navigate(`/notes/${item.note.id}/editor`)}
                    className="min-w-0 flex-1 truncate text-left font-display text-sm font-bold hover:underline"
                  >
                    {item.note.title}
                  </button>
                  <span
                    className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${
                      item.kind === "stale"
                        ? "bg-danger-soft text-danger-ink"
                        : "bg-amber-500/10 text-amber-700"
                    }`}
                  >
                    {item.kind === "stale" ? "Stale" : "Frames may have moved"}
                  </span>
                  {regenerationNeedsConfirmation(item.note.blocks) && (
                    <span
                      data-testid={`stale-row-edited-${item.note.id}`}
                      title="Has content you've edited — preserved, never overwritten"
                      className="shrink-0"
                    >
                      <AlertCircle className="size-4 text-amber-600" />
                    </span>
                  )}
                  <span data-testid={`stale-row-state-${item.note.id}`} className="shrink-0">
                    {state === "running" && <Loader2 className="size-4 animate-spin text-accent" />}
                    {state === "done" && (
                      <span className="text-xs font-semibold text-emerald-600">Done</span>
                    )}
                    {state === "error" && (
                      <span className="text-xs font-semibold text-danger-ink">Failed</span>
                    )}
                  </span>
                </div>
              );
            })}
          </div>
        </>
      ) : null}
    </div>
  );
}
