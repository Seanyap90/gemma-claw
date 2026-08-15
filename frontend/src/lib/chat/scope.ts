/* P11-4 (ADR-20, ADR-21): resolves a folder to the source_id set chat scope
   needs. The folder tree lives client-side (Repo.listFolders/listNotes); a
   folder = itself plus every descendant subfolder, recursively -- "folder
   chat" always means the whole subtree, not just direct children. */

import type { Folder, Note } from "../types";

export interface ScopeResolution {
  /** CKO-backed source_ids in scope -- what actually reaches retrieval. */
  sourceIds: string[];
  /** Every note in scope, CKO-backed or not (P11-5's "N of M" denominator). */
  totalNotes: number;
}

/** `folderId` plus every folder reachable by following `parentId` downward. */
export function folderSubtreeIds(folders: Folder[], folderId: string): Set<string> {
  const ids = new Set<string>([folderId]);
  const stack = [folderId];
  while (stack.length > 0) {
    const cur = stack.pop()!;
    for (const f of folders) {
      if (f.parentId === cur && !ids.has(f.id)) {
        ids.add(f.id);
        stack.push(f.id);
      }
    }
  }
  return ids;
}

/** Resolves a folder (and its whole subtree) to the notes in it, split into
 *  the CKO-backed subset (searchable) and the total (ADR-22: a plain note
 *  stays plain and invisible to chat, but must never be silently dropped
 *  from the count). */
export function resolveFolderScope(folders: Folder[], notes: Note[], folderId: string): ScopeResolution {
  const subtree = folderSubtreeIds(folders, folderId);
  const inScope = notes.filter((n) => n.folderId !== undefined && subtree.has(n.folderId));
  const sourceIds = inScope.filter((n) => n.sourceId).map((n) => n.sourceId!);
  return { sourceIds, totalNotes: inScope.length };
}
