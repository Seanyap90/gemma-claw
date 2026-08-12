/* P3-3c: offline write buffering for NoteView's debounced save
   (NITRO-CKO-BACKLOG.md). A failed save must never silently discard the
   edit -- the same class of loss P3-3b (If-Match/412) closes for a
   concurrent-writer conflict, this closes for "the network went away
   mid-edit". Scoped to notes only, matching P3-3b's own scope; not a
   generic Store-wide buffer.

   Do-not-modify (P3-3c's own line): this is a retry queue, not a second
   source of truth. Exactly one pending write is kept per note id -- a
   newer edit supersedes an older queued one rather than both being retried
   in order, since resending a stale edit first is wasted work and can only
   ever 412 against the newer one. A queue entry that comes back 412
   (someone else wrote to the note while this device was offline) is
   dropped, not retried forever: P3-3b's own stance is that no generic
   layer can safely re-merge two arbitrary Note objects, and blindly
   retrying the same stale payload against a fresh conflict would either
   loop 412 forever or eventually clobber the other writer's edit -- both
   wrong. The user has to make a fresh edit to try again.

   Persisted in its own local IndexedDB store (never through Repo/httpStore
   -- see COLLECTIONS.pendingNoteWrites' own comment) so a write queued
   while offline survives closing the tab, not just a network blip while it
   stays open. */

import { idbStore } from "./idb";
import { COLLECTIONS, type Repo, type Store } from "./index";
import { CkoError } from "../cko/client";
import type { Note } from "../types";

interface PendingWrite {
  id: string; // note id, also the queue row's key
  note: Note;
  attempts: number;
  queuedAt: number;
}

const BACKOFF_MS = [1000, 2000, 4000, 8000, 16000, 30000];
function backoffFor(attempts: number): number {
  return BACKOFF_MS[Math.min(attempts, BACKOFF_MS.length - 1)];
}

export type QueueStatus = "saved" | "queued" | "conflict";

let localPromise: Promise<Store> | null = null;
let localOverride: Store | null = null;
/** The queue's own local persistence -- deliberately independent of
 *  whatever Store `repo` wraps (httpStore post-cutover), since the whole
 *  point is to keep working while that one is unreachable. */
function localQueueStore(): Promise<Store> {
  if (localOverride) return Promise.resolve(localOverride);
  if (!localPromise) localPromise = idbStore();
  return localPromise;
}

/** Test-only seam: idbStore() needs a real IndexedDB, which this repo's
 *  vitest setup doesn't polyfill (idb.ts itself has no unit tests for the
 *  same reason). Lets offlineQueue.test.ts inject memoryStore() instead of
 *  either adding a new dependency or leaving this module's retry/backoff/
 *  supersession logic untested. */
export function __setLocalQueueStoreForTests(store: Store | null): void {
  localOverride = store;
  localPromise = null;
}

/** Status subscribers, one slot per note id -- whichever component has the
 *  note open (if any) hears about every attempt for it, including ones
 *  triggered by the `online` listener or by resumePendingNoteWrites after a
 *  reload, not just the attempt started by its own edit. */
const statusCallbacks = new Map<string, (status: QueueStatus, detail?: string) => void>();

/** Subscribe to save-status updates for one note. Immediately reports
 *  "queued" if a write is already buffered for it from an earlier session
 *  (a reload while offline) or a still-retrying earlier attempt, so opening
 *  the note doesn't look falsely clean until the next retry fires. Returns
 *  an unsubscribe function. */
export function subscribeQueueStatus(
  noteId: string,
  cb: (status: QueueStatus, detail?: string) => void,
): () => void {
  statusCallbacks.set(noteId, cb);
  void localQueueStore().then((local) =>
    local.get<PendingWrite>(COLLECTIONS.pendingNoteWrites, noteId).then((entry) => {
      if (entry && statusCallbacks.get(noteId) === cb) {
        cb("queued", "Reconnecting…");
      }
    }),
  );
  return () => {
    if (statusCallbacks.get(noteId) === cb) statusCallbacks.delete(noteId);
  };
}

const timers = new Map<string, ReturnType<typeof setTimeout>>();
// Bumped every time queueNoteSave/resumePendingNoteWrites (re)starts an
// attempt chain for a note id -- an in-flight attempt() whose generation no
// longer matches when it resolves is stale (superseded by a newer edit) and
// must not act (must not overwrite the queue with old data, report a stale
// status, or schedule a redundant retry).
const generations = new Map<string, number>();

function clearTimer(id: string): void {
  const t = timers.get(id);
  if (t !== undefined) {
    clearTimeout(t);
    timers.delete(id);
  }
}

async function attempt(
  repo: Repo,
  id: string,
  note: Note,
  count: number,
  generation: number,
): Promise<void> {
  const local = await localQueueStore();
  try {
    await repo.putNote(note);
    if (generations.get(id) !== generation) return; // superseded meanwhile
    await local.delete(COLLECTIONS.pendingNoteWrites, id).catch(() => {});
    timers.delete(id);
    statusCallbacks.get(id)?.("saved");
  } catch (e) {
    if (generations.get(id) !== generation) return; // superseded meanwhile
    if (e instanceof CkoError && e.status === 412) {
      await local.delete(COLLECTIONS.pendingNoteWrites, id).catch(() => {});
      timers.delete(id);
      statusCallbacks
        .get(id)
        ?.(
          "conflict",
          "This note changed elsewhere while you were offline. Your latest edit wasn't saved — reopen the note to see the current version.",
        );
      return;
    }
    const entry: PendingWrite = { id, note, attempts: count + 1, queuedAt: Date.now() };
    await local.put(COLLECTIONS.pendingNoteWrites, entry).catch(() => {});
    statusCallbacks.get(id)?.("queued", e instanceof Error ? e.message : "Can't reach the server.");
    const delay = backoffFor(count);
    const timer = setTimeout(() => {
      void attempt(repo, id, note, count + 1, generation);
    }, delay);
    timers.set(id, timer);
  }
}

/** Save a note, buffering in IndexedDB and retrying with backoff on
 *  failure, instead of resolving/rejecting once. Status updates go to
 *  whatever subscribeQueueStatus(note.id, ...) listener is currently
 *  registered, if any. */
export function queueNoteSave(repo: Repo, note: Note): void {
  ensureOnlineListener(repo);
  clearTimer(note.id);
  const generation = (generations.get(note.id) ?? 0) + 1;
  generations.set(note.id, generation);
  void attempt(repo, note.id, note, 0, generation);
}

/** Re-attempt every write left queued from a previous session (the tab was
 *  closed or reloaded while offline). Called once at app startup, alongside
 *  reconcileJobs -- both are "pick up where a previous session left off"
 *  concerns. Best-effort: a failed resume just re-queues again, same as any
 *  other failed attempt. */
export async function resumePendingNoteWrites(repo: Repo): Promise<void> {
  ensureOnlineListener(repo);
  const local = await localQueueStore();
  const pending = await local.all<PendingWrite>(COLLECTIONS.pendingNoteWrites);
  for (const p of pending) {
    if (timers.has(p.id)) continue; // already being retried
    const generation = (generations.get(p.id) ?? 0) + 1;
    generations.set(p.id, generation);
    void attempt(repo, p.id, p.note, p.attempts, generation);
  }
}

/** Reconnect handling: retry every currently-queued note immediately
 *  instead of waiting out its backoff timer. Installed once, lazily. */
let onlineListenerInstalled = false;
function ensureOnlineListener(repo: Repo): void {
  if (onlineListenerInstalled || typeof window === "undefined") return;
  onlineListenerInstalled = true;
  window.addEventListener("online", () => {
    for (const id of timers.keys()) {
      clearTimer(id);
      const generation = generations.get(id);
      if (generation === undefined) continue;
      void localQueueStore().then((local) =>
        local.get<PendingWrite>(COLLECTIONS.pendingNoteWrites, id).then((entry) => {
          if (entry && generations.get(id) === generation) {
            void attempt(repo, id, entry.note, entry.attempts, generation);
          }
        }),
      );
    }
  });
}
