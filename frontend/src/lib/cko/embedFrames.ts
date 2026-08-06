/* P2-5, NITRO-CKO-BACKLOG.md: "Notes embed frame images and cite locator
   anchors." After a CKO note's body is generated, this attaches provenance
   (I-NC6) to each text block using the same literal-occurrence check P2-4
   uses for flashcards, and inserts a frame block immediately after any
   verbatim-matched block whose chunk carries a frame_path.

   Scope note: a frame block's caption is the matched chunk's own timestamp
   -- that IS the "locator anchor" this citation satisfies. No new inline
   citation syntax is introduced into other block types (do-not-modify:
   existing block types' markdown representation stays untouched); a bigger,
   speculative citation design wasn't something to invent unilaterally.

   Two attribution routes, deliberately unequal (I-NC6 records the triple,
   frame_path AND a verbatim flag -- `verbatim` is a property OF the
   attribution, not a precondition for having one):
     1. literal occurrence  -> verbatim: true.  Strong evidence; remains the
        sole discriminator for §4.3 write-back.
     2. the `[mm:ss]` anchor the model itself cited (ADR-17's timestamp rule)
        -> verbatim: false.  Weaker -- a self-citation, not a quotation -- but
        it is real evidence, and it is what makes the visual pass visible at
        all: measured on the ADR-17 pilot, route 1 alone found 5 frames across
        3 notes where route 2 finds 69. SmolVLM2/Qwen already captioned ~45% of
        chunks with a frame_path; requiring literal overlap threw essentially
        all of that away, because the prompt tells the model to paraphrase.

   `code` is matchable, found by measurement, not assumed: the note prompt
   explicitly instructs the model to synthesize prose in its own words, so
   verbatim matches on prose are rare to nonexistent -- but the model DOES
   faithfully reproduce exact commands/syntax, and technical-tutorial slides
   are exactly the kind of chunk that carries a frame. Excluding "code" here
   originally meant the one place this corpus actually has literal overlap
   was the one place this function wasn't looking. `math`/`table`/`divider`/
   `frame` stay excluded -- no evidence surfaced for those. */

import { uuid } from "../ids";
import type { Block } from "../types";
import type { CkoDigestChunk } from "./client";
import { ckoDigest } from "./client";
import { provenanceFor } from "./provenance";

/* Matches media-worker's DIGEST_WINDOW_SEC default (docker-compose.yml), the
   width of one timeline window. Used as the tolerance when a cited anchor has
   no exactly-matching chunk -- deliberately reusing a value the system already
   fixes rather than inventing a threshold (backlog Rule 1). */
const DIGEST_WINDOW_SEC = 180;

const ANCHOR_RE = /\[(\d+):(\d{2})\]/g;

function anchorSeconds(text: string): number[] {
  return [...text.matchAll(ANCHOR_RE)].map((m) => Number(m[1]) * 60 + Number(m[2]));
}

function chunkSeconds(ts: string | null): number | null {
  const m = /^\[?(\d+):(\d{2})\]?$/.exec((ts ?? "").trim());
  return m ? Number(m[1]) * 60 + Number(m[2]) : null;
}

/* Resolves a `[mm:ss]` anchor the model itself cited to the chunk it refers
   to, preferring an exact timestamp hit and preferring a chunk that actually
   carries a frame (at one instant the transcript and visual streams both
   have a chunk; only the visual one has an image). Falls back to the nearest
   chunk within one window, and gives up beyond that rather than reaching for
   an arbitrarily distant frame. */
function chunkForAnchor(seconds: number, chunks: CkoDigestChunk[]): CkoDigestChunk | undefined {
  let best: { dist: number; hasFrame: boolean; chunk: CkoDigestChunk } | undefined;
  for (const c of chunks) {
    const s = chunkSeconds(c.timestamp);
    if (s === null) continue;
    const dist = Math.abs(s - seconds);
    if (dist > DIGEST_WINDOW_SEC) continue;
    const hasFrame = !!c.frame_path;
    if (
      !best ||
      dist < best.dist ||
      // same instant: prefer the chunk that carries the frame
      (dist === best.dist && hasFrame && !best.hasFrame)
    ) {
      best = { dist, hasFrame, chunk: c };
    }
  }
  return best?.chunk;
}

const MATCHABLE_TYPES = new Set<Block["type"]>([
  "heading1",
  "heading2",
  "heading3",
  "paragraph",
  "bullet",
  "numbered",
  "todo",
  "quote",
  "callout",
  "code",
]);

export async function embedFramesAndProvenance(sourceId: string, blocks: Block[]): Promise<Block[]> {
  const digest = await ckoDigest(sourceId);
  const chunks = digest.chunks;
  const out: Block[] = [];

  // One frame per image per note: the model cites the same instant from several
  // bullets, and repeating an identical screenshot down the page is noise.
  const usedFrames = new Set<string>();

  for (const block of blocks) {
    if (!MATCHABLE_TYPES.has(block.type) || !block.text.trim()) {
      out.push(block);
      continue;
    }

    // Strong evidence first: the text literally occurs in a chunk.
    const literal = provenanceFor(sourceId, [block.text], chunks);
    // Otherwise fall back to the anchor the model itself cited (ADR-17's
    // timestamp rule). Attribution by self-citation is weaker evidence than a
    // literal quote, so `verbatim` stays false -- it remains the sole
    // discriminator for §4.3 write-back (I-NC6), which this must not widen.
    const anchored = literal.verbatim
      ? undefined
      : anchorSeconds(block.text)
          .map((s) => chunkForAnchor(s, chunks))
          .find((c): c is CkoDigestChunk => !!c);

    const chunk = literal.verbatim
      ? chunks.find((c) => c.chunk_index === literal.chunkIndex)
      : anchored;

    out.push({
      ...block,
      sourceId,
      contentType: chunk?.content_type ?? literal.contentType,
      chunkIndex: chunk?.chunk_index ?? literal.chunkIndex,
      verbatim: literal.verbatim,
    });

    const framePath = chunk?.frame_path ?? undefined;
    if (framePath && !usedFrames.has(framePath)) {
      usedFrames.add(framePath);
      out.push({
        id: uuid(),
        type: "frame",
        text: chunk?.timestamp ?? "", // the locator anchor
        framePath,
        sourceId,
        contentType: chunk?.content_type,
        chunkIndex: chunk?.chunk_index,
        verbatim: literal.verbatim,
      });
    }
  }

  return out;
}
