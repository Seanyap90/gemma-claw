import { describe, expect, it } from "vitest";
import type { Block } from "../types";
import { applyProvenance, extractProvenance, stableKeyFor } from "./blockProvenance";

function blocks(): Block[] {
  return [
    { id: "1", type: "heading1", text: "Overview" },
    { id: "2", type: "paragraph", text: "First point." },
    { id: "3", type: "paragraph", text: "Second point.", sourceId: "src1", contentType: "transcript", chunkIndex: 4, verbatim: true },
    { id: "4", type: "heading2", text: "Details" },
    { id: "5", type: "paragraph", text: "Third point." },
  ];
}

describe("stableKeyFor", () => {
  it("keys by nearest heading text + ordinal since that heading", () => {
    const bs = blocks();
    expect(stableKeyFor(bs, 1)).toBe("Overview#0");
    expect(stableKeyFor(bs, 2)).toBe("Overview#1");
    expect(stableKeyFor(bs, 4)).toBe("Details#0");
  });

  it("is stable across recomputation on structurally-equal blocks with different ids", () => {
    const a = blocks();
    const b = blocks().map((x, i) => ({ ...x, id: `fresh-${i}` }));
    for (let i = 0; i < a.length; i++) {
      expect(stableKeyFor(a, i)).toBe(stableKeyFor(b, i));
    }
  });
});

describe("extractProvenance / applyProvenance round trip", () => {
  it("extracts only blocks carrying provenance, keyed positionally", () => {
    const map = extractProvenance(blocks());
    expect(Object.keys(map)).toEqual(["Overview#1"]);
    expect(map["Overview#1"]).toEqual({
      sourceId: "src1",
      contentType: "transcript",
      chunkIndex: 4,
      verbatim: true,
    });
  });

  it("re-attaches provenance onto freshly-parsed blocks (fresh ids) by recomputed position", () => {
    const original = blocks();
    const map = extractProvenance(original);

    // Simulate a fresh markdown parse: same structure, brand-new ids, no
    // provenance fields (I-NC19: ids are regenerated on every parse).
    const fresh: Block[] = original.map((b, i) => ({
      id: `parsed-${i}`,
      type: b.type,
      text: b.text,
    }));

    const restored = applyProvenance(fresh, map);
    expect(restored[2]).toMatchObject({
      sourceId: "src1",
      contentType: "transcript",
      chunkIndex: 4,
      verbatim: true,
    });
    // untouched blocks are unaffected
    expect(restored[1].sourceId).toBeUndefined();
    expect(restored[0].id).toBe("parsed-0"); // ids are never overwritten
  });

  it("round-trips end to end: extract then apply reproduces the original provenance", () => {
    const original = blocks();
    const map = extractProvenance(original);
    const fresh = original.map((b, i) => ({ id: `x${i}`, type: b.type, text: b.text }));
    const restored = applyProvenance(fresh, map);
    for (let i = 0; i < original.length; i++) {
      expect(restored[i].sourceId).toBe(original[i].sourceId);
      expect(restored[i].chunkIndex).toBe(original[i].chunkIndex);
      expect(restored[i].verbatim).toBe(original[i].verbatim);
    }
  });
});
