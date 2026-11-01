/* Storage abstraction. The app uses the IndexedDB implementation; tests use the
   in-memory one. A future Rust/SQLite backend implements the same Store. */

import type { ChatTurn, Flashcard, Folder, Job, Note } from "../types";

/* Collections keyed by id. `by` fields enable cheap filtered reads. */
export interface Store {
  get<T>(collection: string, id: string): Promise<T | undefined>;
  put<T extends { id: string }>(collection: string, value: T): Promise<T>;
  delete(collection: string, id: string): Promise<void>;
  all<T>(collection: string): Promise<T[]>;
  /* Shallow equality filter over top-level fields. */
  where<T>(collection: string, match: Partial<T>): Promise<T[]>;
  clear(collection: string): Promise<void>;
  /* Optional: a backend that can clear one note's chat as a single operation,
     including any server-side context kept for that conversation. httpStore
     implements it; idb/memory have nothing but the rows themselves. */
  clearChatForNote?(noteId: string): Promise<void>;
}

export const COLLECTIONS = {
  notes: "notes",
  folders: "folders",
  flashcards: "flashcards",
  chat: "chat",
  jobs: "jobs",
  /* P3-3c: NOT part of Repo's vocabulary -- no Repo method touches this.
     lib/db/offlineQueue.ts opens its own local idbStore() handle (never
     httpStore) and uses this collection directly, to buffer a note save
     that failed while offline. Listed here only so idb.ts's per-collection
     object-store creation picks it up on the DB_VERSION bump. */
  pendingNoteWrites: "pendingNoteWrites",
} as const;

/* High-level repository over a Store. This is what generation code and the UI
   use; it never touches the raw Store directly. */
export class Repo {
  constructor(private store: Store) {}

  /* Bumped per note by clearChat, so a turn that started before the clear can
     tell not to write its answer into the cleared chat. In memory on purpose:
     it only has to outlive a turn, not a reload. */
  private chatEpochs = new Map<string, number>();

  // notes
  getNote = (id: string) => this.store.get<Note>(COLLECTIONS.notes, id);
  putNote = (n: Note) => this.store.put(COLLECTIONS.notes, n);
  deleteNote = async (id: string) => {
    await this.store.delete(COLLECTIONS.notes, id);
    for (const c of [COLLECTIONS.flashcards, COLLECTIONS.chat]) {
      const rows = await this.store.where<{ id: string; noteId: string }>(c, {
        noteId: id,
      } as Partial<{ id: string; noteId: string }>);
      await Promise.all(rows.map((r) => this.store.delete(c, r.id)));
    }
  };
  listNotes = async () =>
    (await this.store.all<Note>(COLLECTIONS.notes)).sort(
      (a, b) => b.lastOpenedAt - a.lastOpenedAt,
    );

  // folders
  listFolders = () => this.store.all<Folder>(COLLECTIONS.folders);
  putFolder = (f: Folder) => this.store.put(COLLECTIONS.folders, f);

  /* P11-2 (ADR-20): reparents children to the deleted folder's own parent
     instead of orphaning them. Client-orchestrated (read-all, N writes,
     delete) rather than relying on one Store backend's atomicity, since the
     Store interface is generic across idb/memory/http and folders carry no
     If-Match (F4) -- httpStore's DELETE route additionally reparents
     server-side (media-worker/server.py), so a second client also hitting it
     directly still gets the atomic version; this path is what keeps
     idb/memory backends correct too, and is a no-op re-walk (finds nothing
     left to move) when the server already did it. */
  deleteFolder = async (id: string) => {
    const target = await this.store.get<Folder>(COLLECTIONS.folders, id);
    if (!target) return;
    const newParentId = target.parentId;

    const allFolders = await this.store.all<Folder>(COLLECTIONS.folders);
    for (const f of allFolders) {
      if (f.id !== id && f.parentId === id) {
        await this.store.put(COLLECTIONS.folders, { ...f, parentId: newParentId });
      }
    }

    const allNotes = await this.store.all<Note>(COLLECTIONS.notes);
    for (const n of allNotes) {
      if (n.folderId === id) {
        await this.store.put(COLLECTIONS.notes, { ...n, folderId: newParentId });
      }
    }

    await this.store.delete(COLLECTIONS.folders, id);
  };

  // flashcards
  /* P3-3e (NITRO-CKO-BACKLOG.md): excludes retired cards -- I-NC9's "retire,
     don't delete, until the user confirms" (regenerate.ts's mergeCards) is
     unreachable today (nothing calls it yet), so this filter is currently a
     no-op in practice, but it must land before mergeCards' first live call
     or retired cards reappear in the review deck the moment regeneration
     ships. Store.where only does shallow equality, so a `retiredAt: null`
     match can't express "absent or null" -- filtered here instead. Deliberately
     NOT applied to allCards (P3-1, below): a retired card must still survive
     a snapshot export/import round trip. */
  cardsFor = async (noteId: string) => {
    const cards = await this.store.where<Flashcard>(COLLECTIONS.flashcards, { noteId });
    return cards.filter((c) => c.retiredAt == null);
  };
  putCard = (c: Flashcard) => this.store.put(COLLECTIONS.flashcards, c);
  putCards = (cs: Flashcard[]) =>
    Promise.all(cs.map((c) => this.store.put(COLLECTIONS.flashcards, c)));

  // chat
  chatFor = async (noteId: string) =>
    (await this.store.where<ChatTurn>(COLLECTIONS.chat, { noteId })).sort(
      (a, b) => a.at - b.at,
    );
  putChat = (t: ChatTurn) => this.store.put(COLLECTIONS.chat, t);
  chatEpoch = (noteId: string) => this.chatEpochs.get(noteId) ?? 0;
  clearChat = async (noteId: string) => {
    this.chatEpochs.set(noteId, this.chatEpoch(noteId) + 1);
    if (this.store.clearChatForNote) return this.store.clearChatForNote(noteId);
    const rows = await this.store.where<ChatTurn>(COLLECTIONS.chat, { noteId });
    await Promise.all(rows.map((r) => this.store.delete(COLLECTIONS.chat, r.id)));
  };

  /* P3-1 (NITRO-CKO-BACKLOG.md): whole-library reads, for building a
     migration/rollback snapshot. The per-note readers above answer "this
     note's cards/chat"; a snapshot needs every row regardless of note, and
     reaching into `store` from outside the Repo would break the abstraction
     the rest of the app holds to. Read-only -- the migration direction never
     mutates the local store (ADR-4's dual-read window keeps it intact). */
  allCards = () => this.store.all<Flashcard>(COLLECTIONS.flashcards);
  allChat = () => this.store.all<ChatTurn>(COLLECTIONS.chat);

  /* P3-1: the rollback direction's "replace, don't merge" step. Clears the
     four library collections and deliberately NOT `jobs` -- SPEC §2.4 calls a
     Job ephemeral pipeline state that never enters artifacts.db, so it is
     neither migrated nor restored. */
  clearLibrary = async () => {
    for (const c of [
      COLLECTIONS.notes,
      COLLECTIONS.folders,
      COLLECTIONS.flashcards,
      COLLECTIONS.chat,
    ]) {
      await this.store.clear(c);
    }
  };

  // jobs
  listJobs = () => this.store.all<Job>(COLLECTIONS.jobs);
  putJob = (j: Job) => this.store.put(COLLECTIONS.jobs, j);
  activeJobs = async () =>
    (await this.store.all<Job>(COLLECTIONS.jobs)).filter(
      (j) => j.status === "running" || j.status === "queued",
    );
}
