import { describe, expect, it } from "vitest";
import type { CkoSource } from "./client";
import { sourceStampFrom } from "./client";

/* The wire shape verified live against the real stack: GET /source/{sid} on a
   59-source corpus returns `etag` plus an `etag_parts` object with exactly
   these four snake_case keys. */
const source = (over: Partial<CkoSource> = {}): CkoSource => ({
  source_id: "2NzYX8_lX_0",
  manifest: {} as CkoSource["manifest"],
  corrections: { count: 0, active: 0, proposed: 0 },
  visual_status: "complete",
  etag: '"4e7abe84cc36abb795d00afb6651a7d2cf5636d86bbca3da29bb1934e19d62eb"',
  etag_parts: {
    manifest_digest: "03da50ae",
    corrections_digest: "e3b0c442",
    sidecar_digest: "e3b0c442",
    generation: 2,
  },
  ...over,
});

describe("sourceStampFrom", () => {
  it("maps the wire shape to the stored shape", () => {
    expect(sourceStampFrom(source())).toEqual({
      sourceStamp:
        '"4e7abe84cc36abb795d00afb6651a7d2cf5636d86bbca3da29bb1934e19d62eb"',
      sourceStampParts: {
        manifestDigest: "03da50ae",
        correctionsDigest: "e3b0c442",
        sidecarDigest: "e3b0c442",
        generation: 2,
      },
    });
  });

  it("preserves generation 0, which is a real unindexed state", () => {
    const s = sourceStampFrom(
      source({ etag_parts: { ...source().etag_parts!, generation: 0 } }),
    );
    expect(s?.sourceStampParts.generation).toBe(0);
  });

  it("returns undefined when the server sent no parts", () => {
    // An older media-worker. A stamp with no parts is one P3-4 cannot
    // classify, which is the whole reason the parts exist -- absent
    // ("unknown", never stale) beats present-but-uninterpretable.
    expect(sourceStampFrom(source({ etag_parts: undefined }))).toBeUndefined();
  });

  it("returns undefined when the server sent no etag", () => {
    expect(sourceStampFrom(source({ etag: undefined }))).toBeUndefined();
  });

  it("spreads to nothing, so an unstamped note has no stamp keys at all", () => {
    // `...undefined` is legal and contributes no keys. This is what keeps
    // absence absent rather than materialising `sourceStamp: undefined`, which
    // artifacts.py would store and export differently.
    const note = { id: "n1", ...sourceStampFrom(source({ etag: undefined })) };
    expect(note).not.toHaveProperty("sourceStamp");
    expect(Object.keys(note)).toEqual(["id"]);
  });
});
