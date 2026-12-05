/* Import of a playlist-notes bundle produced by the headless CLI
   (scripts/playlist-ingest.ts -- REMOVED 2026-11-23 with the client note
   generator; this importer now only reads bundles made before that). The CLI ran in Node and could only produce
   Markdown; the Markdown -> Block[] conversion (markdownToBlocks) happens HERE,
   in the browser, keeping the CLI free of DOM-bound imports.

   Re-ingest semantics: a note is matched to a prior one by sourceMeta.videoId.
   A match is REPLACED (old note + its derived flashcards/chat are deleted,
   then the fresh note is written) so re-running the CLI never leaves stale
   study material behind or creates duplicates. */

import type { Repo } from "./db";
import type { Note } from "./types";
import { uuid, now } from "./ids";
import { markdownToBlocks } from "./markdown";

// Pinned identifier (P0.5-3, I-NC41 principle): an already-exported bundle
// file on someone's disk has this exact string embedded in it. Changing it
// would make isPlaylistBundle() reject a file that used to be valid, with no
// upside -- this string is never shown to a user. See STORAGE-IDENTIFIERS.md.
export const BUNDLE_KIND = "nitroai-playlist-notes";
export const BUNDLE_VERSION = 1;

export interface PlaylistBundleItem {
  videoId: string;
  url: string;
  title: string | null;
  playlistIndex?: number;
  language?: string;
  sourceText: string;
  markdown: string;
  /* "ok" items are imported; anything else (e.g. "skipped": no captions) is
     counted and left out. */
  status?: "ok" | "skipped" | "error";
  error?: string;
}

export interface PlaylistBundle {
  version: number;
  kind: string;
  source?: { playlistUrl?: string; playlistId?: string };
  createdAt?: number | null;
  items: PlaylistBundleItem[];
}

export interface ImportResult {
  imported: number; // brand-new notes
  replaced: number; // existing notes (same videoId) overwritten
  skipped: number; // items not "ok" or with empty markdown
  noteIds: string[]; // ids of notes written (new + replaced)
}

/** Runtime guard so a mis-typed / unrelated JSON file fails cleanly. */
export function isPlaylistBundle(x: unknown): x is PlaylistBundle {
  if (!x || typeof x !== "object") return false;
  const b = x as Record<string, unknown>;
  return b.kind === BUNDLE_KIND && Array.isArray(b.items);
}

/** Apply a bundle to the repo. Idempotent per videoId (replace, not duplicate).
 *  Throws on a structurally invalid bundle. */
export async function importPlaylistBundle(
  repo: Repo,
  bundle: PlaylistBundle,
): Promise<ImportResult> {
  if (!isPlaylistBundle(bundle)) {
    throw new Error("Not a valid playlist-notes bundle.");
  }

  // Map existing notes by their source videoId so re-imports replace in place.
  const existing = await repo.listNotes();
  const noteIdByVideo = new Map<string, string>();
  for (const n of existing) {
    const vid = n.sourceMeta?.videoId;
    if (typeof vid === "string" && vid) noteIdByVideo.set(vid, n.id);
  }

  const result: ImportResult = { imported: 0, replaced: 0, skipped: 0, noteIds: [] };

  for (const item of bundle.items) {
    if ((item.status && item.status !== "ok") || !item.markdown?.trim() || !item.videoId) {
      result.skipped++;
      continue;
    }

    const prior = noteIdByVideo.get(item.videoId);
    if (prior) {
      await repo.deleteNote(prior); // cascade-clears derived study material
      result.replaced++;
    } else {
      result.imported++;
    }

    const t = now();
    const note: Note = {
      id: uuid(),
      title: item.title?.trim() || "Untitled Document",
      sourceKind: "youtube",
      sourceText: item.sourceText ?? "",
      sourceMeta: {
        url: item.url,
        videoId: item.videoId,
        ...(item.playlistIndex != null ? { playlistIndex: item.playlistIndex } : {}),
      },
      blocks: markdownToBlocks(item.markdown),
      createdAt: t,
      updatedAt: t,
      lastOpenedAt: t,
    };
    await repo.putNote(note);
    // A later item with the same videoId would now replace this one too.
    noteIdByVideo.set(item.videoId, note.id);
    result.noteIds.push(note.id);
  }

  return result;
}
