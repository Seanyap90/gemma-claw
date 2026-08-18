import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ingestCkoSource, ingestCkoUpload } from "./ingest";
import { clearCkoConfig, saveCkoConfig } from "./config";

/* Tests run in the node environment, which has no localStorage — stub the
   methods config.ts uses (same pattern as lib/noteOrder.test.ts, job.test.ts). */
const store = new Map<string, string>();
const localStorageStub = {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
};

beforeEach(() => {
  store.clear();
  vi.stubGlobal("localStorage", localStorageStub);
  saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
});

afterEach(() => {
  clearCkoConfig();
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

/* Wires up the three-call sequence ingestCkoSource always makes: POST
   /ingest -> (poll) GET /jobs/{id}, terminal immediately -> GET
   /source/{sid}. Each test supplies only the manifest/visual_status the
   final GET returns. */
function stubIngestSequence(opts: {
  sourceId: string;
  title: string;
  sourceType: string;
  manifestExtra?: Record<string, unknown>;
  visualStatus: "complete" | "partial" | "absent" | "unknown";
}) {
  const fetchMock = vi.fn().mockImplementation((url: string) => {
    if (url.endsWith("/ingest")) {
      return Promise.resolve(
        jsonResponse({ job_id: "j1", source_id: opts.sourceId, state: "queued" }),
      );
    }
    if (url.includes("/jobs/")) {
      return Promise.resolve(
        jsonResponse({
          job_id: "j1",
          source_id: opts.sourceId,
          state: "succeeded",
          stage: null,
          stages: [],
          error: null,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }),
      );
    }
    if (url.includes("/source/")) {
      return Promise.resolve(
        jsonResponse({
          source_id: opts.sourceId,
          manifest: {
            source_id: opts.sourceId,
            source_type: opts.sourceType,
            title: opts.title,
            ...opts.manifestExtra,
          },
          corrections: { count: 0, active: 0, proposed: 0 },
          visual_status: opts.visualStatus,
        }),
      );
    }
    throw new Error(`unexpected fetch: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("ingestCkoSource", () => {
  it("defaults to youtube_video behavior when sourceType is omitted (byte-identical to pre-IV2-2-4)", async () => {
    const fetchMock = stubIngestSequence({
      sourceId: "abc123XYZ_-",
      title: "A Video",
      sourceType: "youtube_video",
      visualStatus: "complete",
    });

    const result = await ingestCkoSource("https://youtu.be/abc123XYZ_-");

    const ingestCall = fetchMock.mock.calls.find((c: unknown[]) => (c[0] as string).endsWith("/ingest"))!;
    const body = JSON.parse(ingestCall[1].body as string);
    expect(body.visual).toBe(true);
    expect(body.source_type).toBeUndefined();
    expect(result).toEqual({
      sourceId: "abc123XYZ_-",
      title: "A Video",
      visualStatus: "complete",
      degraded: false,
    });
  });

  it("sends visual:false and source_type for a non-video source", async () => {
    const fetchMock = stubIngestSequence({
      sourceId: "art-abc123",
      title: "An Article",
      sourceType: "article",
      visualStatus: "unknown",
    });

    await ingestCkoSource(
      "https://example.com/x",
      undefined,
      undefined,
      "article",
    );

    const ingestCall = fetchMock.mock.calls.find((c: unknown[]) => (c[0] as string).endsWith("/ingest"))!;
    const body = JSON.parse(ingestCall[1].body as string);
    expect(body.visual).toBe(false);
    expect(body.source_type).toBe("article");
  });

  it("IV2-2-4: an article's visual_status='unknown' is NOT reported as degraded (unlike a video)", async () => {
    stubIngestSequence({
      sourceId: "art-abc123",
      title: "An Article",
      sourceType: "article",
      visualStatus: "unknown",
    });

    const result = await ingestCkoSource(
      "https://example.com/x",
      undefined,
      undefined,
      "article",
    );

    expect(result.visualStatus).toBe("unknown");
    expect(result.degraded).toBe(false);
  });

  it("a video's visual_status='unknown' IS reported as degraded", async () => {
    stubIngestSequence({
      sourceId: "abc123XYZ_-",
      title: "A Video",
      sourceType: "youtube_video",
      visualStatus: "unknown",
    });

    const result = await ingestCkoSource("https://youtu.be/abc123XYZ_-");

    expect(result.degraded).toBe(true);
  });

  it("a video's visual_status='absent' IS reported as degraded", async () => {
    stubIngestSequence({
      sourceId: "abc123XYZ_-",
      title: "A Video",
      sourceType: "youtube_video",
      visualStatus: "absent",
    });

    const result = await ingestCkoSource("https://youtu.be/abc123XYZ_-");

    expect(result.degraded).toBe(true);
  });

  it("an article's visual_status='absent' is also NOT degraded (no visual concept applies)", async () => {
    stubIngestSequence({
      sourceId: "art-abc123",
      title: "An Article",
      sourceType: "article",
      visualStatus: "absent",
    });

    const result = await ingestCkoSource(
      "https://example.com/x",
      undefined,
      undefined,
      "article",
    );

    expect(result.degraded).toBe(false);
  });

  it("explicit source_type='youtube_video' behaves the same as omitting it", async () => {
    const fetchMock = stubIngestSequence({
      sourceId: "abc123XYZ_-",
      title: "A Video",
      sourceType: "youtube_video",
      visualStatus: "complete",
    });

    await ingestCkoSource(
      "https://youtu.be/abc123XYZ_-",
      undefined,
      undefined,
      "youtube_video",
    );

    const ingestCall = fetchMock.mock.calls.find((c: unknown[]) => (c[0] as string).endsWith("/ingest"))!;
    const body = JSON.parse(ingestCall[1].body as string);
    expect(body.visual).toBe(true);
  });

  it("throws on a failed job with the server's error message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url.endsWith("/ingest")) {
          return Promise.resolve(
            jsonResponse({ job_id: "j1", source_id: "art-abc123", state: "queued" }),
          );
        }
        return Promise.resolve(
          jsonResponse({
            job_id: "j1",
            source_id: "art-abc123",
            state: "failed",
            stage: null,
            stages: [],
            error: "fetch failed: 404",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }),
        );
      }),
    );

    await expect(
      ingestCkoSource("https://example.com/x", undefined, undefined, "article"),
    ).rejects.toThrow("fetch failed: 404");
  });
});

describe("ingestCkoUpload", () => {
  it("IV2-3-3: uploads a file and returns the source, never reporting degraded", async () => {
    stubIngestSequence({
      sourceId: "pdfb-abc123",
      title: "A Report",
      sourceType: "pdf_born",
      visualStatus: "unknown",
    });

    const result = await ingestCkoUpload(new Blob(["%PDF-1.4"]), "report.pdf");

    expect(result).toEqual({
      sourceId: "pdfb-abc123",
      title: "A Report",
      visualStatus: "unknown",
      degraded: false,
    });
  });

  it("IV2-3-3: sends the upload as multipart form data with source_type=pdf_born by default", async () => {
    const fetchMock = stubIngestSequence({
      sourceId: "pdfb-abc123",
      title: "A Report",
      sourceType: "pdf_born",
      visualStatus: "unknown",
    });

    await ingestCkoUpload(new Blob(["%PDF-1.4"]), "report.pdf");

    const ingestCall = fetchMock.mock.calls.find((c: unknown[]) => (c[0] as string).endsWith("/ingest"))!;
    const form = ingestCall[1].body as FormData;
    expect(form.get("source_type")).toBe("pdf_born");
    expect((form.get("upload") as File).name).toBe("report.pdf");
  });

  it("IV2-3-3: throws on a failed job with the server's error message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url.endsWith("/ingest")) {
          return Promise.resolve(
            jsonResponse({ job_id: "j1", source_id: "pdfb-abc123", state: "queued" }),
          );
        }
        return Promise.resolve(
          jsonResponse({
            job_id: "j1",
            source_id: "pdfb-abc123",
            state: "failed",
            stage: null,
            stages: [],
            error: "fatal_content=empty_text_layer: average 12.0 chars/page",
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          }),
        );
      }),
    );

    await expect(
      ingestCkoUpload(new Blob(["x"]), "report.pdf"),
    ).rejects.toThrow("fatal_content=empty_text_layer");
  });
});
