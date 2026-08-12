/* P3-4: "dismiss" for the stale-notes queue. Staleness itself is derived,
   never stored (staleness.ts recomputes it live from sourceStamp vs. the
   source's current etag) -- so dismissing a note can't just stamp it as
   current without actually regenerating it, which would misrepresent
   I-NC20's "sourceStamp is the ETag captured at generation" as true when
   nothing was generated. Instead this records, per device (localStorage,
   same tier as sort order/theme -- not synced, not authoritative), which
   etag the user last acknowledged for a note. The moment the source changes
   again to a new etag, the dismissal no longer matches and the note
   reappears in the queue on its own. */

const LS_KEY = "knowledgeos.dismissedStaleness";

function load(): Record<string, string> {
  try {
    const raw = localStorage.getItem(LS_KEY);
    return raw ? (JSON.parse(raw) as Record<string, string>) : {};
  } catch {
    return {};
  }
}

function save(map: Record<string, string>): void {
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(map));
  } catch {
    /* storage unavailable or full -- dismissal just won't persist, non-fatal */
  }
}

export function isDismissed(noteId: string, currentEtag: string): boolean {
  return load()[noteId] === currentEtag;
}

export function dismiss(noteId: string, currentEtag: string): void {
  const map = load();
  map[noteId] = currentEtag;
  save(map);
}

export function dismissMany(entries: Array<{ noteId: string; currentEtag: string }>): void {
  const map = load();
  for (const e of entries) map[e.noteId] = e.currentEtag;
  save(map);
}
