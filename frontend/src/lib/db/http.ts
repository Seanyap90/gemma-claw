/* HTTP-backed Store implementation, calling media-worker's /artifacts/* CRUD
   surface (P3-3 store cutover, NITRO-CKO-BACKLOG.md; design proposal
   accepted 2026-08-12). Implements the exact same Store interface idb.ts and
   memory.ts do -- Repo does not change, and nothing in this file is wired
   into the app yet (lib/app.tsx's getRepo() still builds idbStore()). That
   flip is its own, separate, deliberately breaking change.

   Reuses ckoFetch (lib/cko/client.ts) rather than a new transport: same
   container, same base URL, same X-API-Key gate, same CkoError shape.

   Collection -> route-segment mapping. Not 1:1: `flashcards` (the Store
   collection name, kept for compatibility with idb.ts/memory.ts) maps to the
   server's `/artifacts/cards` routes, because the underlying artifacts.db
   table and every route built for it are named `cards` (SCHEMA in
   artifacts.py; "flashcards" is this codebase's client-side name for the
   same thing, predating the server-side schema). `jobs` maps to nothing --
   see below. */

import { ckoFetch, CkoError } from "../cko/client";
import type { Store } from "./index";
import { COLLECTIONS } from "./index";

const SERVER_COLLECTION: Record<string, string> = {
  [COLLECTIONS.notes]: "notes",
  [COLLECTIONS.folders]: "folders",
  [COLLECTIONS.flashcards]: "cards",
  [COLLECTIONS.chat]: "chat",
};

/* `jobs` never reaches artifacts.db -- there is no `jobs` table (SPEC §2.4:
   a Job is ephemeral pipeline state, never migrated; P3-1's clearLibrary
   already excludes it on the same grounds). HttpStore routes that one
   collection to a local Store instead, so from Repo's point of view there is
   still exactly one Store object and no call-site change. */
function isLocalOnly(collection: string): boolean {
  return collection === COLLECTIONS.jobs;
}

async function getJson<T>(path: string): Promise<T> {
  const res = await ckoFetch(path);
  return res.json() as Promise<T>;
}

async function getOrUndefined<T>(path: string): Promise<T | undefined> {
  try {
    return await getJson<T>(path);
  } catch (e) {
    if (e instanceof CkoError && e.status === 404) return undefined;
    throw e;
  }
}

export async function httpStore(localJobsStore: Store): Promise<Store> {
  async function get<T>(collection: string, id: string): Promise<T | undefined> {
    if (isLocalOnly(collection)) return localJobsStore.get<T>(collection, id);
    const seg = SERVER_COLLECTION[collection];
    return getOrUndefined<T>(`/artifacts/${seg}/${encodeURIComponent(id)}`);
  }

  async function put<T extends { id: string }>(collection: string, value: T): Promise<T> {
    if (isLocalOnly(collection)) return localJobsStore.put<T>(collection, value);
    const seg = SERVER_COLLECTION[collection];
    await ckoFetch(`/artifacts/${seg}/${encodeURIComponent(value.id)}`, {
      method: "PUT",
      body: JSON.stringify(value),
    });
    // The note PUT route returns {status:"ok"} (+ an ETag header) rather
    // than echoing the note -- see the P3-3 design proposal's decision to
    // ship without If-Match at cutover. Every Store implementation's put()
    // contract is "resolves to the value that was written", so returning
    // the input, not a re-fetch, is correct here and avoids an extra round
    // trip for every write.
    return value;
  }

  async function del(collection: string, id: string): Promise<void> {
    if (isLocalOnly(collection)) return localJobsStore.delete(collection, id);
    const seg = SERVER_COLLECTION[collection];
    await ckoFetch(`/artifacts/${seg}/${encodeURIComponent(id)}`, { method: "DELETE" });
  }

  async function all<T>(collection: string): Promise<T[]> {
    if (isLocalOnly(collection)) return localJobsStore.all<T>(collection);
    if (collection === COLLECTIONS.notes) {
      const body = await getJson<{ notes: T[] }>("/artifacts/notes");
      return body.notes;
    }
    if (collection === COLLECTIONS.folders) {
      const body = await getJson<{ folders: T[] }>("/artifacts/folders");
      return body.folders;
    }
    // flashcards/chat: no list-everything route -- Repo.allCards()/allChat()
    // exist only to build a pre-cutover migration snapshot (P3-1), a rare,
    // whole-library read /artifacts/export already serves byte-identically.
    // Adding dedicated routes for a call site this infrequent would be new
    // surface with no other caller.
    const snapshot = await getJson<{ cards: unknown[]; chat: unknown[] }>("/artifacts/export");
    const key = collection === COLLECTIONS.flashcards ? "cards" : "chat";
    return snapshot[key] as T[];
  }

  async function where<T>(collection: string, match: Partial<T>): Promise<T[]> {
    if (isLocalOnly(collection)) return localJobsStore.where<T>(collection, match);
    const entries = Object.entries(match as Record<string, unknown>);
    // The only shape either caller (Repo.cardsFor/chatFor) ever sends is
    // exactly {noteId}; that maps directly onto the note-scoped list routes
    // P3-3's design proposal added. Anything else falls back to a full read
    // plus the same shallow-equality filter idb.ts/memory.ts use, which is
    // correct for every shape, just not the fast path.
    if (
      entries.length === 1 &&
      entries[0][0] === "noteId" &&
      (collection === COLLECTIONS.flashcards || collection === COLLECTIONS.chat)
    ) {
      const noteId = encodeURIComponent(entries[0][1] as string);
      if (collection === COLLECTIONS.flashcards) {
        const body = await getJson<{ cards: T[] }>(`/artifacts/notes/${noteId}/cards`);
        return body.cards;
      }
      const body = await getJson<{ chat: T[] }>(`/artifacts/notes/${noteId}/chat`);
      return body.chat;
    }
    const rows = await all<T>(collection);
    return rows.filter((row) =>
      entries.every(([key, val]) => (row as Record<string, unknown>)[key] === val),
    );
  }

  async function clear(collection: string): Promise<void> {
    if (isLocalOnly(collection)) return localJobsStore.clear(collection);
    const seg = SERVER_COLLECTION[collection];
    await ckoFetch(`/artifacts/${seg}`, { method: "DELETE" });
  }

  return { get, put, delete: del, all, where, clear };
}
