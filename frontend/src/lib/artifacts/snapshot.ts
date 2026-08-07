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
import type { ChatTurn, Flashcard, Folder, Note } from "../types";

/* Mirrors the `kind` + `version` guard the two existing bundle formats use
   (lib/import.ts, lib/cko/importBundle.ts), and the constants artifacts.py
   checks server-side, so a mis-typed or unrelated JSON file is rejected whole
   rather than half-applied. */
export const ARTIFACTS_SNAPSHOT_KIND = "knowledgeos-artifacts-snapshot";
export const ARTIFACTS_SNAPSHOT_VERSION = 1;

export interface ArtifactsSnapshot {
  kind: string;
  version: number;
  createdAt?: number;
  notes: Note[];
  folders: Folder[];
  cards: Flashcard[];
  chat: ChatTurn[];
}

export interface SnapshotCounts {
  notes: number;
  blocks: number;
  cards: number;
  chat: number;
  folders: number;
}

export function countsOf(snapshot: ArtifactsSnapshot): SnapshotCounts {
  return {
    notes: snapshot.notes.length,
    blocks: snapshot.notes.reduce((n, note) => n + note.blocks.length, 0),
    cards: snapshot.cards.length,
    chat: snapshot.chat.length,
    folders: snapshot.folders.length,
  };
}

/** Runtime guard so an unrelated JSON file fails cleanly rather than
 *  overwriting a library with nonsense. */
export function isArtifactsSnapshot(x: unknown): x is ArtifactsSnapshot {
  if (!x || typeof x !== "object") return false;
  const s = x as Record<string, unknown>;
  return (
    s.kind === ARTIFACTS_SNAPSHOT_KIND &&
    s.version === ARTIFACTS_SNAPSHOT_VERSION &&
    Array.isArray(s.notes) &&
    Array.isArray(s.folders) &&
    Array.isArray(s.cards) &&
    Array.isArray(s.chat)
  );
}

/** Read the whole local library out of IndexedDB. Non-destructive by
 *  construction -- P3-1's do-not-modify keeps the local store intact during
 *  the dual-read window ("retained read-only, not deleted"), so the migration
 *  direction only ever reads. */
export async function buildSnapshot(repo: Repo): Promise<ArtifactsSnapshot> {
  const [notes, folders, cards, chat] = await Promise.all([
    repo.listNotes(),
    repo.listFolders(),
    repo.allCards(),
    repo.allChat(),
  ]);
  return {
    kind: ARTIFACTS_SNAPSHOT_KIND,
    version: ARTIFACTS_SNAPSHOT_VERSION,
    createdAt: Date.now(),
    notes,
    folders,
    cards,
    chat,
  };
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
  for (const f of snapshot.folders) await repo.putFolder(f);
  for (const n of snapshot.notes) await repo.putNote(n);
  await repo.putCards(snapshot.cards);
  for (const t of snapshot.chat) await repo.putChat(t);
  return countsOf(snapshot);
}
