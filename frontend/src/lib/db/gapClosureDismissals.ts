/* Ship 1 item 3: "seen" tracking for gap-closure notifications, same tier
   (localStorage, per-device, not synced) as staleDismissals.ts uses for the
   stale-notes queue. A gap closure is a one-time event -- once acknowledged,
   permanently dismissed by gap id, unlike staleness which reappears when the
   underlying etag changes again. */

const LS_KEY = "knowledgeos.dismissedGapClosures";

function load(): string[] {
  try {
    const raw = localStorage.getItem(LS_KEY);
    return raw ? (JSON.parse(raw) as string[]) : [];
  } catch {
    return [];
  }
}

function save(ids: string[]): void {
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(ids));
  } catch {
    /* storage unavailable or full -- dismissal just won't persist, non-fatal */
  }
}

export function isDismissed(gapId: string): boolean {
  return load().includes(gapId);
}

export function dismiss(gapId: string): void {
  const ids = load();
  if (!ids.includes(gapId)) {
    ids.push(gapId);
    save(ids);
  }
}
