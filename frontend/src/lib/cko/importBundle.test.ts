import { describe, expect, it } from "vitest";
import { Repo } from "../db";
import { memoryStore } from "../db/memory";
import {
  CKO_BUNDLE_KIND,
  importCkoBundle,
  isCkoBundle,
  type CkoBundle,
} from "./importBundle";

function bundle(items: CkoBundle["items"]): CkoBundle {
  return { version: 1, kind: CKO_BUNDLE_KIND, items };
}

const okItem = (over: Partial<CkoBundle["items"][number]> = {}) => ({
  sourceId: "abc123XYZ_-",
  title: "Day 3: Pods",
  visualStatus: "complete" as const,
  markdown: "# Pods\n\nA pod is the smallest unit.",
  status: "ok" as const,
  ...over,
});

describe("importCkoBundle", () => {
  it("imports a new note carrying sourceId, with no cached source text (I-NC7)", async () => {
    const repo = new Repo(memoryStore());
    const res = await importCkoBundle(repo, bundle([okItem()]));

    expect(res).toMatchObject({ imported: 1, replaced: 0, skipped: 0 });
    const notes = await repo.listNotes();
    expect(notes).toHaveLength(1);
    expect(notes[0].title).toBe("Day 3: Pods");
    expect(notes[0].sourceKind).toBe("youtube");
    expect(notes[0].sourceId).toBe("abc123XYZ_-");
    expect(notes[0].sourceText).toBe("");
    expect(notes[0].sourceMeta?.visualStatus).toBe("complete");
    expect(notes[0].blocks[0]).toMatchObject({ type: "heading1", text: "Pods" });
  });

  it("replaces an existing note with the same sourceId instead of duplicating", async () => {
    const repo = new Repo(memoryStore());
    await importCkoBundle(repo, bundle([okItem({ markdown: "# Old\n\nold" })]));
    const first = (await repo.listNotes())[0];

    const res = await importCkoBundle(
      repo,
      bundle([okItem({ title: "Day 3: Pods (v2)", markdown: "# New\n\nnew" })]),
    );

    expect(res).toMatchObject({ imported: 0, replaced: 1, skipped: 0 });
    const notes = await repo.listNotes();
    expect(notes).toHaveLength(1); // replaced, not duplicated
    expect(notes[0].title).toBe("Day 3: Pods (v2)");
    expect(notes[0].id).not.toBe(first.id); // fresh note record
    expect(notes[0].blocks[0].text).toBe("New");
  });

  it("skips items without status ok, without markdown, or without a sourceId", async () => {
    const repo = new Repo(memoryStore());
    const res = await importCkoBundle(
      repo,
      bundle([
        okItem({ status: "error", error: "boom" }),
        okItem({ sourceId: "bbb", markdown: "" }),
        { ...okItem(), sourceId: "" } as CkoBundle["items"][number],
      ]),
    );
    expect(res).toMatchObject({ imported: 0, replaced: 0, skipped: 3 });
    expect(await repo.listNotes()).toHaveLength(0);
  });

  it("rejects a structurally invalid bundle", async () => {
    const repo = new Repo(memoryStore());
    await expect(
      importCkoBundle(repo, { version: 1, kind: "something-else", items: [] }),
    ).rejects.toThrow(/not a valid/i);
  });

  it("isCkoBundle distinguishes it from a playlist bundle", () => {
    expect(isCkoBundle(bundle([]))).toBe(true);
    expect(isCkoBundle({ version: 1, kind: "nitroai-playlist-notes", items: [] })).toBe(false);
    expect(isCkoBundle(null)).toBe(false);
  });
});
