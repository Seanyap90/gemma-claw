/* Async, CKO-aware content resolver (P2-3, NITRO-CKO-BACKLOG.md). A CKO-backed
   note carries no cached source text (I-NC7) -- its body is grounded, fresh at
   generation time, on /digest's windowed render (I-NC4/I-NC5, ported to
   media-worker in P2-1). There is no fallback to a previously generated
   summary: an unavailable source, or one whose deployment hasn't enabled
   windowing, is an explicit error (I-NC8), never a silent empty note. */

import { ckoDigest } from "./client";

export async function ckoDigestContent(sourceId: string): Promise<string> {
  const digest = await ckoDigest(sourceId);
  if (!digest.windowed) {
    throw new Error(
      "This knowledge source has no windowed digest to generate from " +
        "(I-NC4: timeline windowing is mandatory for note generation).",
    );
  }
  return digest.windowed;
}
