// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { navRoutes } from "../navRegistry";
import "./index";
import MapTab from "./MapTab";
import { triageFamilies, TriageUnavailable } from "./client";
import { DEFAULT_TRIAGE_PREFS, loadTriagePrefs, saveTriagePrefs } from "./prefs";
import type { TriageFamilies } from "./types";

const DATA: TriageFamilies = {
  pack: "p", layers: ["host"],
  families: [{
    family: "f", layer: "host", symptom: "Cannot connect", first_command: ["ping -c1 8.8.8.8"],
    rows: [{
      id: "f/dns", pack: "p", version: 1, status: "active", layer: "host", family: "f", rank: 1, symptom: "s",
      cause: "name resolution fails", proves_it: [{ kind: "contains", text: "Temporary failure in name resolution" }],
      confused_with: [{ row: "f/refused", differs: "DNS fails first" }], next_command: ["cat /etc/resolv.conf"], fix: "fix resolver",
      verify: "ping x", docs: [{ url: "https://example.org/d", title: "Resolver docs", version: "1.2" }],
      sources: [{ source_id: "vid1", t_sec: 125, quote: "q" }], examples: [],
    }],
  }],
};

describe("registration", () => {
  it("registers the /triage nav route", () => {
    expect(navRoutes().some((r) => r.path === "/triage" && r.label === "Triage")).toBe(true);
  });
});

describe("MapTab", () => {
  it("renders families, proving line, docs version and a course link when a note exists", () => {
    render(<MemoryRouter><MapTab data={DATA} noteBySource={{ vid1: "n1" }} /></MemoryRouter>);
    expect(screen.getByText("Cannot connect")).toBeTruthy();
    expect(screen.getByText(/Temporary failure in name resolution/)).toBeTruthy();
    expect(screen.getByText("v1.2")).toBeTruthy();
    const course = screen.getByText(/course ↗ \(2:05\)/);
    expect(course.getAttribute("href")).toBe("/notes/n1/editor");
    expect(screen.getByText("Resolver docs").closest("a")?.getAttribute("href")).toBe("https://example.org/d");
  });
  it("never renders a non-http(s) docs URL as a link, and labels absence", () => {
    const bad = structuredClone(DATA);
    bad.families[0].rows[0].docs = [{ url: "javascript:alert(1)", title: "evil", version: "1" }];
    bad.families[0].rows[0].proves_it = [{ kind: "absent", text: "FailedX", within: "Events:" }];
    render(<MemoryRouter><MapTab data={bad} noteBySource={{}} /></MemoryRouter>);
    expect(screen.queryByText("evil")).toBeNull();
    expect(screen.getByText(/absent: FailedX \(in Events:\)/)).toBeTruthy();
  });
  it("says so when the source has no note, and when the pack is empty", () => {
    render(<MemoryRouter><MapTab data={DATA} noteBySource={{}} /></MemoryRouter>);
    expect(screen.getByText(/no note yet/)).toBeTruthy();
    render(<MemoryRouter><MapTab data={{ ...DATA, families: [] }} noteBySource={{}} /></MemoryRouter>);
    expect(screen.getByText(/no active rows/)).toBeTruthy();
  });
});

describe("prefs (own key, private-window safe)", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("falls back to defaults when storage throws, and never throws on save", () => {
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } });
    expect(loadTriagePrefs()).toEqual(DEFAULT_TRIAGE_PREFS);
    expect(() => saveTriagePrefs(DEFAULT_TRIAGE_PREFS)).not.toThrow();
  });
  it("round-trips under triage.prefs and sanitises junk", () => {
    const m = new Map<string, string>();
    vi.stubGlobal("localStorage", { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) });
    saveTriagePrefs({ pack: "x", tab: "drill" });
    expect([...m.keys()]).toEqual(["triage.prefs"]);
    expect(loadTriagePrefs()).toEqual({ pack: "x", tab: "drill" });
    m.set("triage.prefs", JSON.stringify({ pack: 5, tab: "zzz" }));
    expect(loadTriagePrefs()).toEqual(DEFAULT_TRIAGE_PREFS);
  });
});

describe("client: server unavailable", () => {
  beforeEach(() => vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined, removeItem: () => undefined }));
  afterEach(() => vi.unstubAllGlobals());
  it("maps an unreachable server and a 404 to TriageUnavailable with a clear message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("down")));
    await expect(triageFamilies("p")).rejects.toThrow(/cannot be reached/);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 404 })));
    const err = await triageFamilies("p").catch((e) => e);
    expect(err).toBeInstanceOf(TriageUnavailable);
    expect(err.message).toMatch(/does not have the Triage feature/);
  });
  it("calls /cko/triage/families with the pack", async () => {
    const f = vi.fn().mockResolvedValue(new Response(JSON.stringify(DATA), { status: 200 }));
    vi.stubGlobal("fetch", f);
    expect((await triageFamilies("my pack")).pack).toBe("p");
    expect(f.mock.calls[0][0]).toBe("/cko/triage/families?pack=my%20pack");
  });
});
