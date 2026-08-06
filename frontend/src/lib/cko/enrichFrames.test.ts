import { describe, expect, it, vi } from "vitest";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import type { Note } from "../types";
import { uuid, now } from "../ids";
import type { CkoDigest, CkoDigestChunk } from "./client";
import { ckoDigest } from "./client";
import { enrichCkoNotesWithFrames, resetCkoFrameEnrichment } from "./enrichFrames";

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

function ckoNote(over: Partial<Note> = {}): Note {
  return {
    id: uuid(),
    title: "A CKO video",
    sourceKind: "youtube",
    sourceText: "",
    sourceId: "src1",
    blocks: [{ id: "b1", type: "paragraph", text: "Water is the key reactant plants use." }],
    createdAt: now(),
    updatedAt: now(),
    lastOpenedAt: now(),
    ...over,
  };
}

describe("enrichCkoNotesWithFrames", () => {
  it("adds provenance and a frame block to an existing CKO note's body", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ frame_path: "src1/frame_0004.jpg" })],
    } satisfies CkoDigest);

    const repo = new Repo(memoryStore());
    const note = ckoNote();
    await repo.putNote(note);

    const result = await enrichCkoNotesWithFrames(repo);
    expect(result).toMatchObject({ total: 1, enriched: 1, skipped: 0, failed: [] });

    const [updated] = await repo.listNotes();
    expect(updated.blocks).toHaveLength(2);
    expect(updated.blocks[0].verbatim).toBe(true);
    expect(updated.blocks[1]).toMatchObject({ type: "frame", framePath: "src1/frame_0004.jpg" });
  });

  it("is idempotent -- a second run skips an already-enriched note without refetching", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ frame_path: "src1/frame_0004.jpg" })],
    } satisfies CkoDigest);

    const repo = new Repo(memoryStore());
    await repo.putNote(ckoNote());
    await enrichCkoNotesWithFrames(repo);

    mockCkoDigest.mockClear();
    const second = await enrichCkoNotesWithFrames(repo);
    expect(second).toMatchObject({ total: 1, enriched: 0, skipped: 1 });
    expect(mockCkoDigest).not.toHaveBeenCalled();
  });

  it("ignores non-CKO notes and notes with no body", async () => {
    const repo = new Repo(memoryStore());
    await repo.putNote(ckoNote({ sourceId: undefined, id: uuid() }));
    await repo.putNote(ckoNote({ blocks: [], id: uuid() }));

    const result = await enrichCkoNotesWithFrames(repo);
    expect(result).toMatchObject({ total: 0, enriched: 0, skipped: 0, failed: [] });
    expect(mockCkoDigest).not.toHaveBeenCalled();
  });

  it("records a per-note failure without aborting the rest", async () => {
    mockCkoDigest.mockRejectedValueOnce(new Error("source not found"));
    const repo = new Repo(memoryStore());
    const note = ckoNote();
    await repo.putNote(note);

    const result = await enrichCkoNotesWithFrames(repo);
    expect(result.failed).toEqual([{ noteId: note.id, sourceId: "src1", error: "source not found" }]);
    const [unchanged] = await repo.listNotes();
    expect(unchanged.blocks[0].verbatim).toBeUndefined(); // not partially mutated
  });
});

describe("resetCkoFrameEnrichment", () => {
  it("drops frame blocks and strips provenance so enrichCkoNotesWithFrames will reprocess the note", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ frame_path: "src1/frame_0004.jpg" })],
    } satisfies CkoDigest);

    const repo = new Repo(memoryStore());
    await repo.putNote(ckoNote());
    await enrichCkoNotesWithFrames(repo); // enrich once, so there's something to reset

    const reset = await resetCkoFrameEnrichment(repo);
    expect(reset).toMatchObject({ total: 1, reset: 1, unchanged: 0 });

    const [afterReset] = await repo.listNotes();
    expect(afterReset.blocks).toHaveLength(1); // the frame block is gone
    expect(afterReset.blocks[0]).toMatchObject({ type: "paragraph", text: "Water is the key reactant plants use." });
    expect(afterReset.blocks[0].verbatim).toBeUndefined();
    expect(afterReset.blocks[0].sourceId).toBeUndefined();

    // re-enrichment now actually re-fetches and reprocesses, rather than skipping.
    mockCkoDigest.mockClear();
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "src1",
      n_chunks: 1,
      chunks: [chunk({ frame_path: "src1/frame_0004.jpg" })],
    } satisfies CkoDigest);
    const reEnriched = await enrichCkoNotesWithFrames(repo);
    expect(reEnriched).toMatchObject({ enriched: 1, skipped: 0 });
    expect(mockCkoDigest).toHaveBeenCalledTimes(1);
  });

  it("leaves an unenriched note alone", async () => {
    const repo = new Repo(memoryStore());
    await repo.putNote(ckoNote());
    const result = await resetCkoFrameEnrichment(repo);
    expect(result).toMatchObject({ total: 1, reset: 0, unchanged: 1 });
  });
});
