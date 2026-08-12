/* P3-4: staleness detection (NITRO-CKO-BACKLOG.md; I-NC13, I-NC20, AC-13,
   AC-19, AC-20).

   Do-not-modify (P3-4's own line): the sweep must not fetch /digest (AC-20)
   -- GET /sources already returns every source's current etag + etag_parts
   in one request, which is all classification needs. Notes without a
   sourceId are outside this model entirely: never stale, never regenerated
   (they have no CKO source to compare against). */

import type { Repo } from "../db";
import type { Note, SourceStampParts } from "../types";
import { ckoGetSources, type CkoEtagParts } from "./client";

export type StalenessKind = "fresh" | "stale" | "generation-only" | "unknown";

/** Compares a note's stamp (captured at generation, I-NC20) to a source's
 *  current etag. `unknown` (no stamp at all -- a pre-P3-2b note, or one
 *  backfilled without an engine) is deliberately never reported as stale:
 *  fabricating a stamp from today's state would assert the note is current
 *  when nobody actually checked, the same discipline SourceStampParts' own
 *  comment states. When the parts are available on both sides, a change
 *  confined to `generation` alone (P3-2b's own reasoning: /reindex_all bumps
 *  it for every source) is distinguished from a real content change --
 *  AC-19's own example, applying a correction, changes `correctionsDigest`
 *  and is `stale`. Without parts on either side (an older stamp, or a
 *  media-worker predating P3-2b), any mismatch is conservatively `stale`. */
export function classifyStaleness(
  stamp: string | undefined,
  stampParts: SourceStampParts | undefined,
  currentEtag: string,
  currentParts: CkoEtagParts | undefined,
): StalenessKind {
  if (!stamp) return "unknown";
  if (stamp === currentEtag) return "fresh";
  if (!stampParts || !currentParts) return "stale";
  const contentChanged =
    stampParts.manifestDigest !== currentParts.manifest_digest ||
    stampParts.correctionsDigest !== currentParts.corrections_digest ||
    stampParts.sidecarDigest !== currentParts.sidecar_digest;
  return contentChanged ? "stale" : "generation-only";
}

export interface StaleNote {
  note: Note;
  kind: "stale" | "generation-only";
  currentEtag: string;
}

/** The sweep: one request (`GET /sources`, AC-20), compared against notes
 *  already held locally (no request at all, post-P3-3 cutover). Returns
 *  only notes that are actually out of date -- `fresh` and `unknown` notes
 *  are not included, so the caller's queue is exactly AC-13's "one queue"
 *  of things that actually need review, not the whole library. */
export async function sweepStaleness(repo: Repo): Promise<StaleNote[]> {
  const [notes, sources] = await Promise.all([repo.listNotes(), ckoGetSources()]);
  const bySourceId = new Map(sources.map((s) => [s.source_id, s]));

  const stale: StaleNote[] = [];
  for (const note of notes) {
    if (!note.sourceId) continue; // do-not-modify: non-CKO notes are never stale
    const source = bySourceId.get(note.sourceId);
    if (!source) continue; // source no longer in the CKO -- a separate concern, not staleness
    const kind = classifyStaleness(
      note.sourceStamp,
      note.sourceStampParts,
      source.etag,
      source.etag_parts,
    );
    if (kind === "stale" || kind === "generation-only") {
      stale.push({ note, kind, currentEtag: source.etag });
    }
  }
  return stale;
}
