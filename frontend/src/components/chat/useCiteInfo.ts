/* Loads what the citations in a piece of text refer to (titles, types, places) and the learner's own notes for
   those sources, and hands back a lookup that applyCitations can use. Until a source has loaded the lookup returns
   undefined and its reference stays as written. */
import { useEffect, useMemo, useState } from "react";
import { useApp } from "../../lib/app";
import type { SourceInfo } from "../../lib/citations/format";
import { loadFacts, loadPlaces, type CkoFacts } from "../../lib/citations/resolver";

function useRepoOrNull() {
  try {
    return useApp().repo;
  } catch {
    return null; // rendered outside the app shell (tests, previews)
  }
}

export function useCiteInfo(refs: Array<{ sourceId: string; chunks: number[] }>): (id: string) => SourceInfo | undefined {
  const repo = useRepoOrNull();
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
          const locators = !f.unknown && needPlaces.has(id) ? await loadPlaces(f.realId ?? id) : undefined;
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

  return useMemo(() => (id: string): SourceInfo | undefined => {
    const f = facts[id];
    if (!f) return undefined;
    const n = notes[f.realId ?? id];
    return { ...f, noteId: n?.id, noteTitle: n?.title };
  }, [facts, notes]);
}
