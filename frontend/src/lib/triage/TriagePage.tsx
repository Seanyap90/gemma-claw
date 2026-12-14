import { useEffect, useState } from "react";
import { useApp } from "../app";
import DrillTab from "./DrillTab";
import MapTab from "./MapTab";
import PackTab from "./PackTab";
import { triageFamilies, triagePacks, TriageUnavailable } from "./client";
import { loadTriagePrefs, saveTriagePrefs, type TriagePrefs } from "./prefs";
import type { TriageFamilies } from "./types";

const TABS: Array<{ id: TriagePrefs["tab"]; label: string }> = [
  { id: "map", label: "Map" },
  { id: "drill", label: "Drill" },
  { id: "pack", label: "Pack" },
];

export default function TriagePage() {
  const { repo } = useApp();
  const [prefs, setPrefs] = useState<TriagePrefs>(() => loadTriagePrefs());
  const [data, setData] = useState<TriageFamilies | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [noteBySource, setNoteBySource] = useState<Record<string, string>>({});

  useEffect(() => {
    let alive = true;
    setUnavailable(null);
    /* no pack chosen yet: use the first one the server lists */
    const load = prefs.pack
      ? triageFamilies(prefs.pack)
      : triagePacks().then((ps) => {
          if (ps.length === 0) throw new TriageUnavailable("The server has no triage packs yet.");
          return triageFamilies(ps[0].pack);
        });
    load
      .then((d) => alive && setData(d))
      .catch((e) => alive && setUnavailable(e instanceof TriageUnavailable ? e.message : "Triage is unavailable."));
    return () => {
      alive = false;
    };
  }, [prefs.pack, reloadKey]);

  useEffect(() => {
    let alive = true;
    if (!repo) return;
    repo
      .listNotes()
      .then((notes) => {
        if (!alive) return;
        const m: Record<string, string> = {};
        for (const n of notes) if (n.sourceId) m[n.sourceId] = n.id;
        setNoteBySource(m);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [repo]);

  const pick = (tab: TriagePrefs["tab"]) => {
    const next = { ...prefs, tab };
    setPrefs(next);
    saveTriagePrefs(next);
  };

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-4 p-4">
      <h1 className="text-xl font-semibold">Triage</h1>
      <div role="tablist" className="flex gap-2">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={prefs.tab === t.id}
            onClick={() => pick(t.id)}
            className={`rounded px-3 py-1 text-sm ${prefs.tab === t.id ? "bg-accent-soft font-semibold" : "text-ink-muted"}`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {unavailable ? (
        <p role="alert" className="rounded border border-line p-3">{unavailable}</p>
      ) : !data ? (
        <p className="text-ink-muted">Loading…</p>
      ) : prefs.tab === "map" ? (
        <MapTab data={data} noteBySource={noteBySource} />
      ) : prefs.tab === "drill" ? (
        <DrillTab pack={data.pack} data={data} />
      ) : (
        <PackTab pack={data.pack} onChanged={() => setReloadKey((k) => k + 1)} />
      )}
    </div>
  );
}
