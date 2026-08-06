/* Import of a CKO note-bodies bundle produced by a one-off backend script
   (P2-3 backfill: a disposable Node script that talks to media-worker
   directly and is deleted after use -- IndexedDB is browser-only, so the app
   still owns storage; the script only produces Markdown, mirroring the split
   ../import.ts already uses for the playlist CLI). The Markdown -> Block[]
   conversion happens HERE, in the browser (markdown.ts is DOM-bound).

   Re-backfill semantics: a note is matched to a prior one by sourceId
   (I-NC6 provenance), not title -- a match is REPLACED so re-running the
   script never leaves stale study material or duplicates behind.
   `sourceText` always stays "" (I-NC7: no cached source text for a
   CKO-backed note), independent of anything the bundle item carries. */

import type { Repo } from "../db";
import type { Note } from "../types";
import type { VisualStatus } from "./client";
import { uuid, now } from "../ids";
import { markdownToBlocks } from "../markdown";

export const CKO_BUNDLE_KIND = "knowledgeos-cko-notes";
export const CKO_BUNDLE_VERSION = 1;

export interface CkoBundleItem {
  sourceId: string;
  title: string | null;
  visualStatus?: VisualStatus;
  markdown: string;
  /* "ok" items are imported; anything else (e.g. "error": generation
     failed) is counted and left out -- same convention as PlaylistBundleItem. */
  status?: "ok" | "error";
  error?: string;
}

export interface CkoBundle {
  version: number;
  kind: string;
  createdAt?: number | null;
  items: CkoBundleItem[];
}

export interface CkoImportResult {
  imported: number; // brand-new notes
  replaced: number; // existing notes (same sourceId) overwritten
  skipped: number; // items not "ok" or with empty markdown
  noteIds: string[]; // ids of notes written (new + replaced)
}

/** Runtime guard so a mis-typed / unrelated JSON file fails cleanly. */
export function isCkoBundle(x: unknown): x is CkoBundle {
  if (!x || typeof x !== "object") return false;
  const b = x as Record<string, unknown>;
  return b.kind === CKO_BUNDLE_KIND && Array.isArray(b.items);
}

/** Apply a bundle to the repo. Idempotent per sourceId (replace, not duplicate).
 *  Throws on a structurally invalid bundle. */
export async function importCkoBundle(repo: Repo, bundle: CkoBundle): Promise<CkoImportResult> {
  if (!isCkoBundle(bundle)) {
    throw new Error("Not a valid CKO notes bundle.");
  }

  // Map existing notes by their sourceId so re-imports replace in place.
  const existing = await repo.listNotes();
  const noteIdBySource = new Map<string, string>();
  for (const n of existing) {
    if (n.sourceId) noteIdBySource.set(n.sourceId, n.id);
  }

  const result: CkoImportResult = { imported: 0, replaced: 0, skipped: 0, noteIds: [] };

  for (const item of bundle.items) {
    if ((item.status && item.status !== "ok") || !item.markdown?.trim() || !item.sourceId) {
      result.skipped++;
      continue;
    }

    const prior = noteIdBySource.get(item.sourceId);
    if (prior) {
      await repo.deleteNote(prior); // cascade-clears derived study material
      result.replaced++;
    } else {
      result.imported++;
    }

    const t = now();
    const note: Note = {
      id: uuid(),
      title: item.title?.trim() || item.sourceId,
      sourceKind: "youtube",
      sourceText: "", // I-NC7: no cached source text for a CKO-backed note
      sourceId: item.sourceId,
      ...(item.visualStatus ? { sourceMeta: { visualStatus: item.visualStatus } } : {}),
      blocks: markdownToBlocks(item.markdown),
      createdAt: t,
      updatedAt: t,
      lastOpenedAt: t,
    };
    await repo.putNote(note);
    // A later item with the same sourceId would now replace this one too.
    noteIdBySource.set(item.sourceId, note.id);
    result.noteIds.push(note.id);
  }

  return result;
}
