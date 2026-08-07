// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { downloadMarkdownWithProvenance } from "./export";
import type { Block, Note } from "./types";
import { uuid, now } from "./ids";

function makeNote(blocks: Block[]): Note {
  return {
    id: uuid(),
    title: "My Note",
    sourceKind: "text",
    sourceText: "",
    blocks,
    createdAt: now(),
    updatedAt: now(),
    lastOpenedAt: now(),
  };
}

describe("downloadMarkdownWithProvenance (P3-0, NITRO-CKO-BACKLOG.md)", () => {
  let filenames: string[];
  let blobs: Blob[];

  beforeEach(() => {
    filenames = [];
    blobs = [];
    vi.spyOn(URL, "createObjectURL").mockImplementation((obj: Blob | MediaSource) => {
      blobs.push(obj as Blob);
      return `blob:mock-${blobs.length}`;
    });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      filenames.push(this.download);
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("downloads only the markdown file for a note with no CKO provenance", async () => {
    const note = makeNote([{ id: "1", type: "paragraph", text: "hand-written" }]);
    downloadMarkdownWithProvenance(note);
    expect(filenames).toEqual(["My Note.md"]);
    expect(await blobs[0].text()).toContain("hand-written");
  });

  it("also downloads a provenance sidecar for a note with CKO-backed blocks", async () => {
    const note = makeNote([
      { id: "1", type: "heading1", text: "Overview" },
      {
        id: "2",
        type: "paragraph",
        text: "Grounded point.",
        sourceId: "src1",
        contentType: "transcript",
        chunkIndex: 4,
        verbatim: true,
      },
    ]);
    downloadMarkdownWithProvenance(note);

    expect(filenames).toEqual(["My Note.md", "My Note.provenance.json"]);
    expect(await blobs[0].text()).toContain("Grounded point.");

    const sidecar = JSON.parse(await blobs[1].text());
    expect(sidecar).toEqual({
      "Overview#0": {
        sourceId: "src1",
        contentType: "transcript",
        chunkIndex: 4,
        verbatim: true,
      },
    });
  });
});
