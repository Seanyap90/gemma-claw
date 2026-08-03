/* Note list ordering — shared by the Dashboard (what you see) and Settings
   (what a bulk export writes), so an export always comes out in the order the
   list was last shown in. The active sort is persisted to localStorage; pages
   other than the Dashboard read it back with `loadSort()`. */

import type { Note } from "./types";

/* Each key maps to a note field and a natural direction: recency keys are
   newest-first, "created" is oldest-first (the order you made them),
   "playlist" follows the YouTube playlist's own 1-based index, and "course"
   reads a sequence number out of the title ("Day 0", "Part 2", "Lecture 12")
   so a series reads top-to-bottom even when it wasn't imported from a
   playlist. */
export type SortKey = "viewed" | "modified" | "created" | "playlist" | "course";

export const SORT_OPTIONS: { key: SortKey; label: string }[] = [
  { key: "viewed", label: "Last viewed" },
  { key: "modified", label: "Last modified" },
  { key: "created", label: "First created" },
  { key: "playlist", label: "Playlist order" },
  { key: "course", label: "Course order" },
];

// Pinned storage identifier -- see frontend/STORAGE-IDENTIFIERS.md.
export const SORT_STORAGE_KEY = "nitroai.dashboardSort";

export function sortLabel(sort: SortKey): string {
  return SORT_OPTIONS.find((o) => o.key === sort)!.label;
}

export function loadSort(): SortKey {
  try {
    const v = localStorage.getItem(SORT_STORAGE_KEY);
    if (SORT_OPTIONS.some((o) => o.key === v)) return v as SortKey;
  } catch {
    /* localStorage unavailable — fall through to default */
  }
  return "viewed";
}

export function saveSort(sort: SortKey): void {
  try {
    localStorage.setItem(SORT_STORAGE_KEY, sort);
  } catch {
    /* localStorage unavailable — sort simply won't persist */
  }
}

/* Notes not from a playlist have no index; sort them after those that do. */
export function playlistPos(n: Note): number {
  const idx = n.sourceMeta?.playlistIndex;
  return typeof idx === "number" ? idx : Number.POSITIVE_INFINITY;
}

/* Numeric-aware collation so "Day 2" precedes "Day 10" rather than sorting
   lexicographically ("Day 10" first). Also language-robust: it orders by any
   embedded digits even when the label below isn't English. */
const naturalCollator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/* Pull a sequence number out of a title: a labelled marker ("Day 0", "Part 2.5",
   "Lecture 12") first, else a leading index ("01 - …", "3) …"). Labels must sit
   on a word boundary so "batch"/"step"/"apt" don't false-match; the leading form
   caps at 3 digits so a year like "2024 recap" isn't mistaken for #2024. */
const SEQ_LABEL =
  /(?:^|\b)(?:day|week|part|pt|episode|ep|lecture|lesson|chapter|ch|session|unit|module|class|vol(?:ume)?)\s*\.?\s*#?\s*(\d+(?:\.\d+)?)\b/i;
const SEQ_LEADING = /^\s*#?0*(\d{1,3})\s*[.)\-–:]\s/;

export function titleSeq(title: string): number | null {
  const labelled = SEQ_LABEL.exec(title);
  if (labelled) return parseFloat(labelled[1]);
  const leading = SEQ_LEADING.exec(title);
  return leading ? parseInt(leading[1], 10) : null;
}

/* Human-readable form of the detected marker, for the row subtitle. */
export function titleMarker(title: string): string | null {
  const labelled = SEQ_LABEL.exec(title);
  if (labelled) return labelled[0].trim().replace(/\s+/g, " ");
  const leading = SEQ_LEADING.exec(title);
  return leading ? `#${parseInt(leading[1], 10)}` : null;
}

/* "Course order" position: prefer a number parsed from the title, fall back to
   the playlist index, and push markerless notes (Infinity) to the tail. */
export function coursePos(n: Note): number {
  const seq = titleSeq(n.title);
  if (seq != null) return seq;
  return playlistPos(n);
}

export function sortNotes(notes: Note[], sort: SortKey): Note[] {
  const arr = [...notes];
  switch (sort) {
    case "modified":
      return arr.sort((a, b) => b.updatedAt - a.updatedAt);
    case "created":
      return arr.sort((a, b) => a.createdAt - b.createdAt);
    case "playlist":
      // Ties (and the non-playlist tail) fall back to creation order.
      return arr.sort((a, b) => playlistPos(a) - playlistPos(b) || a.createdAt - b.createdAt);
    case "course":
      // Sequence number first, then natural title order, then creation order.
      return arr.sort(
        (a, b) =>
          coursePos(a) - coursePos(b) ||
          naturalCollator.compare(a.title, b.title) ||
          a.createdAt - b.createdAt,
      );
    case "viewed":
    default:
      return arr.sort((a, b) => b.lastOpenedAt - a.lastOpenedAt);
  }
}
