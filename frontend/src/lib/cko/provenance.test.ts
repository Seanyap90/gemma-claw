import { describe, expect, it, vi } from "vitest";
import type { CkoDigest, CkoDigestChunk } from "./client";
import { ckoDigest } from "./client";
import { provenanceFor, provenanceForCards } from "./provenance";

vi.mock("./client", () => ({ ckoDigest: vi.fn() }));
const mockCkoDigest = vi.mocked(ckoDigest);

function chunk(over: Partial<CkoDigestChunk> = {}): CkoDigestChunk {
  return {
    timestamp: "[01:00]",
    content_type: "transcript",
    text: "Plants convert light and water into energy through photosynthesis.",
    frame_path: null,
    chunk_index: 3,
    ...over,
  };
}

describe("provenanceFor", () => {
  it("returns the matching chunk's triple + framePath and verbatim:true on a literal match", () => {
    const chunks = [chunk({ frame_path: "abc/frame_0003.jpg" })];
    const p = provenanceFor("src1", ["Plants convert light and water into energy"], chunks);
    expect(p).toEqual({
      sourceId: "src1",
      contentType: "transcript",
      chunkIndex: 3,
      framePath: "abc/frame_0003.jpg",
      verbatim: true,
    });
  });

  it("matches case- and whitespace-insensitively", () => {
    const chunks = [chunk({ text: "Plants  CONVERT\nlight  and water into energy." })];
    const p = provenanceFor("src1", ["convert light and water"], chunks);
    expect(p.verbatim).toBe(true);
    expect(p.chunkIndex).toBe(3);
  });

  it("returns verbatim:false with no chunk key when nothing matches (synthesized prose)", () => {
    const chunks = [chunk()];
    const p = provenanceFor("src1", ["This sentence appears nowhere in the source"], chunks);
    expect(p).toEqual({ sourceId: "src1", verbatim: false });
  });

  it("checks texts in the given priority order, preferring an earlier match", () => {
    const chunks = [
      chunk({ chunk_index: 0, text: "front text here" }),
      chunk({ chunk_index: 1, text: "back text here" }),
    ];
    const p = provenanceFor("src1", ["back text here", "front text here"], chunks);
    expect(p.chunkIndex).toBe(1); // "back" was checked first and matched
  });
});

describe("provenanceForCards", () => {
  it("fetches the source's raw chunks once and computes provenance per card", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ text: "Water is a reactant in photosynthesis." })],
    } satisfies CkoDigest);

    const cards = [{ front: "What is a reactant?", back: "Water" }];
    const [p] = await provenanceForCards("src1", cards);
    // "Water" is short enough to match the chunk verbatim -- a known, honest
    // limitation of unbounded substring matching, exercised deliberately here.
    expect(p.verbatim).toBe(true);
    expect(mockCkoDigest).toHaveBeenCalledWith("src1");
  });

  it("propagates a digest-fetch failure to the caller", async () => {
    mockCkoDigest.mockRejectedValueOnce(new Error("source not found"));
    await expect(provenanceForCards("gone", [{ front: "f", back: "b" }])).rejects.toThrow(
      "source not found",
    );
  });
});
