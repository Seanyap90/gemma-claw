import { useState } from "react";
import { Quote } from "lucide-react";
import type { CiteStyle } from "../lib/citations/format";
import { loadCitePrefs, saveCitePrefs } from "../lib/citations/prefs";

const STYLES: Array<[CiteStyle, string, string]> = [
  ["name", "Name · where", "🎬 Day 39/40 - Troubleshooting Worker N… · 09:33"],
  ["full", "Full name · where", "🎬 Day 39/40 - Troubleshooting Worker Nodes Failures in Kubernetes · 09:33"],
  ["code", "Short code", "Video 2 · 09:33 (the Sources list under the answer names each one)"],
];

export default function CitationSettings() {
  const [p, setP] = useState(loadCitePrefs);
  const update = (next: typeof p) => { setP(next); saveCitePrefs(next); };
  return (
    <div className="rounded-card border border-edge bg-card p-4 shadow-soft sm:p-6">
      <h2 className="flex items-center gap-2 font-display text-xl font-bold">
        <Quote className="size-5 shrink-0 text-accent" />
        Citations in answers
      </h2>
      <p className="mt-1 text-sm text-ink-faint">
        Show where an answer comes from as a name and a place (a time in a video, a page in a PDF) instead of the raw id.
        Your own note title is used when a note exists. This only changes how it is shown; the saved answer is untouched.
      </p>
      <label className="mt-3 flex items-center gap-2 text-sm font-semibold">
        <input type="checkbox" checked={p.enabled} onChange={(e) => update({ ...p, enabled: e.target.checked })} />
        Readable citations
      </label>
      <fieldset className="mt-2 space-y-1.5" disabled={!p.enabled}>
        {STYLES.map(([k, label, example]) => (
          <label key={k} className="flex items-start gap-2 text-sm">
            <input type="radio" name="cite-style" className="mt-1" checked={p.style === k} onChange={() => update({ ...p, style: k })} />
            <span><b>{label}</b><br /><span className="text-xs text-ink-faint">{example}</span></span>
          </label>
        ))}
      </fieldset>
    </div>
  );
}
