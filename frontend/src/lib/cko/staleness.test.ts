import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import type { Note, SourceStampParts } from "../types";
import { classifyStaleness, sweepStaleness } from "./staleness";
import * as client from "./client";
import type { CkoEtagParts, CkoSourceSummary } from "./client";

function parts(over: Partial<SourceStampParts> = {}): SourceStampParts {
  return {
    manifestDigest: "m1",
    correctionsDigest: "c1",
    sidecarDigest: "s1",
    generation: 1,
    ...over,
  };
}

function ckoParts(over: Partial<CkoEtagParts> = {}): CkoEtagParts {
  return {
    manifest_digest: "m1",
    corrections_digest: "c1",
    sidecar_digest: "s1",
    generation: 1,
    ...over,
  };
}

describe("classifyStaleness", () => {
  it("no stamp at all -> unknown, never stale", () => {
    expect(classifyStaleness(undefined, undefined, '"etag-2"', ckoParts())).toBe("unknown");
  });

  it("stamp matches the current etag exactly -> fresh", () => {
    expect(classifyStaleness('"etag-1"', parts(), '"etag-1"', ckoParts())).toBe("fresh");
  });

  it("stamp differs and no parts on either side -> conservatively stale", () => {
    expect(classifyStaleness('"etag-1"', undefined, '"etag-2"', undefined)).toBe("stale");
  });

  it("only the generation counter differs -> generation-only, not stale", () => {
    const kind = classifyStaleness(
      '"etag-1"',
      parts({ generation: 1 }),
      '"etag-2"',
      ckoParts({ generation: 2 }),
    );
    expect(kind).toBe("generation-only");
  });

  it("correctionsDigest differs (AC-19's own example: a correction applied) -> stale", () => {
    const kind = classifyStaleness(
      '"etag-1"',
      parts({ correctionsDigest: "c1" }),
      '"etag-2"',
      ckoParts({ corrections_digest: "c2" }),
    );
    expect(kind).toBe("stale");
  });

  it("manifestDigest differs -> stale", () => {
    const kind = classifyStaleness(
      '"etag-1"',
      parts({ manifestDigest: "m1" }),
      '"etag-2"',
      ckoParts({ manifest_digest: "m2" }),
    );
    expect(kind).toBe("stale");
  });

  it("sidecarDigest differs -> stale", () => {
    const kind = classifyStaleness(
      '"etag-1"',
      parts({ sidecarDigest: "s1" }),
      '"etag-2"',
      ckoParts({ sidecar_digest: "s2" }),
    );
    expect(kind).toBe("stale");
  });
});

function makeNote(over: Partial<Note> = {}): Note {
  const now = Date.now();
  return {
    id: over.id ?? "note-1",
    title: "t",
    sourceKind: "youtube",
    sourceText: "",
    blocks: [],
    createdAt: now,
    updatedAt: now,
    lastOpenedAt: now,
    ...over,
  };
}

function summary(over: Partial<CkoSourceSummary> = {}): CkoSourceSummary {
  return {
    source_id: "src-1",
    etag: '"etag-1"',
    visual_status: "complete",
    chunk_counts: { total: 1 },
    ingest_timestamp: "2026-08-01T00:00:00Z",
    ...over,
  };
}

describe("sweepStaleness", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.restoreAllMocks());

  it("issues exactly one request (GET /sources) and no /digest call (AC-20)", async () => {
    const sourcesSpy = vi.spyOn(client, "ckoGetSources").mockResolvedValue([]);
    const digestSpy = vi.spyOn(client, "ckoDigest");
    const repo = new Repo(memoryStore());

    await sweepStaleness(repo);

    expect(sourcesSpy).toHaveBeenCalledTimes(1);
    expect(digestSpy).not.toHaveBeenCalled();
  });

  it("skips notes with no sourceId entirely -- never stale, never in the queue", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([]);
    const repo = new Repo(memoryStore());
    await repo.putNote(makeNote({ id: "n1", sourceKind: "blank" })); // no sourceId

    const result = await sweepStaleness(repo);
    expect(result).toEqual([]);
  });

  it("a note whose source no longer appears in /sources is not reported stale", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([]);
    const repo = new Repo(memoryStore());
    await repo.putNote(makeNote({ id: "n1", sourceId: "gone", sourceStamp: '"old"' }));

    const result = await sweepStaleness(repo);
    expect(result).toEqual([]);
  });

  it("reports a note whose stamp no longer matches its source's current etag", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ etag: '"etag-2"' })]);
    const repo = new Repo(memoryStore());
    const note = makeNote({ id: "n1", sourceId: "src-1", sourceStamp: '"etag-1"' });
    await repo.putNote(note);

    const result = await sweepStaleness(repo);
    expect(result).toHaveLength(1);
    expect(result[0]).toMatchObject({ kind: "stale", currentEtag: '"etag-2"' });
    expect(result[0].note.id).toBe("n1");
  });

  it("does not report a fresh note", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ etag: '"etag-1"' })]);
    const repo = new Repo(memoryStore());
    await repo.putNote(makeNote({ id: "n1", sourceId: "src-1", sourceStamp: '"etag-1"' }));

    expect(await sweepStaleness(repo)).toEqual([]);
  });

  it("does not report a note with no stamp at all (unknown, not stale)", async () => {
    vi.spyOn(client, "ckoGetSources").mockResolvedValue([summary({ etag: '"etag-1"' })]);
    const repo = new Repo(memoryStore());
    await repo.putNote(makeNote({ id: "n1", sourceId: "src-1" })); // no sourceStamp

    expect(await sweepStaleness(repo)).toEqual([]);
  });
});
