import CitationSettings from "../components/CitationSettings";
import { useEffect, useRef, useState } from "react";
import {
  Camera,
  CheckCircle2,
  Copy,
  Cpu,
  Database,
  Download,
  KeyRound,
  Pencil,
  Settings as SettingsIcon,
  ShieldCheck,
} from "lucide-react";
import { useApp } from "../lib/app";
import {
  clearApiKey,
  detectProvider,
  loadApiKey,
  providerLabel,
  saveApiKey,
} from "../lib/engine/keys";
import { createEngine } from "../lib/engine";
import { EngineError } from "../lib/engine/types";
import { ckoGetSources, CkoError } from "../lib/cko/client";
import { clearCkoConfig, loadCkoOverride, saveCkoConfig } from "../lib/cko/config";
import { backfillCkoNotes } from "../lib/cko/backfill";
import { enrichCkoNotesWithFrames, resetCkoFrameEnrichment } from "../lib/cko/enrichFrames";
import { exportMarkdown, downloadText } from "../lib/export";
import { loadSort, sortLabel, sortNotes } from "../lib/noteOrder";
import { importPlaylistBundle, isPlaylistBundle } from "../lib/import";
import { importCkoBundle, isCkoBundle } from "../lib/cko/importBundle";
import {
  buildSnapshot,
  countsOf,
  isArtifactsSnapshot,
  restoreSnapshot,
} from "../lib/artifacts/snapshot";
import { fetchStats, pullSnapshot, pushSnapshot } from "../lib/artifacts/client";
import type { EngineMode } from "../lib/types";

const DATA_FOLDER =
  typeof navigator !== "undefined" && navigator.platform.startsWith("Win")
    ? "%APPDATA%\\KnowledgeOS"
    : "~/Library/Application Support/KnowledgeOS";

export default function Settings() {
  const { prefs, savePrefs, repo, engine, bump } = useApp();
  const [key, setKey] = useState("");
  const [exportMsg, setExportMsg] = useState("");
  const [importMsg, setImportMsg] = useState("");
  const importInputRef = useRef<HTMLInputElement>(null);
  const [ckoImportMsg, setCkoImportMsg] = useState("");
  const ckoImportInputRef = useRef<HTMLInputElement>(null);
  /* P3-1 (ADR-4, SPEC §7.6): library migration + rollback. */
  const [migrateMsg, setMigrateMsg] = useState("");
  const [migrateBusy, setMigrateBusy] = useState(false);
  const snapshotInputRef = useRef<HTMLInputElement>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">(
    "idle",
  );
  const [msg, setMsg] = useState("");
  const provider = detectProvider(key.trim());

  const [ckoBaseUrl, setCkoBaseUrl] = useState("");
  const [ckoApiKey, setCkoApiKey] = useState("");
  const [ckoStatus, setCkoStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [ckoMsg, setCkoMsg] = useState("");
  const [backfillStatus, setBackfillStatus] = useState<"idle" | "running" | "done" | "error">("idle");
  const [backfillMsg, setBackfillMsg] = useState("");
  const [enrichStatus, setEnrichStatus] = useState<"idle" | "running" | "done" | "error">("idle");
  const [enrichMsg, setEnrichMsg] = useState("");
  const [resetStatus, setResetStatus] = useState<"idle" | "running" | "done" | "error">("idle");
  const [resetMsg, setResetMsg] = useState("");

  const [localBaseUrl, setLocalBaseUrl] = useState(prefs.localBaseUrl ?? "");
  const [localStatus, setLocalStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [localMsg, setLocalMsg] = useState("");

  useEffect(() => {
    loadApiKey().then(setKey);
    const cko = loadCkoOverride();
    setCkoBaseUrl(cko.baseUrl);
    setCkoApiKey(cko.apiKey);
  }, []);

  async function saveLocal() {
    setLocalStatus("saving");
    setLocalMsg("");
    const trimmed = localBaseUrl.trim().replace(/\/$/, "");
    try {
      await createEngine({ mode: "local", localBaseUrl: trimmed || undefined }).validate();
      savePrefs({ ...prefs, mode: "local", localBaseUrl: trimmed });
      setLocalStatus("saved");
      setLocalMsg("Connected to the local model server.");
      setTimeout(() => setLocalStatus("idle"), 2500);
    } catch (e) {
      setLocalStatus("error");
      setLocalMsg(e instanceof EngineError ? e.message : "Could not reach the local model server.");
    }
  }

  async function saveCko() {
    setCkoStatus("saving");
    setCkoMsg("");
    saveCkoConfig({ baseUrl: ckoBaseUrl, apiKey: ckoApiKey });
    try {
      const sources = await ckoGetSources();
      setCkoStatus("saved");
      setCkoMsg(`Connected — ${sources.length} source${sources.length === 1 ? "" : "s"} in the knowledge base.`);
      setTimeout(() => setCkoStatus("idle"), 4000);
    } catch (e) {
      setCkoStatus("error");
      setCkoMsg(e instanceof CkoError ? e.message : "Could not validate the connection.");
    }
  }

  async function runBackfill() {
    if (!repo) return;
    setBackfillStatus("running");
    setBackfillMsg("Checking the knowledge base…");
    try {
      const result = await backfillCkoNotes(
        repo,
        (done, total) =>
          setBackfillMsg(total ? `Importing ${done}/${total}…` : "Checking the knowledge base…"),
        engine ?? undefined,
      );
      bump();
      setBackfillStatus("done");
      const parts = [
        result.created ? `${result.created} imported` : "",
        result.skipped ? `${result.skipped} already had notes` : "",
        result.failed.length ? `${result.failed.length} failed` : "",
      ].filter(Boolean);
      setBackfillMsg(`${result.total} source${result.total === 1 ? "" : "s"} in the knowledge base (${parts.join(", ")}).`);
    } catch (e) {
      setBackfillStatus("error");
      setBackfillMsg(e instanceof CkoError ? e.message : "Could not import from the knowledge base.");
    }
  }

  async function runEnrichFrames() {
    if (!repo) return;
    setEnrichStatus("running");
    setEnrichMsg("Checking your notes…");
    try {
      const result = await enrichCkoNotesWithFrames(repo, (done, total) =>
        setEnrichMsg(total ? `Checking ${done}/${total}…` : "Checking your notes…"),
      );
      bump();
      setEnrichStatus("done");
      const parts = [
        result.enriched ? `${result.enriched} updated` : "",
        result.skipped ? `${result.skipped} already had them` : "",
        result.failed.length ? `${result.failed.length} failed` : "",
      ].filter(Boolean);
      if (result.failed.length) {
        // eslint-disable-next-line no-console -- deliberate diagnostic surface
        console.error("enrichCkoNotesWithFrames failures:", result.failed);
      }
      setEnrichMsg(
        result.total === 0
          ? "No CKO-backed notes with a body found."
          : `${result.total} note${result.total === 1 ? "" : "s"} checked (${parts.join(", ")})` +
              (result.failed.length ? ` — first error: ${result.failed[0].error}` : "."),
      );
    } catch (e) {
      setEnrichStatus("error");
      setEnrichMsg(e instanceof Error ? e.message : "Could not check your notes.");
    }
  }

  async function runResetFrames() {
    if (!repo) return;
    if (!window.confirm("Remove frames and provenance from all notes, so the next check re-evaluates every one? This doesn't touch note text.")) {
      return;
    }
    setResetStatus("running");
    setResetMsg("Resetting…");
    try {
      const result = await resetCkoFrameEnrichment(repo);
      bump();
      setResetStatus("done");
      setResetMsg(
        result.total === 0
          ? "No CKO-backed notes with a body found."
          : `${result.reset} note${result.reset === 1 ? "" : "s"} reset (${result.unchanged} had nothing to reset). Run the check above again.`,
      );
    } catch (e) {
      setResetStatus("error");
      setResetMsg(e instanceof Error ? e.message : "Could not reset your notes.");
    }
  }

  function setMode(mode: EngineMode) {
    // Local mode expects an already-running local engine (ADR-13: NitroAI's
    // auto-provisioning flow is out of scope).
    savePrefs({ ...prefs, mode });
  }

  async function saveKey() {
    setStatus("saving");
    setMsg("");
    try {
      const p = detectProvider(key.trim());
      if (!p) throw new Error("Key must start with sk- (OpenAI), sk-ant- (Anthropic), or sk-or- (OpenRouter).");
      await createEngine({ mode: "cloud", provider: p, apiKey: key.trim() }).validate();
      await saveApiKey(key.trim());
      savePrefs({ ...prefs, mode: "cloud" });
      setStatus("saved");
      setTimeout(() => setStatus("idle"), 2500);
    } catch (e) {
      setStatus("error");
      setMsg(e instanceof Error ? e.message : "Could not validate the key.");
    }
  }

  async function handleImportFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // allow re-selecting the same file
    if (!file || !repo) return;
    setImportMsg("Importing…");
    try {
      const bundle = JSON.parse(await file.text());
      if (!isPlaylistBundle(bundle)) {
        throw new Error("That file isn't a valid playlist-notes bundle.");
      }
      const r = await importPlaylistBundle(repo, bundle);
      bump(); // refresh note lists elsewhere in the app
      const parts = [
        r.imported ? `${r.imported} new` : "",
        r.replaced ? `${r.replaced} replaced` : "",
        r.skipped ? `${r.skipped} skipped` : "",
      ].filter(Boolean);
      setImportMsg(`Imported ${r.noteIds.length} note${r.noteIds.length === 1 ? "" : "s"} (${parts.join(", ")}).`);
    } catch (err) {
      setImportMsg(err instanceof Error ? err.message : "Import failed.");
    }
  }

  /* P2-3 backfill: import a bundle of CKO note bodies produced by a one-off
     backend script (generation happens in Node against media-worker + the
     local model directly; this just applies the resulting Markdown, same
     browser-owns-storage split as handleImportFile above). */
  async function handleCkoImportFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !repo) return;
    setCkoImportMsg("Importing…");
    try {
      const bundle = JSON.parse(await file.text());
      if (!isCkoBundle(bundle)) {
        throw new Error("That file isn't a valid CKO notes bundle.");
      }
      const r = await importCkoBundle(repo, bundle);
      bump();
      const parts = [
        r.imported ? `${r.imported} new` : "",
        r.replaced ? `${r.replaced} replaced` : "",
        r.skipped ? `${r.skipped} skipped` : "",
      ].filter(Boolean);
      setCkoImportMsg(`Imported ${r.noteIds.length} note${r.noteIds.length === 1 ? "" : "s"} (${parts.join(", ")}).`);
    } catch (err) {
      setCkoImportMsg(err instanceof Error ? err.message : "Import failed.");
    }
  }

  /* ---- P3-1: library migration and rollback (ADR-4, SPEC §7.6) ---------- */

  /* "Up": copy this browser's library into artifacts.db. Non-destructive
     locally -- the dual-read window keeps IndexedDB intact and authoritative
     until P3-3 cuts over, so this is a copy, never a move. */
  async function handleMigrateUp() {
    if (!repo) return;
    setMigrateBusy(true);
    setMigrateMsg("Copying your library to the server…");
    try {
      const snapshot = await buildSnapshot(repo);
      const pushed = await pushSnapshot(snapshot);
      // Read the counts back OUT of the store rather than trusting the
      // response we just sent -- the point of this step is to prove the data
      // landed, and an echo of the request proves nothing.
      const stats = await fetchStats();
      setMigrateMsg(
        `Copied ${pushed.notes} notes, ${pushed.blocks} blocks, ${pushed.cards} cards, ` +
          `${pushed.chat} chat turns, ${pushed.folders} folders. ` +
          `Server now holds ${stats.notes}/${stats.blocks}/${stats.cards}/${stats.chat_turns}/${stats.folders}. ` +
          `Nothing was removed from this browser.`,
      );
    } catch (err) {
      setMigrateMsg(err instanceof Error ? err.message : "Migration failed.");
    } finally {
      setMigrateBusy(false);
    }
  }

  /* "Down": the rollback. Pulls artifacts.db back and REPLACES this browser's
     library with it. Confirmed explicitly because it is destructive locally
     and is the step ADR-4 exists to make possible. */
  async function handleRollbackDown() {
    if (!repo) return;
    if (
      !window.confirm(
        "Replace this browser's library with the server's copy?\n\n" +
          "Every note, card, review history and chat turn stored here will be " +
          "overwritten by whatever artifacts.db currently holds. This is the " +
          "rollback path — use it to come back off the server, not to sync.",
      )
    ) {
      return;
    }
    setMigrateBusy(true);
    setMigrateMsg("Restoring your library from the server…");
    try {
      const snapshot = await pullSnapshot();
      const counts = await restoreSnapshot(repo, snapshot);
      bump();
      setMigrateMsg(
        `Restored ${counts.notes} notes, ${counts.blocks} blocks, ${counts.cards} cards, ` +
          `${counts.chat} chat turns, ${counts.folders} folders into this browser.`,
      );
    } catch (err) {
      setMigrateMsg(err instanceof Error ? err.message : "Rollback failed.");
    } finally {
      setMigrateBusy(false);
    }
  }

  /* The offline copy: same snapshot, saved to disk instead of sent anywhere.
     SPEC §7.6 requires "an export path back out" — one that doesn't depend on
     media-worker being reachable is strictly stronger than one that does. */
  async function handleDownloadSnapshot() {
    if (!repo) return;
    const snapshot = await buildSnapshot(repo);
    const c = countsOf(snapshot);
    downloadText(
      `knowledgeos-library-${new Date().toISOString().slice(0, 10)}.json`,
      JSON.stringify(snapshot, null, 2),
      "application/json",
    );
    setMigrateMsg(
      `Saved a full snapshot: ${c.notes} notes, ${c.blocks} blocks, ${c.cards} cards, ` +
        `${c.chat} chat turns, ${c.folders} folders.`,
    );
  }

  /* Restore that offline copy. The rollback path of last resort: works with
     media-worker down entirely. */
  async function handleSnapshotFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !repo) return;
    if (
      !window.confirm(
        "Replace this browser's library with the contents of this snapshot file?\n\n" +
          "Everything currently stored here will be overwritten.",
      )
    ) {
      return;
    }
    setMigrateBusy(true);
    setMigrateMsg("Restoring from file…");
    try {
      const parsed = JSON.parse(await file.text());
      if (!isArtifactsSnapshot(parsed)) {
        throw new Error("That file isn't a valid KnowledgeOS library snapshot.");
      }
      const counts = await restoreSnapshot(repo, parsed);
      bump();
      setMigrateMsg(
        `Restored ${counts.notes} notes, ${counts.blocks} blocks, ${counts.cards} cards, ` +
          `${counts.chat} chat turns, ${counts.folders} folders from file.`,
      );
    } catch (err) {
      setMigrateMsg(err instanceof Error ? err.message : "Restore failed.");
    } finally {
      setMigrateBusy(false);
    }
  }

  return (
    <div className="px-4 py-6 sm:px-6 lg:px-10 lg:py-8">
      <div className="flex items-center gap-3">
        <SettingsIcon className="size-6 shrink-0 text-accent" />
        <h1 className="text-2xl font-bold tracking-tight sm:text-3xl lg:text-4xl">Settings</h1>
      </div>
      <p className="mt-1 text-base text-ink-faint lg:text-lg">
        Manage your profile, engine, and preferences
      </p>

      <div className="mt-8 grid gap-6 lg:grid-cols-[380px_1fr]">
        <div className="overflow-hidden rounded-card border border-edge bg-card shadow-soft">
          <div className="h-24 bg-accent-soft" />
          <div className="-mt-10 flex flex-col items-center px-6 pb-6">
            <div className="relative">
              <div className="flex size-20 items-center justify-center rounded-full border-4 border-card bg-accent-softer font-display text-2xl font-bold text-accent">
                N
              </div>
              <button
                className="absolute -bottom-1 -left-1 rounded-full border border-edge bg-card p-1.5 text-ink-dim shadow-soft hover:text-ink"
                aria-label="Change avatar"
              >
                <Camera className="size-3.5" />
              </button>
            </div>
            <div className="mt-3 flex items-center gap-2">
              <span className="font-display text-xl font-bold">You</span>
              <Pencil className="size-3.5 text-ink-faint" />
            </div>
            <span className="text-sm text-ink-faint">
              Local account — nothing leaves this device
            </span>

            <div className="mt-5 w-full space-y-3">
              <Field label="Language" value={prefs.language} editable />
              <Field label="Data folder" value={DATA_FOLDER} copyable />
            </div>
          </div>
        </div>

        <div className="space-y-6">
          <CitationSettings />
          <div className="rounded-card border border-edge bg-card p-4 shadow-soft sm:p-6">
            <div className="flex flex-col items-start justify-between gap-4 sm:flex-row">
              <div>
                <h2 className="flex items-center gap-2 font-display text-xl font-bold">
                  <Cpu className="size-5 shrink-0 text-accent" />
                  AI Engine
                </h2>
                <p className="mt-1 text-sm text-ink-faint">
                  Run everything locally for free, or bring your own API key (OpenAI, Anthropic, or OpenRouter) for
                  cloud-quality output. OpenRouter covers chat and notes; embeddings (search) need an OpenAI key or local mode, same as Anthropic.
                </p>
              </div>
              <div className="flex shrink-0 rounded-full border border-edge bg-panel p-1">
                {(
                  [
                    ["local", "Local"],
                    ["cloud", "Cloud"],
                  ] as const
                ).map(([k, label]) => (
                  <button
                    key={k}
                    onClick={() => setMode(k as EngineMode)}
                    className={`rounded-full px-4 py-1.5 text-sm font-semibold ${
                      prefs.mode === k ? "bg-accent text-white" : "text-ink-faint hover:text-ink"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {prefs.mode === "cloud" ? (
              <div className="mt-5">
                <label className="text-sm font-semibold text-ink-dim">API key</label>
                <div className="mt-1.5 flex items-center gap-2 rounded-xl border border-edge bg-panel px-3 py-2.5">
                  <KeyRound className="size-4 text-ink-faint" />
                  <input
                    type="password"
                    value={key}
                    onChange={(e) => setKey(e.target.value)}
                    placeholder="sk-... (OpenAI), sk-ant-... (Anthropic), or sk-or-... (OpenRouter) — auto-detected"
                    className="w-full bg-transparent text-sm outline-none placeholder:text-ink-faint"
                  />
                  {provider && (
                    <span className="shrink-0 rounded-full bg-accent-softer px-2.5 py-1 text-xs font-bold text-accent">
                      {providerLabel(provider)}
                    </span>
                  )}
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-3">
                  <button
                    onClick={saveKey}
                    disabled={status === "saving"}
                    className="rounded-xl bg-accent px-4 py-2 text-sm font-bold text-white hover:bg-accent-hover disabled:opacity-60"
                  >
                    {status === "saving" ? "Validating…" : "Save & validate"}
                  </button>
                  {status === "saved" && (
                    <span className="flex items-center gap-1 text-sm font-semibold text-green-600">
                      <CheckCircle2 className="size-4" /> Saved
                    </span>
                  )}
                  {key && (
                    <button
                      onClick={async () => {
                        await clearApiKey();
                        setKey("");
                      }}
                      className="text-sm font-semibold text-ink-faint hover:text-danger-ink"
                    >
                      Remove key
                    </button>
                  )}
                </div>
                {status === "error" && (
                  <p className="mt-2 text-xs font-semibold text-danger-ink">{msg}</p>
                )}
                <p className="mt-2 text-xs text-ink-faint">
                  Stored locally in your browser, never sent anywhere but your
                  provider. One key powers every feature.
                </p>
              </div>
            ) : (
              <div className="mt-5 rounded-xl border border-edge bg-panel p-4">
                <p className="text-sm font-semibold">Local model server</p>
                <p className="mt-1 text-sm text-ink-faint">
                  Notes and chat run on this stack's resident model (llama-server) — no key
                  or setup needed, even from another device. Only fill this in if
                  llama-server runs on a different machine than the one serving this app.
                </p>
                <div className="mt-3 flex items-center gap-2">
                  <input
                    value={localBaseUrl}
                    onChange={(e) => setLocalBaseUrl(e.target.value)}
                    placeholder="http://<other-host>:8080"
                    className="w-full rounded-xl border border-edge bg-card px-3 py-2 text-sm outline-none placeholder:text-ink-faint focus:border-accent"
                  />
                  <button
                    onClick={saveLocal}
                    disabled={localStatus === "saving"}
                    className="shrink-0 rounded-xl bg-accent px-4 py-2 text-sm font-bold text-white hover:bg-accent-hover disabled:opacity-60"
                  >
                    {localStatus === "saving" ? "Checking…" : "Save & connect"}
                  </button>
                </div>
                {localStatus === "saved" && (
                  <p className="mt-2 flex items-center gap-1 text-sm font-semibold text-green-600">
                    <CheckCircle2 className="size-4" /> {localMsg}
                  </p>
                )}
                {localStatus === "error" && (
                  <p className="mt-2 text-xs font-semibold text-danger-ink">{localMsg}</p>
                )}
              </div>
            )}
          </div>

          <div className="rounded-card border border-edge bg-card p-4 shadow-soft sm:p-6">
            <div className="flex flex-col items-start justify-between gap-4 sm:flex-row">
              <div>
                <h2 className="flex items-center gap-2 font-display text-xl font-bold">
                  <ShieldCheck className="size-5 shrink-0 text-accent" />
                  Verify claims in answers
                </h2>
                <p className="mt-1 text-sm text-ink-faint">
                  After every source-grounded answer, checks each claim against the retrieved
                  passages and flags anything unsupported. Adds a short delay per answer; turn
                  off if you'd rather not wait for it.
                </p>
              </div>
              <button
                role="switch"
                aria-checked={prefs.claimVerifyEnabled}
                onClick={() => savePrefs({ ...prefs, claimVerifyEnabled: !prefs.claimVerifyEnabled })}
                className={`relative h-6 w-11 shrink-0 rounded-full transition ${
                  prefs.claimVerifyEnabled ? "bg-accent" : "bg-edge"
                }`}
              >
                <span
                  className={`absolute top-0.5 size-5 rounded-full bg-white shadow-soft transition ${
                    prefs.claimVerifyEnabled ? "left-5" : "left-0.5"
                  }`}
                />
              </button>
            </div>
          </div>

          <div className="rounded-card border border-edge bg-card p-4 shadow-soft sm:p-6">
            <h2 className="flex items-center gap-2 font-display text-xl font-bold">
              <Database className="size-5 text-accent" />
              Knowledge source
            </h2>
            <p className="mt-1 text-sm text-ink-faint">
              Connects video ingestion and notes to your media-worker instance. Leave both
              fields blank unless you're pointing at another machine: by default the app
              reaches media-worker through this server, which adds the API key for you, so
              it works from a phone or any other device with no setup. Anything you do enter
              is stored only in this browser and never bundled into the app.
            </p>
            <div className="mt-4 space-y-3">
              <div>
                <label className="text-sm font-semibold text-ink-dim">Server URL</label>
                <input
                  value={ckoBaseUrl}
                  onChange={(e) => setCkoBaseUrl(e.target.value)}
                  placeholder="Default: this app's built-in connection"
                  className="mt-1.5 w-full rounded-xl border border-edge bg-panel px-3 py-2.5 text-sm outline-none placeholder:text-ink-faint focus:border-accent"
                />
              </div>
              <div className="flex items-center gap-2 rounded-xl border border-edge bg-panel px-3 py-2.5">
                <KeyRound className="size-4 text-ink-faint shrink-0" />
                <input
                  type="password"
                  value={ckoApiKey}
                  onChange={(e) => setCkoApiKey(e.target.value)}
                  placeholder="Media-worker API key"
                  className="w-full bg-transparent text-sm outline-none placeholder:text-ink-faint"
                />
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <button
                onClick={saveCko}
                disabled={ckoStatus === "saving"}
                className="rounded-xl bg-accent px-4 py-2 text-sm font-bold text-white hover:bg-accent-hover disabled:opacity-60"
              >
                {ckoStatus === "saving" ? "Connecting…" : "Save & connect"}
              </button>
              {ckoStatus === "saved" && (
                <span className="flex items-center gap-1 text-sm font-semibold text-green-600">
                  <CheckCircle2 className="size-4" /> {ckoMsg}
                </span>
              )}
              {ckoApiKey && ckoStatus !== "saved" && (
                <button
                  onClick={() => {
                    clearCkoConfig();
                    setCkoBaseUrl("");
                    setCkoApiKey("");
                    setCkoStatus("idle");
                    setCkoMsg("");
                  }}
                  className="text-sm font-semibold text-ink-faint hover:text-danger-ink"
                >
                  Remove
                </button>
              )}
            </div>
            {ckoStatus === "error" && (
              <p className="mt-2 text-xs font-semibold text-danger-ink">{ckoMsg}</p>
            )}

            <div className="mt-4 border-t border-edge pt-4">
              <p className="text-sm font-semibold">Sources ingested before this connection existed</p>
              <p className="mt-1 text-xs text-ink-faint">
                Notes are only created going forward, at the moment you ingest something from
                the Dashboard — anything already in the knowledge base (e.g. from goclaw's own
                pipeline) has no note yet. This creates one, once, for each source that's missing
                one; safe to run again later.
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <button
                  onClick={runBackfill}
                  disabled={backfillStatus === "running"}
                  className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover disabled:opacity-60"
                >
                  {backfillStatus === "running" ? "Importing…" : "Import existing sources into My Notes"}
                </button>
                {(backfillStatus === "done" || backfillStatus === "running") && (
                  <span className="text-sm text-ink-faint">{backfillMsg}</span>
                )}
              </div>
              {backfillStatus === "error" && (
                <p className="mt-2 text-xs font-semibold text-danger-ink">{backfillMsg}</p>
              )}
            </div>

            <div className="mt-4 border-t border-edge pt-4">
              <p className="text-sm font-semibold">Frames &amp; locators (P2-5)</p>
              <p className="mt-1 text-xs text-ink-faint">
                Notes imported before frame embedding existed have plain text only. This
                re-checks each existing note's body against its source's frames — no
                regeneration, just matching — and adds any it finds. Safe to run again;
                already-enriched notes are skipped.
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <button
                  onClick={runEnrichFrames}
                  disabled={enrichStatus === "running"}
                  className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover disabled:opacity-60"
                >
                  {enrichStatus === "running" ? "Checking…" : "Add frames & locators to existing notes"}
                </button>
                {(enrichStatus === "done" || enrichStatus === "running") && (
                  <span className="text-sm text-ink-faint">{enrichMsg}</span>
                )}
              </div>
              {enrichStatus === "error" && (
                <p className="mt-2 text-xs font-semibold text-danger-ink">{enrichMsg}</p>
              )}
              <div className="mt-3 flex flex-wrap items-center gap-3">
                <button
                  onClick={runResetFrames}
                  disabled={resetStatus === "running"}
                  className="text-xs font-semibold text-ink-faint hover:text-danger-ink disabled:opacity-60"
                >
                  {resetStatus === "running" ? "Resetting…" : "Reset frames & provenance (re-check everything)"}
                </button>
                {(resetStatus === "done" || resetStatus === "running") && (
                  <span className="text-xs text-ink-faint">{resetMsg}</span>
                )}
              </div>
              {resetStatus === "error" && (
                <p className="mt-2 text-xs font-semibold text-danger-ink">{resetMsg}</p>
              )}
            </div>
          </div>

          <div className="rounded-card border border-edge bg-card p-4 shadow-soft sm:p-6">
            <h2 className="flex items-center gap-2 font-display text-xl font-bold">
              <Download className="size-5 text-accent" />
              Your data
            </h2>
            <p className="mt-1 text-sm text-ink-faint">
              KnowledgeOS is free and open source (AGPL-3.0). Your notes are yours —
              export any single note as Markdown, PDF, or Word from its menu, or
              export everything at once here — in whatever order the Dashboard is
              sorted by. Nothing is ever locked behind a paywall.
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <button
                onClick={async () => {
                  const stored = (await repo?.listNotes()) ?? [];
                  if (stored.length === 0) {
                    setExportMsg("You don't have any notes yet.");
                    return;
                  }
                  /* listNotes() always comes back last-viewed-first; re-sort by
                     the Dashboard's active order so the file reads in the same
                     order the list did. */
                  const sort = loadSort();
                  const notes = sortNotes(stored, sort);
                  const all = notes.map((n) => exportMarkdown(n)).join("\n\n---\n\n");
                  downloadText("knowledgeos-notes.md", all, "text/markdown");
                  setExportMsg(
                    `Exported ${notes.length} note${notes.length > 1 ? "s" : ""} in ${sortLabel(sort).toLowerCase()}.`,
                  );
                }}
                className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover"
              >
                Export all notes (Markdown)
              </button>
              {exportMsg && <span className="text-sm text-ink-faint">{exportMsg}</span>}
            </div>
            <p className="mt-5 text-sm text-ink-faint">
              Batch-ingested a playlist with the notes CLI? Import the generated
              bundle here — notes are matched to any existing ones by video, so
              re-imports replace rather than duplicate.
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <input
                ref={importInputRef}
                type="file"
                accept="application/json,.json"
                onChange={handleImportFile}
                className="hidden"
              />
              <button
                onClick={() => importInputRef.current?.click()}
                className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover"
              >
                Import playlist notes (JSON)
              </button>
              {importMsg && <span className="text-sm text-ink-faint">{importMsg}</span>}
            </div>
            <p className="mt-5 text-sm text-ink-faint">
              Generated note bodies for CKO sources with a backend script? Import the
              resulting bundle here — notes are matched to any existing ones by
              source, so re-imports replace rather than duplicate.
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <input
                ref={ckoImportInputRef}
                type="file"
                accept="application/json,.json"
                onChange={handleCkoImportFile}
                className="hidden"
              />
              <button
                onClick={() => ckoImportInputRef.current?.click()}
                className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover"
              >
                Import CKO note bodies (JSON)
              </button>
              {ckoImportMsg && <span className="text-sm text-ink-faint">{ckoImportMsg}</span>}
            </div>
          </div>

          {/* P3-1 (ADR-4, SPEC §7.6). Presented as four explicit operator
              actions rather than an automatic sync, because the whole point of
              this step is that the user can see — and reverse — where their
              library lives. Nothing here changes what the app reads from:
              IndexedDB stays authoritative until P3-3. */}
          <div className="rounded-card border border-edge bg-card p-4 shadow-soft sm:p-6">
            <h2 className="flex items-center gap-2 font-display text-xl font-bold">
              <Database className="size-5 text-accent" />
              Library storage
            </h2>
            <p className="mt-1 text-sm text-ink-faint">
              Your notes, cards, review history and chats currently live in{" "}
              <strong>this browser only</strong>, which means they're tied to this
              device and this browser profile. Copying them to the server makes them
              reachable from anywhere and lets notes regenerate when their source
              changes — but it's a real move of your data, so the way back is built
              first and shown here.
            </p>

            <div className="mt-4 flex flex-wrap items-center gap-3">
              <button
                onClick={handleMigrateUp}
                disabled={migrateBusy}
                className="rounded-xl bg-accent px-4 py-2 text-sm font-bold text-white shadow-soft hover:bg-accent-hover disabled:opacity-60"
              >
                Copy my library to the server
              </button>
              <button
                onClick={handleDownloadSnapshot}
                disabled={migrateBusy}
                className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover disabled:opacity-60"
              >
                Save a snapshot file
              </button>
            </div>

            <p className="mt-5 text-sm text-ink-faint">
              <strong>Coming back.</strong> Either of these replaces this browser's
              library with the copy you're restoring from — the server's, or a
              snapshot file you saved earlier. The file route works even with the
              server completely down.
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <button
                onClick={handleRollbackDown}
                disabled={migrateBusy}
                className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover disabled:opacity-60"
              >
                Restore from the server
              </button>
              <input
                ref={snapshotInputRef}
                type="file"
                accept="application/json,.json"
                onChange={handleSnapshotFile}
                className="hidden"
              />
              <button
                onClick={() => snapshotInputRef.current?.click()}
                disabled={migrateBusy}
                className="rounded-xl border border-edge bg-panel px-4 py-2 text-sm font-semibold shadow-soft hover:bg-card-hover disabled:opacity-60"
              >
                Restore from a snapshot file
              </button>
            </div>
            {migrateMsg && (
              <p className="mt-3 text-sm text-ink-faint">{migrateMsg}</p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function Field({
  label,
  value,
  editable,
  copyable,
}: {
  label: string;
  value: string;
  editable?: boolean;
  copyable?: boolean;
}) {
  return (
    <div className="flex items-center justify-between gap-2 rounded-xl border border-edge bg-panel px-4 py-3">
      <div className="min-w-0">
        <p className="text-xs font-semibold text-ink-faint">{label}</p>
        <p className="truncate text-sm font-semibold">{value}</p>
      </div>
      {editable && <Pencil className="size-3.5 shrink-0 text-ink-faint" />}
      {copyable && (
        <button
          onClick={() => navigator.clipboard.writeText(value)}
          className="rounded-lg border border-edge bg-card p-2 text-ink-dim shadow-soft hover:text-ink"
          aria-label={`Copy ${label}`}
        >
          <Copy className="size-3.5" />
        </button>
      )}
    </div>
  );
}
