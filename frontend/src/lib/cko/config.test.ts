import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearCkoConfig, loadCkoConfig, loadCkoOverride, saveCkoConfig } from "./config";

/* Same localStorage stub pattern as client.test.ts / lib/noteOrder.test.ts --
   tests run in the node environment, which has none. */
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

describe("loadCkoConfig", () => {
  it("resolves to the same-origin proxy default when nothing is saved", () => {
    expect(loadCkoConfig().baseUrl).toBe("/cko");
  });

  it("migrates away from the pre-proxy debug-port default", () => {
    saveCkoConfig({ baseUrl: "http://localhost:9000", apiKey: "stale" });
    expect(loadCkoConfig().baseUrl).toBe("/cko");
    expect(loadCkoConfig().apiKey).toBe("");
  });

  it("keeps a deliberately customized base URL", () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    expect(loadCkoConfig().baseUrl).toBe("http://media-worker.local:9000");
  });
});

describe("loadCkoOverride (what Settings displays)", () => {
  /* Regression: this used to be loadCkoConfig() itself, so a browser that had
     never configured anything showed the literal internal path "/cko" as if
     it were something the operator had typed -- indistinguishable from a
     real, deliberately-entered value, and an invitation to "fix" a field that
     looked broken but wasn't. */
  it("is blank, not the internal default, when nothing is saved", () => {
    expect(loadCkoOverride()).toEqual({ baseUrl: "", apiKey: "" });
  });

  it("is blank after migrating away from the legacy debug-port default", () => {
    saveCkoConfig({ baseUrl: "http://localhost:9000", apiKey: "stale" });
    expect(loadCkoOverride()).toEqual({ baseUrl: "", apiKey: "" });
  });

  it("shows a real override", () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    expect(loadCkoOverride()).toEqual({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
  });
});

describe("saveCkoConfig", () => {
  it("clears storage instead of writing the internal default when both fields are blank", () => {
    saveCkoConfig({ baseUrl: "http://media-worker.local:9000", apiKey: "k" });
    saveCkoConfig({ baseUrl: "", apiKey: "" });
    expect(localStorage.getItem("knowledgeos.ckoBaseUrl")).toBeNull();
    expect(localStorage.getItem("knowledgeos.ckoApiKey")).toBeNull();
    expect(loadCkoConfig().baseUrl).toBe("/cko");
  });

  it("still saves a key-only override (blank base URL, real key)", () => {
    saveCkoConfig({ baseUrl: "", apiKey: "some-key" });
    expect(loadCkoConfig()).toEqual({ baseUrl: "/cko", apiKey: "some-key" });
  });
});
