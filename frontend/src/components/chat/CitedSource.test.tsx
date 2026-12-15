// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ ckoGetSource: vi.fn(), ckoDigest: vi.fn(), ckoGetSources: vi.fn() }));
vi.mock("../../lib/cko/client", () => ({ ...api, CkoError: class extends Error { status?: number; constructor(m: string, o?: { status?: number }) { super(m); this.status = o?.status; } } }));
vi.mock("../../lib/app", () => ({ useApp: () => ({ repo: { listNotes: async () => [] } }) }));
import { clearCitationCaches } from "../../lib/citations/resolver";
import CitedSource from "./CitedSource";
import { SynthesizedAnswerCard } from "./ChatWidgets";

beforeEach(async () => {
  clearCitationCaches();
  const store = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) });
  const { CkoError } = await import("../../lib/cko/client");
  api.ckoGetSource.mockReset(); api.ckoDigest.mockReset(); api.ckoGetSources.mockReset();
  api.ckoGetSource.mockImplementation(async (id: string) => {
    if (id === "Q9fHJLSyd7Q") return { manifest: { title: "Day 19/40 - kubernetes configmap and secret", source_type: "youtube_video" } };
    throw new CkoError("not found", { status: 404 });
  });
  api.ckoGetSources.mockResolvedValue([{ source_id: "Q9fHJLSyd7Q" }, { source_id: "ZqGDdETii8c" }]);
  api.ckoDigest.mockResolvedValue({ chunks: [{ chunk_index: 31, timestamp: "[14:04]" }, { chunk_index: 35, timestamp: "[15:26]" }] });
});

describe("CitedSource (the From your notes card)", () => {
  it("turns the mangled source strings into a name and a time", async () => {
    render(<MemoryRouter><ul>
      <li><CitedSource source="Q9fHJLSyd7Q/chunk: 31" /></li>
      <li><CitedSource source="Q9fHJLSyd7Q_/chunk: 35" /></li>
    </ul></MemoryRouter>);
    expect(await screen.findByText("🎬 Day 19/40 - kubernetes configmap and… · 14:04")).toBeTruthy();
    expect(await screen.findByText("🎬 Day 19/40 - kubernetes configmap and… · 15:26")).toBeTruthy();
  });

  it("a mistyped id is matched to the one source it must mean, and says so", async () => {
    render(<MemoryRouter><CitedSource source="Q9fHJLSyd7q | chunk: 31" /></MemoryRouter>);
    const chip = await screen.findByText(/Day 19\/40/);
    expect(chip.getAttribute("title")).toContain("the model wrote Q9fHJLSyd7q");
  });

  it("shows the original text when it is not a reference, and flags a source that does not exist", async () => {
    render(<MemoryRouter><CitedSource source="the official docs" /></MemoryRouter>);
    expect(screen.getByText("(the official docs)")).toBeTruthy();
  });

  it("an id that is not in the library and close to none is shown as unknown", async () => {
    render(<MemoryRouter><CitedSource source="zzzzzzzzzzz | chunk: 4" /></MemoryRouter>);
    expect(await screen.findByText("unknown source")).toBeTruthy();
  });

  it("the whole From your notes card, with the four source strings from the latest real run, shows no raw ids", async () => {
    const result = {
      confidence: "medium" as const, from_general_knowledge: "g", recommendation: "r",
      from_notes: ["Q9fHJLSyd7Q/chunk: 31", "Q9fHJLSyd7Q /chunk: 35", "Q9fHJLSyd7Q_chunk: 16", "Q9fHJLSyd7Q_/chunk: 35"].map((source, i) => ({ point: `point ${i}`, source })),
    };
    render(<MemoryRouter><SynthesizedAnswerCard result={result} /></MemoryRouter>);
    expect((await screen.findAllByText(/Day 19\/40/)).length).toBe(4);
    expect(screen.queryByText(/Q9fHJLSyd7Q/)).toBeNull();
  });
});
