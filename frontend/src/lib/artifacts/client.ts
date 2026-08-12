/* HTTP client for media-worker's artifacts.db migration surface (P3-1,
   NITRO-CKO-BACKLOG.md; ADR-4, SPEC §7.6).

   Two directions and no per-row CRUD, on purpose: P3-3 owns the CRUD store
   that makes the server authoritative, and ADR-4 requires the rollback path
   to exist and be exercised *before* that cutover. Nothing here changes where
   the app reads from -- IndexedDB is still the only store the app itself
   uses, and stays that way until P3-3.

   Transport is shared with the CKO client (same container, same base URL,
   same P0-6 X-API-Key gate), so ckoFetch is reused rather than duplicated;
   failures surface as the same CkoError, including the "unconfigured" case
   that points the user at Settings. */

import { ckoFetch } from "../cko/client";
import type { ArtifactsSnapshot, SnapshotCounts } from "./snapshot";
import { isArtifactsSnapshot } from "./snapshot";
import type { Note } from "../types";

/** Migrate a full library up into artifacts.db. Replace-all and idempotent:
 *  re-running it re-syncs rather than duplicating. */
export async function pushSnapshot(snapshot: ArtifactsSnapshot): Promise<SnapshotCounts> {
  const res = await ckoFetch("/artifacts/import", {
    method: "POST",
    body: JSON.stringify(snapshot),
  });
  const body = (await res.json()) as { imported: SnapshotCounts };
  return body.imported;
}

/** The rollback direction: pull the server's copy back down as a snapshot.
 *  Validates the payload here so a truncated or unrelated response can never
 *  reach restoreSnapshot() and clobber a local library. */
export async function pullSnapshot(): Promise<ArtifactsSnapshot> {
  const res = await ckoFetch("/artifacts/export");
  const body: unknown = await res.json();
  if (!isArtifactsSnapshot(body)) {
    throw new Error("The server did not return a valid library snapshot.");
  }
  return body;
}

/** Create-or-get by `note.sourceId` (P3-3f). Deliberately NOT `Repo.putNote`
 *  / `Store.put`: `Store.put` is an unconditional upsert-by-id, which is
 *  exactly the check-then-act shape that let two devices backfilling
 *  concurrently both see "no note for source X" and both insert. This calls
 *  `POST /artifacts/notes` instead, which resolves the race with a partial
 *  UNIQUE index server-side (`artifacts.py`'s `create_note_for_source`), not
 *  with application logic. `created: false` means the candidate this caller
 *  built (its own id, its own freshly generated blocks) was discarded --
 *  some other writer's note for this source already won, and the winner is
 *  returned instead. Callers must not treat that candidate as if it were
 *  saved. */
export async function createNoteForSource(
  note: Note,
): Promise<{ note: Note; created: boolean }> {
  const res = await ckoFetch("/artifacts/notes", {
    method: "POST",
    body: JSON.stringify(note),
  });
  return res.json() as Promise<{ note: Note; created: boolean }>;
}

export interface ArtifactsStats {
  notes: number;
  blocks: number;
  cards: number;
  chat_turns: number;
  folders: number;
}

/** Row counts straight from artifacts.db -- the cheap "did it land" check,
 *  read back from the store itself rather than echoed from the request. */
export async function fetchStats(): Promise<ArtifactsStats> {
  const res = await ckoFetch("/artifacts/stats");
  return res.json() as Promise<ArtifactsStats>;
}
