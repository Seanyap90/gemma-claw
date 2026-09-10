/* Library snapshots: the unit of migration and of rollback (P3-1,
   NITRO-CKO-BACKLOG.md; ADR-4, SPEC §7.6).

   ADR-4 moves notes, blocks, cards, FSRS scheduling, chat turns and folders
   out of this browser's IndexedDB and into media-worker's artifacts.db, and
   calls that "the first step in the program that is not reversible by a flag"
   -- data has moved; a flag cannot un-move it. §7.6 therefore requires a
   documented export path back out BEFORE the move, and P3-1 requires it to be
   exercised, not just written down.

   A snapshot is that path, in both directions:

     buildSnapshot()   IndexedDB -> snapshot   (the migration, "up")
     restoreSnapshot() snapshot -> IndexedDB   (the rollback, "down")

   The wire format is the app's own domain types verbatim (Note, Folder,
   Flashcard, ChatTurn), not a reduced projection of them. That is the whole
   point: a rollback that silently drops a field it didn't know about is not a
   rollback. media-worker's artifacts.py keeps each object's exact JSON
   alongside its queryable columns for the same reason.

   `Job` is deliberately NOT in a snapshot. SPEC §2.4 assigns it to the
   media-worker job table as ephemeral pipeline state, not to artifacts.db, so
   it neither migrates nor rolls back -- and reconcileJobs() already handles a
   job left running across a restart. */

import type { Repo } from "../db";
import type { ChatTurn, Folder, Note } from "../types";

/* Mirrors the `kind` + `version` guard the two existing bundle formats use
   (lib/import.ts, lib/cko/importBundle.ts), and the constants artifacts.py
   checks server-side, so a mis-typed or unrelated JSON file is rejected whole
   rather than half-applied. */
export const ARTIFACTS_SNAPSHOT_KIND = "knowledgeos-artifacts-snapshot";
export const ARTIFACTS_SNAPSHOT_VERSION = 1;

/* On-disk snapshot shape. The three substrate fields (notes/folders/chat)
   are typed explicitly; anything else lives under its registered field
   name via `SnapshotContributor` — the learning vertical contributes
   `cards`, and any future vertical adds its own. That extension point is
   FLASHCARDS-BACKEND-SEPARATION.md Phase 2-3 (ADR-28). */
export interface ArtifactsSnapshot {
  kind: string;
  version: number;
  createdAt?: number;
  notes: Note[];
  folders: Folder[];
  chat: ChatTurn[];
  /* Additional contributor arrays land here, keyed by contributor `field`. */
  [k: string]: unknown;
}

/* A vertical-contributed snapshot section. `field` is the top-level snapshot
   key (e.g. "cards"); `order` decides restore ordering (lower first) so a
   contributor whose rows conceptually depend on notes can register after
   the notes contributor. `count` supplies the entry for `SnapshotCounts`. */
export interface SnapshotContributor<T = unknown> {
  field: string;
  order: number;
  read: (repo: Repo) => Promise<T[]>;
  write: (repo: Repo, items: T[]) => Promise<void>;
  count?: (items: T[]) => number;
}

const CONTRIBUTORS: SnapshotContributor[] = [];

export function registerSnapshotContributor<T>(c: SnapshotContributor<T>): void {
  if (CONTRIBUTORS.some((existing) => existing.field === c.field)) return;
  CONTRIBUTORS.push(c as SnapshotContributor);
}

/* Substrate contributors: notes, folders, chat. Ordering below is deliberate
   — folders first so notes' folderId references resolve, notes before any
   note-scoped rows, chat last (independent). Vertical contributors register
   after (higher `order`) so their rows land after notes. */
registerSnapshotContributor<Folder>({
  field: "folders",
  order: 10,
  read: (repo) => repo.listFolders(),
  write: async (repo, items) => {
    for (const f of items) await repo.putFolder(f);
  },
});
registerSnapshotContributor<Note>({
  field: "notes",
  order: 20,
  read: (repo) => repo.listNotes(),
  write: async (repo, items) => {
    for (const n of items) await repo.putNote(n);
  },
});
registerSnapshotContributor<ChatTurn>({
  field: "chat",
  order: 40,
  read: (repo) => repo.allChat(),
  write: async (repo, items) => {
    for (const t of items) await repo.putChat(t);
  },
});

export interface SnapshotCounts {
  notes: number;
  blocks: number;
  chat: number;
  folders: number;
  /* Vertical-contributed counts (e.g. cards) land here under the
     contributor's `field` name. */
  [k: string]: number;
}

export function countsOf(snapshot: ArtifactsSnapshot): SnapshotCounts {
  const counts: SnapshotCounts = {
    notes: snapshot.notes.length,
    blocks: snapshot.notes.reduce((n, note) => n + note.blocks.length, 0),
    chat: snapshot.chat.length,
    folders: snapshot.folders.length,
  };
  for (const c of CONTRIBUTORS) {
    if (c.field === "notes" || c.field === "folders" || c.field === "chat") continue;
    const items = (snapshot[c.field] as unknown[]) ?? [];
    counts[c.field] = c.count ? c.count(items as never[]) : items.length;
  }
  return counts;
}

/** Runtime guard so an unrelated JSON file fails cleanly rather than
 *  overwriting a library with nonsense. Vertical fields are optional (an old
 *  snapshot written before the vertical existed still loads), so only the
 *  substrate fields are structurally required. */
export function isArtifactsSnapshot(x: unknown): x is ArtifactsSnapshot {
  if (!x || typeof x !== "object") return false;
  const s = x as Record<string, unknown>;
  return (
    s.kind === ARTIFACTS_SNAPSHOT_KIND &&
    s.version === ARTIFACTS_SNAPSHOT_VERSION &&
    Array.isArray(s.notes) &&
    Array.isArray(s.folders) &&
    Array.isArray(s.chat)
  );
}

/** Read the whole local library out of IndexedDB. Non-destructive by
 *  construction -- P3-1's do-not-modify keeps the local store intact during
 *  the dual-read window ("retained read-only, not deleted"), so the migration
 *  direction only ever reads. */
export async function buildSnapshot(repo: Repo): Promise<ArtifactsSnapshot> {
  const parts = await Promise.all(
    CONTRIBUTORS.map(async (c) => [c.field, await c.read(repo)] as const),
  );
  const snapshot: ArtifactsSnapshot = {
    kind: ARTIFACTS_SNAPSHOT_KIND,
    version: ARTIFACTS_SNAPSHOT_VERSION,
    createdAt: Date.now(),
    notes: [],
    folders: [],
    chat: [],
  };
  for (const [field, items] of parts) snapshot[field] = items;
  return snapshot;
}

/** Write a snapshot back into IndexedDB, replacing what's there.
 *
 *  This is the ROLLBACK direction and it is deliberately destructive: coming
 *  back from the server means the server's copy wins, so a stale local row
 *  must not survive alongside it. (That does not contradict the dual-read
 *  window's "retained read-only" rule -- that rule governs the migration,
 *  which never calls this.) Jobs are left alone: ephemeral, never part of a
 *  snapshot. */
export async function restoreSnapshot(
  repo: Repo,
  snapshot: ArtifactsSnapshot,
): Promise<SnapshotCounts> {
  if (!isArtifactsSnapshot(snapshot)) {
    throw new Error("Not a valid KnowledgeOS library snapshot.");
  }
  await repo.clearLibrary();
  const ordered = [...CONTRIBUTORS].sort((a, b) => a.order - b.order);
  for (const c of ordered) {
    const items = (snapshot[c.field] as unknown[]) ?? [];
    await c.write(repo, items as never[]);
  }
  return countsOf(snapshot);
}
