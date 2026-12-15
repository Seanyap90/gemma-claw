/* An assistant answer with its source references rewritten into readable chips (lib/citations) and a short
   "Sources" list under it. The stored text is never changed: this only changes what is shown. Until a source's
   details have loaded, its reference stays as the model wrote it. */
import { useEffect, useMemo, useState, type MouseEvent } from "react";
import { useInRouterContext, useNavigate } from "react-router-dom";
import { useApp } from "../../lib/app";
import { applyCitations, findCitations, typeWord, type SourceInfo } from "../../lib/citations/format";
import { loadCitePrefs, type CitePrefs } from "../../lib/citations/prefs";
import { loadFacts, loadPlaces, type CkoFacts } from "../../lib/citations/resolver";
import { renderMarkdown } from "../../lib/markdown";

function useCitePrefs(): CitePrefs {
  const [p, setP] = useState(loadCitePrefs);
  useEffect(() => {
    const on = () => setP(loadCitePrefs());
    window.addEventListener("knowledgeos-citations", on);
    return () => window.removeEventListener("knowledgeos-citations", on);
  }, []);
  return p;
}

function useRepoOrNull() {
  try {
    return useApp().repo;
  } catch {
    return null; // rendered outside the app shell (tests, previews)
  }
}

export default function CitedMarkdown({ md, className }: { md: string; className?: string }) {
  const prefs = useCitePrefs();
  const repo = useRepoOrNull();
  const inRouter = useInRouterContext();
  const navigate = inRouter ? useNavigate() : null; // eslint-disable-line react-hooks/rules-of-hooks
  const refs = useMemo(() => (prefs.enabled ? findCitations(md) : []), [md, prefs.enabled]);
  const idsKey = useMemo(() => [...new Set(refs.map((r) => r.sourceId))].sort().join(","), [refs]);
  const needPlaces = useMemo(() => new Set(refs.filter((r) => r.chunks.length).map((r) => r.sourceId)), [refs]);
  const [facts, setFacts] = useState<Record<string, CkoFacts>>({});
  const [notes, setNotes] = useState<Record<string, { id: string; title: string }>>({});

  useEffect(() => {
    if (!idsKey) return;
    let alive = true;
    for (const id of idsKey.split(",")) {
      loadFacts(id)
        .then(async (f) => {
          const locators = !f.unknown && needPlaces.has(id) ? await loadPlaces(id) : undefined;
          if (alive) setFacts((prev) => ({ ...prev, [id]: { ...f, locators } }));
        })
        .catch(() => undefined); // leave the raw reference
    }
    return () => { alive = false; };
  }, [idsKey, needPlaces]);

  useEffect(() => {
    if (!idsKey || !repo) return;
    let alive = true;
    repo.listNotes().then((all) => {
      if (!alive) return;
      const m: Record<string, { id: string; title: string }> = {};
      for (const n of all) if (n.sourceId) m[n.sourceId] = { id: n.id, title: n.title };
      setNotes(m);
    }).catch(() => undefined);
    return () => { alive = false; };
  }, [idsKey, repo]);

  const cited = useMemo(() => {
    if (!refs.length) return null;
    const info = (id: string): SourceInfo | undefined => {
      const f = facts[id];
      if (!f) return undefined;
      const n = notes[id];
      return { ...f, noteId: n?.id, noteTitle: n?.title };
    };
    return applyCitations(md, info, prefs.style);
  }, [md, refs, facts, notes, prefs.style]);

  const onClick = (e: MouseEvent) => {
    const a = (e.target as HTMLElement).closest?.("a.cite-link") as HTMLAnchorElement | null;
    if (!a || !navigate || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    navigate(a.getAttribute("href") ?? "/");
  };

  return (
    <div>
      <div
        className={className}
        onClick={onClick}
        dangerouslySetInnerHTML={{ __html: renderMarkdown(cited ? cited.md : md) }}
      />
      {cited && cited.sources.length > 0 && (
        <div className="mt-2 border-t border-edge pt-2 text-xs text-ink-dim" aria-label="Sources">
          <p className="mb-1 font-semibold uppercase tracking-wide">Sources</p>
          <ul className="space-y-0.5">
            {cited.sources.map((s) => (
              <li key={s.sourceId}>
                <span className="mr-1">{s.icon}</span>
                {s.unknown ? (
                  <span className="text-danger-ink">unknown source (id {s.sourceId})</span>
                ) : s.noteId ? (
                  <a className="font-semibold text-accent hover:underline" href={`/notes/${s.noteId}/editor`}
                     onClick={(e) => { if (navigate && e.button === 0 && !e.metaKey && !e.ctrlKey) { e.preventDefault(); navigate(`/notes/${s.noteId}/editor`); } }}>
                    {s.fullName}
                  </a>
                ) : (
                  <span className="font-semibold text-ink">{s.fullName}</span>
                )}
                {!s.unknown && <span> · {typeWord(s.type)}{s.places.length ? ` · ${s.places.join(", ")}` : ""}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
