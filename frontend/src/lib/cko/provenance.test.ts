import { describe, expect, it } from "vitest";
import type { CkoDigestChunk } from "./client";
import { provenanceFor } from "./provenance";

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
