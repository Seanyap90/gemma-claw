// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ ckoGetSource: vi.fn(), ckoDigest: vi.fn(), ckoGetSources: vi.fn().mockResolvedValue([]) }));
vi.mock("../../lib/cko/client", () => ({ ...api, CkoError: class extends Error { status?: number; constructor(m: string, o?: { status?: number }) { super(m); this.status = o?.status; } } }));
vi.mock("../../lib/app", () => ({ useApp: () => ({ repo: { listNotes: async () => [{ id: "n1", title: "My worker notes", sourceId: "vid1" }] } }) }));
import { clearCitationCaches } from "../../lib/citations/resolver";
import { saveCitePrefs } from "../../lib/citations/prefs";
import CitedMarkdown from "./CitedMarkdown";

const MD = "Use the pattern [source_id: vid1 | chunk: 34] and [source_id: art-2 | chunk: 5].";

beforeEach(() => {
  clearCitationCaches();
  const store = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) });
  api.ckoGetSource.mockReset(); api.ckoDigest.mockReset();
  api.ckoGetSource.mockImplementation(async (id: string) => id === "vid1"
    ? { manifest: { title: "Day 39/40 - Worker Nodes", source_type: "youtube_video" } }
    : { manifest: { title: "An Article", source_type: "article" } });
  api.ckoDigest.mockImplementation(async (id: string) => ({ chunks: id === "vid1" ? [{ chunk_index: 34, timestamp: "[09:33]" }] : [{ chunk_index: 5, timestamp: "§Networking#1" }] }));
});

describe("CitedMarkdown", () => {
  it("shows the raw text first, then readable chips and a Sources list", async () => {
    render(<MemoryRouter><CitedMarkdown md={MD} /></MemoryRouter>);
    expect(screen.getByText(/source_id: vid1/)).toBeTruthy();                 // not loaded yet: the model's own text
    expect(await screen.findByText("🎬 My worker notes · 09:33")).toBeTruthy();   // the learner's note title wins
    expect(await screen.findByText("📰 An Article · § Networking")).toBeTruthy();
    const list = screen.getByLabelText("Sources");
    expect(list.textContent).toContain("My worker notes");
    expect(list.textContent).toContain("An Article");
  });

  it("a chip for a source with a note opens that note", async () => {
    render(
      <MemoryRouter initialEntries={["/chat"]}>
        <Routes><Route path="/chat" element={<CitedMarkdown md={MD} />} /><Route path="/notes/:id/editor" element={<p>note page</p>} /></Routes>
      </MemoryRouter>,
    );
    await screen.findByText("📰 An Article · § Networking");            // wait for every chip: each load re-renders the text
    fireEvent.click(screen.getByText("🎬 My worker notes · 09:33"));
    expect(await screen.findByText("note page")).toBeTruthy();
  });

  it("shows an invented source id as unknown", async () => {
    const { CkoError } = await import("../../lib/cko/client");
    api.ckoGetSource.mockImplementation(async (id: string) => { if (id === "ghost") throw new CkoError("not found", { status: 404 }); return { manifest: { title: "t", source_type: "article" } }; });
    render(<MemoryRouter><CitedMarkdown md="see [source_id: ghost | chunk: 1]" /></MemoryRouter>);
    expect(await screen.findByText("unknown source")).toBeTruthy();
  });

  it("with the setting off, the answer is shown exactly as written and nothing is fetched", async () => {
    saveCitePrefs({ enabled: false, style: "name" });
    render(<MemoryRouter><CitedMarkdown md={MD} /></MemoryRouter>);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByText(/source_id: vid1/)).toBeTruthy();
    expect(api.ckoGetSource).not.toHaveBeenCalled();
  });

  it("reads the (Source: ID | chunk: N) form the model also writes, inside italics", async () => {
    render(<MemoryRouter><CitedMarkdown md={"- Using it:\n  *At [02:10], the presenter explains*\n  *(Source: vid1 | chunk: 34)*"} /></MemoryRouter>);
    expect(await screen.findByText("🎬 My worker notes · 09:33")).toBeTruthy();
    expect(screen.queryByText(/Source: vid1/)).toBeNull();
  });

  it("an answer with no citations renders as before", () => {
    render(<MemoryRouter><CitedMarkdown md="plain **answer**" /></MemoryRouter>);
    expect(screen.getByText("answer").tagName).toBe("STRONG");
    expect(screen.queryByLabelText("Sources")).toBeNull();
  });

  it("the short-code style numbers sources by media type", async () => {
    saveCitePrefs({ enabled: true, style: "code" });
    render(<MemoryRouter><CitedMarkdown md={MD} /></MemoryRouter>);
    await waitFor(() => expect(screen.getByText("🎬 Video 1 · 09:33")).toBeTruthy());
    expect(screen.getByText("📰 Article 1 · § Networking")).toBeTruthy();
  });
});
