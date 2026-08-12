/* IndexedDB Store implementation, backed by the `idb` package. One object
   store per entry in COLLECTIONS, keyed by "id". This is what the app uses
   at runtime; tests use memoryStore instead. */

import { openDB, type IDBPDatabase } from "idb";
import { COLLECTIONS, type Store } from "./index";

// v2 (P3-3c): adds the `pendingNoteWrites` object store. openDB's `upgrade`
// callback only runs when the requested version exceeds what an existing
// database already has, so this bump is what makes an already-migrated
// installation actually gain the new store -- the loop below is generic
// over COLLECTIONS and would silently do nothing for existing installs
// without it. Additive only: every existing store and its data are
// untouched (IndexedDB upgrades never drop a store this callback doesn't
// touch).
const DB_VERSION = 2;

// "nitroai" locates every existing installation's IndexedDB database --
// notes, cards, FSRS history. It must NOT change with the KnowledgeOS
// rename (P0.5-3, I-NC41): renaming it would silently orphan that data,
// since a new empty database would open at the new name instead.
// See frontend/STORAGE-IDENTIFIERS.md for the full list of pinned names.
export async function idbStore(name = "nitroai"): Promise<Store> {
  const db: IDBPDatabase = await openDB(name, DB_VERSION, {
    upgrade(database) {
      for (const collection of Object.values(COLLECTIONS)) {
        if (!database.objectStoreNames.contains(collection)) {
          database.createObjectStore(collection, { keyPath: "id" });
        }
      }
    },
  });

  return {
    async get<T>(collection: string, id: string): Promise<T | undefined> {
      return (await db.get(collection, id)) as T | undefined;
    },

    async put<T extends { id: string }>(collection: string, value: T): Promise<T> {
      await db.put(collection, value);
      return value;
    },

    async delete(collection: string, id: string): Promise<void> {
      await db.delete(collection, id);
    },

    async all<T>(collection: string): Promise<T[]> {
      return (await db.getAll(collection)) as T[];
    },

    async where<T>(collection: string, match: Partial<T>): Promise<T[]> {
      const entries = Object.entries(match as Record<string, unknown>);
      const rows = (await db.getAll(collection)) as T[];
      return rows.filter((row) =>
        entries.every(
          ([key, val]) => (row as Record<string, unknown>)[key] === val,
        ),
      );
    },

    async clear(collection: string): Promise<void> {
      await db.clear(collection);
    },
  };
}
