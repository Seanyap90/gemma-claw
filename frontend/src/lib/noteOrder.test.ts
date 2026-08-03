import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { loadSort, saveSort, sortNotes, titleMarker, titleSeq } from "./noteOrder";
import type { Note } from "./types";

/* Distinct timestamps per field so a wrong sort key is visible in the result
   rather than accidentally matching. */
function note(
  title: string,
  t: { created?: number; updated?: number; opened?: number; playlistIndex?: number } = {},
): Note {
  return {
    id: title,
    title,
    sourceKind: "youtube",
    sourceText: "",
    sourceMeta: t.playlistIndex != null ? { playlistIndex: t.playlistIndex } : undefined,
    blocks: [],
    createdAt: t.created ?? 0,
    updatedAt: t.updated ?? 0,
    lastOpenedAt: t.opened ?? 0,
  };
}

const titles = (ns: Note[]) => ns.map((n) => n.title);

describe("sortNotes", () => {
  const a = note("A", { created: 1, updated: 3, opened: 2, playlistIndex: 3 });
  const b = note("B", { created: 2, updated: 1, opened: 3, playlistIndex: 1 });
  const c = note("C", { created: 3, updated: 2, opened: 1, playlistIndex: 2 });
  const all = [a, b, c];

  it("orders by each key independently", () => {
    expect(titles(sortNotes(all, "viewed"))).toEqual(["B", "A", "C"]);
    expect(titles(sortNotes(all, "modified"))).toEqual(["A", "C", "B"]);
    expect(titles(sortNotes(all, "created"))).toEqual(["A", "B", "C"]);
    expect(titles(sortNotes(all, "playlist"))).toEqual(["B", "C", "A"]);
  });

  it("does not mutate its input", () => {
    const input = [...all];
    sortNotes(input, "playlist");
    expect(titles(input)).toEqual(["A", "B", "C"]);
  });

  it("puts notes without a playlist index after those that have one", () => {
    const loose = note("loose", { created: 0 });
    expect(titles(sortNotes([loose, a, b], "playlist"))).toEqual(["B", "A", "loose"]);
  });

  it("reads course order numerically, not lexicographically", () => {
    const days = [note("Day 10/40 - Namespaces"), note("Day 2/40 - Docker"), note("Day 0/40 - Intro")];
    expect(titles(sortNotes(days, "course"))).toEqual([
      "Day 0/40 - Intro",
      "Day 2/40 - Docker",
      "Day 10/40 - Namespaces",
    ]);
  });

  it("falls back to the playlist index for titles with no sequence marker", () => {
    const extra = note("Winners Announcement", { playlistIndex: 2 });
    const day1 = note("Day 1 - Docker", { playlistIndex: 5 });
    expect(titles(sortNotes([day1, extra], "course"))).toEqual([
      "Day 1 - Docker",
      "Winners Announcement",
    ]);
  });
});

describe("titleSeq / titleMarker", () => {
  it("reads labelled markers", () => {
    expect(titleSeq("Day 0/40 - Intro")).toBe(0);
    expect(titleSeq("Part 2.5: aftermath")).toBe(2.5);
    expect(titleSeq("Lecture 12 — Trees")).toBe(12);
    expect(titleMarker("Day 3/40 - Multi Stage Build")).toBe("Day 3");
  });

  it("reads leading indexes", () => {
    expect(titleSeq("01 - Setup")).toBe(1);
    expect(titleSeq("3) Networking")).toBe(3);
    expect(titleMarker("01 - Setup")).toBe("#1");
  });

  it("ignores non-markers", () => {
    expect(titleSeq("Batch 3 processing")).toBeNull();
    expect(titleSeq("2024 recap of the year")).toBeNull();
    expect(titleMarker("Untitled Document")).toBeNull();
  });
});

describe("loadSort / saveSort", () => {
  /* Tests run in the node environment, which has no localStorage — stub the
     two methods the module uses. */
  const store = new Map<string, string>();
  const stub = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
  };

  beforeEach(() => {
    store.clear();
    vi.stubGlobal("localStorage", stub);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("round-trips a valid key", () => {
    saveSort("course");
    expect(loadSort()).toBe("course");
  });

  it("falls back to last-viewed for a junk or missing value", () => {
    expect(loadSort()).toBe("viewed");
    store.set("nitroai.dashboardSort", "not-a-sort");
    expect(loadSort()).toBe("viewed");
  });

  it("survives localStorage being unavailable", () => {
    vi.stubGlobal("localStorage", undefined);
    expect(() => saveSort("course")).not.toThrow();
    expect(loadSort()).toBe("viewed");
  });
});
