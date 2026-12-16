import { describe, expect, it } from "vitest";
import { applyCitations, findCitations, parseSourceField, placeLabel, shortName, typeIcon, type SourceInfo } from "./format";

const VIDEO = "3xraEGGQJDY";
const infoOf = (m: Record<string, SourceInfo>) => (id: string) => m[id];

describe("findCitations", () => {
  it("finds the canonical form and its variants, with chunk numbers", () => {
    const md = `a [source_id: ${VIDEO} | chunk: 34] b (source_id: art-1abc, chunk 7) c [source_id: pdfb-9 | chunks: 3, 5] d [source_id: x_y-1]`;
    expect(findCitations(md).map((r) => [r.sourceId, r.chunks])).toEqual([[VIDEO, [34]], ["art-1abc", [7]], ["pdfb-9", [3, 5]], ["x_y-1", []]]);
  });
  it("reads the forms models actually write: quoted ids with escaped underscores and backtick-wrapped references", () => {
    const md = 'a (source_id: "pdfb-e309d\\_632050b\\_5cb7"). b `source_id: oe2zjRb51F0` c source_id: R2wuFCYgnm4 | chunk: 15';
    expect(findCitations(md).map((r) => [r.sourceId, r.chunks])).toEqual([["pdfb-e309d_632050b_5cb7", []], ["oe2zjRb51F0", []], ["R2wuFCYgnm4", [15]]]);
    const r = findCitations("see `source_id: oe2zjRb51F0` now");
    expect(r[0].raw).toBe("`source_id: oe2zjRb51F0`");   // the backticks go with it
  });
  it("a reference that opens a code span of quoted text is lifted out of it; one in the middle is left as written", () => {
    const md = "x `[source_id: R2wuFCYgnm4 | chunk: 15] [13:12] ... volumes: - hostPath` y";
    const refs = findCitations(md);
    expect(refs).toHaveLength(1);
    expect(refs[0].reopen).toBe(true);
    const out = applyCitations(md, infoOf({ R2wuFCYgnm4: { title: "Etcd backup", type: "youtube_video", locators: { 15: ["[13:12]", "[15:12]"] } } }), "name").md;
    expect(out).toMatch(/<span[^>]*>🎬 Etcd backup · 13:12<\/span>` \[13:12\] \.\.\. volumes: - hostPath` y/);
    expect(findCitations("`quoted text then [source_id: A1 | chunk: 2] then more`")).toEqual([]);
  });
  it("reads markdown-escaped references (escaped label and brackets), as the model writes them in many answers", () => {
    const md = String.raw`all pods talk (\[source\_id: EkAzMGldC5M | chunk: 32]). b \[source\_id: eVtnevr3Rao | chunk: 32\] c [source\_id: DswQe7shSa4 | chunk: 15; source\_id: k2iCq7IlMKM | chunk: 2]`;
    expect(findCitations(md).map((r) => [r.raw, r.sourceId, r.chunks])).toEqual([
      [String.raw`\[source\_id: EkAzMGldC5M | chunk: 32]`, "EkAzMGldC5M", [32]],
      [String.raw`\[source\_id: eVtnevr3Rao | chunk: 32\]`, "eVtnevr3Rao", [32]],
      [String.raw`source\_id: DswQe7shSa4 | chunk: 15`, "DswQe7shSa4", [15]],
      [String.raw`source\_id: k2iCq7IlMKM | chunk: 2`, "k2iCq7IlMKM", [2]],
    ]);
    expect(findCitations(String.raw`escaped prose \[1\] and source\_id alone`)).toEqual([]);
  });
  it("ignores citations inside fenced code", () => {
    const md = "text [source_id: a1 | chunk: 1]\n```\n[source_id: b2 | chunk: 2]\n```\nend";
    expect(findCitations(md).map((r) => r.sourceId)).toEqual(["a1"]);
  });
  it("does not touch ordinary brackets or prose", () => {
    expect(findCitations("see [1] and (the source) and source_id alone")).toEqual([]);
  });
});

describe("shortName", () => {
  it("cuts at a whole word with an ellipsis and never by title shape", () => {
    expect(shortName("Day 39/40 - Troubleshooting Worker Nodes Failures in Kubernetes")).toBe("Day 39/40 - Troubleshooting Worker Nodes…");
    expect(shortName("Certified Kubernetes Administrator (CKA) Study Guide")).toBe("Certified Kubernetes Administrator (CKA)…");
    expect(shortName("Short title")).toBe("Short title");
    expect(shortName("x".repeat(60))).toBe("x".repeat(40) + "…");
  });
});

describe("placeLabel (one grammar per media type)", () => {
  it("renders video, pdf, article and repo locators", () => {
    expect(placeLabel("[09:33]")).toBe("09:33");
    expect(placeLabel("[75:05]")).toBe("1:15:05");
    expect(placeLabel("p12¶3")).toBe("p. 12");
    expect(placeLabel("p4#r2")).toBe("p. 4");
    expect(placeLabel("§Networking#2")).toBe("§ Networking");
    expect(placeLabel("src/app.py#L10-L24")).toBe("src/app.py:L10-24");
    expect(placeLabel("weird")).toBe("weird");
    expect(placeLabel(null)).toBeNull();
  });
  it("has an icon for every known media type and a fallback", () => {
    expect([typeIcon("youtube_video"), typeIcon("pdf_born"), typeIcon("article"), typeIcon("nope")]).toEqual(["🎬", "📄", "📰", "📎"]);
  });
});

describe("applyCitations", () => {
  const video: SourceInfo = { title: "Day 39/40 - Troubleshooting Worker Nodes Failures in Kubernetes", type: "youtube_video", locators: { 34: ["[09:33]"], 36: ["[10:12]"] } };

  it("rewrites a reference to icon + name + place and lists the source", () => {
    const r = applyCitations(`Use it [source_id: ${VIDEO} | chunk: 34].`, infoOf({ [VIDEO]: video }), "name");
    expect(r.md).toContain("🎬 Day 39/40 - Troubleshooting Worker Nodes… · 09:33");
    expect(r.md).not.toContain("source_id");
    expect(r.sources).toHaveLength(1);
    expect(r.sources[0]).toMatchObject({ fullName: video.title, places: ["09:33"], icon: "🎬" });
  });

  it("prefers the learner's own note title and links to the note", () => {
    const r = applyCitations(`x [source_id: ${VIDEO} | chunk: 34]`, infoOf({ [VIDEO]: { ...video, noteId: "n1", noteTitle: "My worker-node notes" } }), "name");
    expect(r.md).toContain("My worker-node notes · 09:33");
    expect(r.md).toContain('href="/notes/n1/editor"');
    expect(r.sources[0].noteId).toBe("n1");
  });

  it("supports the full-name and short-code styles", () => {
    const m = { [VIDEO]: video, "pdfb-1": { title: "CKA Study Guide", type: "pdf_born", locators: { 3: ["p12¶1"] } } };
    const md = `a [source_id: ${VIDEO} | chunk: 36] b [source_id: pdfb-1 | chunk: 3]`;
    expect(applyCitations(md, infoOf(m), "full").md).toContain(`${video.title} · 10:12`);
    const code = applyCitations(md, infoOf(m), "code").md;
    expect(code).toContain("🎬 Video 1 · 10:12");
    expect(code).toContain("📄 PDF 1 · p. 12");
  });

  it("a chunk number shared by two kinds of chunk: the passage's own [mm:ss] after it picks one, otherwise both are shown", () => {
    const i = { [VIDEO]: { title: "T", type: "youtube_video", locators: { 15: ["[13:12]", "[15:12]"] } } };
    expect(applyCitations(`[source_id: ${VIDEO} | chunk: 15] [13:12] quoted`, infoOf(i), "name").md).toMatch(/T · 13:12</);
    expect(applyCitations(`[source_id: ${VIDEO} | chunk: 15] [15:12] quoted`, infoOf(i), "name").md).toMatch(/T · 15:12</);
    expect(applyCitations(`as shown [source_id: ${VIDEO} | chunk: 15].`, infoOf(i), "name").md).toMatch(/T · 13:12 \/ 15:12</);
    expect(applyCitations(`At [15:12] the presenter says it. (Source: ${VIDEO} | chunk: 15)`, infoOf(i), "name").md).toMatch(/T · 15:12</);   // a time just before also counts
    expect(applyCitations(`At [02:10] he explains. (Source: ${VIDEO} | chunk: 15)`, infoOf(i), "name").md).toMatch(/T · 13:12 \/ 15:12</); // a time that names neither is ignored
  });

  it("keeps two different sources with the same name apart", () => {
    const m = { a1: { title: "Same name", type: "youtube_video" }, b2: { title: "Same name", type: "youtube_video" } };
    const r = applyCitations("[source_id: a1] and [source_id: b2]", infoOf(m), "name");
    expect(r.md).toContain("🎬 Same name</");
    expect(r.md).toContain("🎬 Same name (2)");
  });

  it("flags an id that is not in the library", () => {
    const r = applyCitations("[source_id: ghost1 | chunk: 4]", infoOf({ ghost1: { unknown: true } }), "name");
    expect(r.md).toContain("cite-unknown");
    expect(r.md).toContain("unknown source");
    expect(r.sources[0].unknown).toBe(true);
  });

  it("reads the loose label \"Source:\" when a chunk number comes with it, and never in plain prose", () => {
    const md = "(Source: Q9fHJLSyd7Q | chunk: 31) and *[Source: Q9fHJLSyd7Q, chunk 35]* but Source: the official docs, and source: x";
    expect(findCitations(md).map((r) => [r.sourceId, r.chunks])).toEqual([["Q9fHJLSyd7Q", [31]], ["Q9fHJLSyd7Q", [35]]]);
  });
  it("leaves a reference as written until its details have loaded, and escapes titles", () => {
    expect(applyCitations("[source_id: a1 | chunk: 1]", infoOf({}), "name").md).toBe("[source_id: a1 | chunk: 1]");
    const r = applyCitations("[source_id: a1]", infoOf({ a1: { title: '<img src=x onerror=alert(1)> "q"', type: "article" } }), "name");
    expect(r.md).not.toContain("<img");
    expect(r.md).toContain("&lt;img");
  });

  it("merges several chunks of one source into one chip and the Sources list", () => {
    const r = applyCitations(`[source_id: ${VIDEO} | chunks: 34, 36] later [source_id: ${VIDEO} | chunk: 34]`, infoOf({ [VIDEO]: video }), "name");
    expect(r.md).toContain("· 09:33, 10:12");
    expect(r.sources).toHaveLength(1);
    expect(r.sources[0].places).toEqual(["09:33", "10:12"]);
  });
});

describe("the mangled separators models really write", () => {
  const forms = [
    "[source_id: Q9fHJLSyd7Q|chunk: 31]", "[source_id: Q9fHJLSyd7Q%7Cchunk: 31]", "[source_id: Q9fHJLSyd7Q %7Cchunk: 35]",
    "[source_id: Q9fHJLSyd7Q/chunk: 16]", "[source_id: Q9fHJLSyd7Q /chunk: 35]", "[source_id: Q9fHJLSyd7Q| chunk: 35]",
    "[source_id: Q9fHJLSyd7Q chunk: 36]", "[source_ID: Q9fHJLSyd7Q | chunk: 36]", "[Q9fHJLSyd7Q | chunk: 47]",
  ];
  it("reads every one of them as that source and chunk", () => {
    for (const f of forms) {
      const r = findCitations(`text ${f} more`);
      expect(r, f).toHaveLength(1);
      expect(r[0].sourceId, f).toBe("Q9fHJLSyd7Q");
      expect(r[0].chunks.length, f).toBe(1);
    }
  });
  it("keeps an id that starts with an underscore and ids that contain underscores", () => {
    expect(findCitations("[source_id: _f9ql2Y5Xcc | chunk: 32] [source_id: pdfb-a_b1 | chunk: 4]").map((r) => r.sourceId)).toEqual(["_f9ql2Y5Xcc", "pdfb-a_b1"]);
  });
  it("does not mistake ordinary brackets for references", () => {
    expect(findCitations("see [1], [13:12], [the docs | page 3] and (chunk 5)")).toEqual([]);
  });
  it("reads a structured source field, whatever the separator", () => {
    for (const f of ["Q9fHJLSyd7Q/chunk: 31", "Q9fHJLSyd7Q /chunk: 31", "Q9fHJLSyd7Q_chunk: 31", "Q9fHJLSyd7Q_/chunk: 31", "source_id: Q9fHJLSyd7Q | chunk: 31"])
      expect(parseSourceField(f), f).toEqual({ sourceId: "Q9fHJLSyd7Q", chunks: [31] });
    expect(parseSourceField("the official docs")).toBeNull();
    expect(parseSourceField("")).toBeNull();
  });
  it("merges a mistyped id with the real one when the lookup says so", () => {
    const real: SourceInfo = { title: "Real video", type: "youtube_video", realId: "3xraEGGQJDY", locators: { 36: ["[10:12]"] } };
    const r = applyCitations("[source_id: 3xraEGGQJDy | chunk: 36] and [source_id: 3xraEGGQJDY | chunk: 36]", (id) => (id === "3xraEGGQJDy" ? real : { ...real, realId: undefined }), "name");
    expect(r.sources).toHaveLength(1);
    expect(r.md).toContain("the model wrote 3xraEGGQJDy");
  });
});
