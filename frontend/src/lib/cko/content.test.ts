import { describe, expect, it, vi } from "vitest";
import type { CkoDigest } from "./client";
import { ckoDigest } from "./client";
import { ckoDigestContent } from "./content";

vi.mock("./client", () => ({ ckoDigest: vi.fn() }));
const mockCkoDigest = vi.mocked(ckoDigest);

describe("ckoDigestContent (P2-3)", () => {
  it("returns the windowed render when present", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "abc",
      chunks: [],
      n_chunks: 0,
      windowed: "=== WHOLE-VIDEO DIGEST — 0 chunks ===",
    } satisfies CkoDigest);
    const content = await ckoDigestContent("abc");
    expect(content).toBe("=== WHOLE-VIDEO DIGEST — 0 chunks ===");
  });

  it("throws an explicit error when the digest has no windowed render, rather than falling back (I-NC8)", async () => {
    mockCkoDigest.mockResolvedValueOnce({
      source_id: "abc",
      chunks: [{ timestamp: "[00:00]", content_type: "transcript", text: "hi", frame_path: null, chunk_index: 0 }],
      n_chunks: 1,
    } satisfies CkoDigest);
    await expect(ckoDigestContent("abc")).rejects.toThrow(/windowed digest/i);
  });

  it("propagates a digest fetch failure (e.g. an unavailable source) as an explicit error", async () => {
    mockCkoDigest.mockRejectedValueOnce(new Error("source not found"));
    await expect(ckoDigestContent("gone")).rejects.toThrow("source not found");
  });
});
