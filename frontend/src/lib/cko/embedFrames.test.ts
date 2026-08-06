import { describe, expect, it, vi } from "vitest";
import type { CkoDigest, CkoDigestChunk } from "./client";
import { ckoDigest } from "./client";
import { embedFramesAndProvenance } from "./embedFrames";
import type { Block } from "../types";

vi.mock("./client", () => ({ ckoDigest: vi.fn() }));
const mockCkoDigest = vi.mocked(ckoDigest);

function chunk(over: Partial<CkoDigestChunk> = {}): CkoDigestChunk {
  return {
    timestamp: "[02:00]",
    content_type: "transcript",
    text: "Water is the key reactant plants use.",
    frame_path: null,
    chunk_index: 4,
    ...over,
  };
}

describe("embedFramesAndProvenance (P2-5)", () => {
  it("annotates a verbatim-matched block and inserts a frame block right after it, captioned with the locator", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ frame_path: "src1/frame_0004.jpg" })],
    } satisfies CkoDigest);

    const blocks: Block[] = [
      { id: "1", type: "heading1", text: "Overview" },
      { id: "2", type: "paragraph", text: "Water is the key reactant plants use." },
      { id: "3", type: "paragraph", text: "An unrelated closing paragraph." },
    ];
    const out = await embedFramesAndProvenance("src1", blocks);

    expect(out).toHaveLength(4); // one frame block inserted
    expect(out[1]).toMatchObject({
      type: "paragraph",
      sourceId: "src1",
      contentType: "transcript",
      chunkIndex: 4,
      verbatim: true,
    });
    expect(out[2]).toMatchObject({
      type: "frame",
      framePath: "src1/frame_0004.jpg",
      text: "[02:00]", // the locator anchor
      sourceId: "src1",
      chunkIndex: 4,
      verbatim: true,
    });
    expect(out[3]).toMatchObject({ type: "paragraph", text: "An unrelated closing paragraph." });
  });

  it("annotates a matched block but inserts no frame when the chunk has no frame_path", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ frame_path: null })],
    } satisfies CkoDigest);

    const blocks: Block[] = [
      { id: "1", type: "paragraph", text: "Water is the key reactant plants use." },
    ];
    const out = await embedFramesAndProvenance("src1", blocks);
    expect(out).toHaveLength(1);
    expect(out[0].verbatim).toBe(true);
    expect(out[0].type).toBe("paragraph");
  });

  it("leaves non-matching blocks verbatim:false with no chunk key, and no frame", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ text: "Something else entirely unrelated." })],
    } satisfies CkoDigest);

    const blocks: Block[] = [{ id: "1", type: "paragraph", text: "Water is the key reactant." }];
    const out = await embedFramesAndProvenance("src1", blocks);
    expect(out).toHaveLength(1);
    expect(out[0].verbatim).toBe(false);
    expect(out[0].chunkIndex).toBeUndefined();
  });

  it("skips non-matchable block types (math/table/divider/frame) without matching them", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ text: "x = 1" })],
    } satisfies CkoDigest);

    const blocks: Block[] = [{ id: "1", type: "math", text: "x = 1" }];
    const out = await embedFramesAndProvenance("src1", blocks);
    expect(out).toEqual(blocks); // untouched
  });

  it("attributes a paraphrased block by the [mm:ss] anchor it cites, with verbatim:false (ADR-17)", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 2,
      chunks: [
        chunk({ chunk_index: 0, timestamp: "[02:00]", content_type: "transcript", frame_path: null }),
        chunk({
          chunk_index: 1,
          timestamp: "[02:00]",
          content_type: "visual",
          text: "Slide showing the ingress diagram.",
          frame_path: "src1/frame_0001.jpg",
        }),
      ],
    } satisfies CkoDigest);

    const blocks: Block[] = [
      { id: "1", type: "bullet", text: "Traffic enters through the controller [02:00]." },
    ];
    const out = await embedFramesAndProvenance("src1", blocks);

    expect(out).toHaveLength(2);
    // self-citation is NOT a quotation: verbatim stays false so write-back stays gated
    expect(out[0]).toMatchObject({ type: "bullet", verbatim: false, chunkIndex: 1 });
    // at the same instant, the chunk carrying the frame wins over the transcript one
    expect(out[1]).toMatchObject({ type: "frame", framePath: "src1/frame_0001.jpg", verbatim: false });
  });

  it("does not repeat the same frame when several blocks cite the same instant", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ chunk_index: 1, timestamp: "[02:00]", frame_path: "src1/frame_0001.jpg" })],
    } satisfies CkoDigest);

    const blocks: Block[] = [
      { id: "1", type: "bullet", text: "First point [02:00]." },
      { id: "2", type: "bullet", text: "Second point, same moment [02:00]." },
    ];
    const out = await embedFramesAndProvenance("src1", blocks);
    expect(out.filter((b) => b.type === "frame")).toHaveLength(1);
  });

  it("ignores an anchor further than one digest window from any chunk", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ chunk_index: 1, timestamp: "[02:00]", frame_path: "src1/frame_0001.jpg" })],
    } satisfies CkoDigest);

    const blocks: Block[] = [{ id: "1", type: "bullet", text: "Much later claim [40:00]." }];
    const out = await embedFramesAndProvenance("src1", blocks);
    expect(out).toHaveLength(1); // no frame reached for
    expect(out[0].chunkIndex).toBeUndefined();
  });

  it("matches code blocks -- the corpus's actual source of verbatim overlap (exact commands, not prose)", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [
        chunk({
          text: "Use the command: etcdctl --data-dir <data-dir-location> snapshot restore snapshot.db to restore.",
          frame_path: "src1/frame_0004.jpg",
        }),
      ],
    } satisfies CkoDigest);

    const blocks: Block[] = [
      {
        id: "1",
        type: "code",
        text: "etcdctl --data-dir <data-dir-location> snapshot restore snapshot.db",
        language: "bash",
      },
    ];
    const out = await embedFramesAndProvenance("src1", blocks);
    expect(out).toHaveLength(2);
    expect(out[0]).toMatchObject({ type: "code", verbatim: true, chunkIndex: 4 });
    expect(out[1]).toMatchObject({ type: "frame", framePath: "src1/frame_0004.jpg" });
  });
});
