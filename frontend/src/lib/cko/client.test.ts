import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ckoDigest,
  ckoFrameObjectUrl,
  ckoGetJob,
  ckoGetSource,
  ckoGetSources,
  ckoIngest,
  ckoIngestUpload,
  CkoError,
} from "./client";
import { clearCkoConfig, saveCkoConfig } from "./config";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

/* Tests run in the node environment, which has no localStorage — stub the
   methods config.ts uses (same pattern as lib/noteOrder.test.ts). */
const store = new Map<string, string>();
const localStorageStub = {
  getItem: (k: string) => store.get(k) ?? null,
  setItem: (k: string, v: string) => void store.set(k, v),
  removeItem: (k: string) => void store.delete(k),
};

beforeEach(() => {
  store.clear();
  vi.stubGlobal("localStorage", localStorageStub);
});

afterEach(() => {
  clearCkoConfig();
  vi.unstubAllGlobals();
});

describe("ckoFetch (via the exported client functions)", () => {
  /* The phone case: a browser on an origin that has never opened Settings has
     empty localStorage, and used to be refused before any request was made.
     It must now go straight through the same-origin proxy, which supplies the
     key -- no base URL, no key, no CORS preflight. */
  it("falls back to the same-origin /cko proxy when nothing is saved", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ sources: [] }));
    vi.stubGlobal("fetch", fetchMock);

    await ckoGetSources();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/sources");
  });

  /* The laptop case: any browser that ran "Save & connect" before the /cko
     proxy existed has "http://localhost:9000" saved -- it was mandatory back
     then, since nothing worked without it. That literal is now strictly worse
     than the proxy default (it 404s/CORS-fails from anywhere but the host
     machine), so it must not silently keep overriding the fix on every
     request from an already-configured browser. */
  it("migrates away from the pre-proxy debug-port default on load", async () => {
    saveCkoConfig({ baseUrl: "http://localhost:9000", apiKey: "stale-key" });
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ sources: [] }));
    vi.stubGlobal("fetch", fetchMock);

    await ckoGetSources();

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/cko/sources");
    // The paired key is cleared too: the proxy attaches its own server-side,
    // so a stale browser-held key left behind serves no purpose.
    expect((init.headers as Record<string, string>)["X-API-Key"]).toBe("");
    expect(localStorage.getItem("knowledgeos.ckoBaseUrl")).toBeNull();
    expect(localStorage.getItem("knowledgeos.ckoApiKey")).toBeNull();
  });

  it("leaves a deliberately customized base URL alone", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ sources: [] }));
    vi.stubGlobal("fetch", fetchMock);

    await ckoGetSources();

    expect(fetchMock.mock.calls[0][0]).toBe("http://media-worker.local:9000/sources");
  });

  it("still attempts the request with a blank saved key (P2-5 follow-up: MEDIA_WORKER_REQUIRE_AUTH=0 support) once Settings has been saved once", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "" });
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ sources: [] }));
    vi.stubGlobal("fetch", fetchMock);

    await ckoGetSources();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0];
    expect((init.headers as Record<string, string>)["X-API-Key"]).toBe("");
  });

  it("sends X-API-Key and the configured base URL on every call", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "secret-key" });
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ sources: [] }));
    vi.stubGlobal("fetch", fetchMock);

    await ckoGetSources();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://media-worker.local:9000/sources");
    expect((init.headers as Record<string, string>)["X-API-Key"]).toBe("secret-key");
  });

  it("strips a trailing slash from a saved base URL", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000/", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ sources: [] }));
    vi.stubGlobal("fetch", fetchMock);
    await ckoGetSources();
    expect(fetchMock.mock.calls[0][0]).toBe("http://media-worker.local:9000/sources");
  });

  it("surfaces the server's error message on a non-2xx response", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "bad-key" });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ error: "unauthorized" }, 401)));
    await expect(ckoGetSources()).rejects.toMatchObject({
      name: "CkoError",
      status: 401,
      message: "unauthorized",
    });
  });

  it("wraps a network failure in a CkoError naming the base URL", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("network down")));
    await expect(ckoGetSources()).rejects.toThrow(/media-worker\.local:9000/);
  });

  it("ckoIngest posts url/visual/force and returns the job", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ job_id: "j1", source_id: "abc123XYZ_-", state: "queued" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const job = await ckoIngest("https://youtu.be/abc123XYZ_-");

    expect(job).toEqual({ job_id: "j1", source_id: "abc123XYZ_-", state: "queued" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://media-worker.local:9000/ingest");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      url: "https://youtu.be/abc123XYZ_-",
      visual: true,
      force: false,
    });
  });

  it("IV2-2-4: ckoIngest omits source_type when not given (byte-identical to the pre-IV2-2-4 body)", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ job_id: "j1", source_id: "abc123XYZ_-", state: "queued" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await ckoIngest("https://youtu.be/abc123XYZ_-", { visual: true });

    const [, init] = fetchMock.mock.calls[0];
    const body = JSON.parse(init.body as string);
    expect(Object.keys(body).sort()).toEqual(["force", "url", "visual"]);
  });

  it("IV2-2-4: ckoIngest includes source_type when given", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ job_id: "j1", source_id: "art-abc123", state: "queued" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await ckoIngest("https://example.com/some-article", { visual: false, sourceType: "article" });

    const [, init] = fetchMock.mock.calls[0];
    expect(JSON.parse(init.body as string)).toEqual({
      url: "https://example.com/some-article",
      visual: false,
      force: false,
      source_type: "article",
    });
  });

  it("IV2-3-3: ckoIngestUpload posts a multipart body with the upload/source_type fields", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ job_id: "j1", source_id: "pdfb-abc123", state: "queued" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = new Blob(["%PDF-1.4 fake"], { type: "application/pdf" });
    const job = await ckoIngestUpload(file, "report.pdf");

    expect(job).toEqual({ job_id: "j1", source_id: "pdfb-abc123", state: "queued" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://media-worker.local:9000/ingest");
    expect(init.method).toBe("POST");
    expect(init.body).toBeInstanceOf(FormData);
    const form = init.body as FormData;
    expect(form.get("upload")).toBeInstanceOf(Blob);
    expect((form.get("upload") as File).name).toBe("report.pdf");
    expect(form.get("source_type")).toBe("pdf_born");
    expect(form.get("force")).toBeNull();
  });

  it("IV2-3-3: ckoIngestUpload includes force when requested", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ job_id: "j1", source_id: "pdfb-abc123", state: "queued" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await ckoIngestUpload(new Blob(["x"]), "report.pdf", { force: true });

    const [, init] = fetchMock.mock.calls[0];
    const form = init.body as FormData;
    expect(form.get("force")).toBe("true");
  });

  it("IV2-3-3: a FormData body gets no Content-Type header, letting fetch set its own multipart boundary", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ job_id: "j1", source_id: "pdfb-abc123", state: "queued" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await ckoIngestUpload(new Blob(["x"]), "report.pdf");

    const [, init] = fetchMock.mock.calls[0];
    const headers = init.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBeUndefined();
    expect(headers["X-API-Key"]).toBe("k");
  });

  it("ckoGetJob hits /jobs/{id}", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: "j1", state: "running" }));
    vi.stubGlobal("fetch", fetchMock);
    await ckoGetJob("j1");
    expect(fetchMock.mock.calls[0][0]).toBe("http://media-worker.local:9000/jobs/j1");
  });

  it("ckoGetSource hits /source/{sid}", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        source_id: "abc123XYZ_-",
        manifest: { source_id: "abc123XYZ_-", source_type: "youtube_video", title: "A video" },
        corrections: { count: 0, active: 0, proposed: 0 },
        visual_status: "complete",
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const source = await ckoGetSource("abc123XYZ_-");
    expect(fetchMock.mock.calls[0][0]).toBe("http://media-worker.local:9000/source/abc123XYZ_-");
    expect(source.visual_status).toBe("complete");
    expect(source.manifest.title).toBe("A video");
  });

  it("ckoDigest posts source_id and returns chunks", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ source_id: "abc123XYZ_-", chunks: [], n_chunks: 0 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    await ckoDigest("abc123XYZ_-");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://media-worker.local:9000/digest");
    expect(JSON.parse(init.body as string)).toEqual({ source_id: "abc123XYZ_-" });
  });

  it("CkoError is distinguishable from a generic Error", async () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ error: "boom" }, 500)));
    try {
      await ckoGetSources();
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(CkoError);
    }
  });

  describe("ckoFrameObjectUrl", () => {
    beforeEach(() => {
      vi.stubGlobal("URL", { ...URL, createObjectURL: vi.fn(() => "blob:fake") });
    });

    it("strips frame_path's own leading 'frames/' rather than doubling it (real shape: media-worker returns paths relative to the memory volume root, e.g. 'frames/sid/sid-visual-001.jpg')", async () => {
      saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
      const fetchMock = vi.fn().mockResolvedValue(new Response(new Blob(["x"])));
      vi.stubGlobal("fetch", fetchMock);

      await ckoFrameObjectUrl("frames/abc123XYZ_-/abc123XYZ_--visual-001.jpg");

      const [url] = fetchMock.mock.calls[0];
      expect(url).toBe("http://media-worker.local:9000/frames/abc123XYZ_-/abc123XYZ_--visual-001.jpg");
    });

    it("still works for a path with no 'frames/' prefix", async () => {
      saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
      const fetchMock = vi.fn().mockResolvedValue(new Response(new Blob(["x"])));
      vi.stubGlobal("fetch", fetchMock);

      await ckoFrameObjectUrl("abc123/frame_0007.jpg");

      const [url] = fetchMock.mock.calls[0];
      expect(url).toBe("http://media-worker.local:9000/frames/abc123/frame_0007.jpg");
    });
  });
});
