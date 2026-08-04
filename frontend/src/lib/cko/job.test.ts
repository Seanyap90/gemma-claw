import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CkoJob } from "./client";
import { ckoStageToJobStage, ckoStateToJobStatus, pollCkoJob } from "./job";
import { clearCkoConfig, saveCkoConfig } from "./config";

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

function job(patch: Partial<CkoJob>): CkoJob {
  return {
    job_id: "j1",
    source_id: "abc123XYZ_-",
    state: "running",
    stage: null,
    stages: [],
    error: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...patch,
  };
}

afterEach(() => {
  clearCkoConfig();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("ckoStageToJobStage", () => {
  it("maps the transcript stage onto the existing 'transcribe' vocabulary", () => {
    expect(ckoStageToJobStage("transcript")).toBe("transcribe");
  });
  it("maps every other server stage (and null) onto 'ingest'", () => {
    expect(ckoStageToJobStage("enrichment")).toBe("ingest");
    expect(ckoStageToJobStage("write")).toBe("ingest");
    expect(ckoStageToJobStage("projection")).toBe("ingest");
    expect(ckoStageToJobStage(null)).toBe("ingest");
  });
});

describe("ckoStateToJobStatus", () => {
  it("maps every media-worker job state onto the existing JobStatus vocabulary", () => {
    expect(ckoStateToJobStatus("queued")).toBe("queued");
    expect(ckoStateToJobStatus("running")).toBe("running");
    expect(ckoStateToJobStatus("succeeded")).toBe("done");
    expect(ckoStateToJobStatus("already_ingested")).toBe("done");
    expect(ckoStateToJobStatus("failed")).toBe("error");
  });
});

describe("pollCkoJob", () => {
  it("polls GET /jobs/{id} until a terminal state, calling onUpdate for each", async () => {
    saveCkoConfig({ baseUrl: "http://localhost:9000", apiKey: "k" });
    const records = [
      job({ state: "queued" }),
      job({ state: "running", stage: "transcript" }),
      job({ state: "succeeded", stage: null }),
    ];
    let call = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(
        () =>
          Promise.resolve(
            new Response(JSON.stringify(records[Math.min(call++, records.length - 1)]), {
              status: 200,
              headers: { "content-type": "application/json" },
            }),
          ),
      ),
    );

    const seen: CkoJob["state"][] = [];
    const result = await pollCkoJob("j1", (j) => seen.push(j.state));

    expect(result.state).toBe("succeeded");
    expect(seen).toEqual(["queued", "running", "succeeded"]);
  });

  it("resolves (does not throw) on a failed job — the caller decides what that means", async () => {
    saveCkoConfig({ baseUrl: "http://localhost:9000", apiKey: "k" });
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify(job({ state: "failed", error: "boom" })), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    const result = await pollCkoJob("j1");
    expect(result.state).toBe("failed");
    expect(result.error).toBe("boom");
  });

  it("throws AbortError when the signal is already aborted", async () => {
    saveCkoConfig({ baseUrl: "http://localhost:9000", apiKey: "k" });
    const controller = new AbortController();
    controller.abort();
    await expect(pollCkoJob("j1", undefined, controller.signal)).rejects.toMatchObject({
      name: "AbortError",
    });
  });
});
