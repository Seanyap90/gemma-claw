import { describe, expect, it } from "vitest";
import { folderSubtreeIds, resolveFolderScope } from "./scope";
import type { Folder, Note } from "../types";

function makeFolder(overrides: Partial<Folder> = {}): Folder {
  return { id: "f-1", name: "F", createdAt: 0, ...overrides };
}

function makeNote(overrides: Partial<Note> = {}): Note {
  return {
    id: "n-1",
    title: "N",
    sourceKind: "text",
    sourceText: "",
    blocks: [],
    createdAt: 0,
    updatedAt: 0,
    lastOpenedAt: 0,
    ...overrides,
  };
}

describe("folderSubtreeIds", () => {
  it("includes the folder itself plus every nested descendant", () => {
    const folders = [
      makeFolder({ id: "root" }),
      makeFolder({ id: "mid", parentId: "root" }),
      makeFolder({ id: "leaf", parentId: "mid" }),
      makeFolder({ id: "unrelated" }),
    ];
    expect(folderSubtreeIds(folders, "root")).toEqual(new Set(["root", "mid", "leaf"]));
    expect(folderSubtreeIds(folders, "mid")).toEqual(new Set(["mid", "leaf"]));
    expect(folderSubtreeIds(folders, "leaf")).toEqual(new Set(["leaf"]));
  });
});

describe("resolveFolderScope", () => {
  it("includes CKO-backed notes from the whole subtree, recursively (P11-4)", () => {
    const folders = [
      makeFolder({ id: "root" }),
      makeFolder({ id: "child", parentId: "root" }),
    ];
    const notes = [
      makeNote({ id: "n-root", folderId: "root", sourceId: "src-root" }),
      makeNote({ id: "n-child", folderId: "child", sourceId: "src-child" }),
      makeNote({ id: "n-other", folderId: undefined, sourceId: "src-other" }),
    ];
    const result = resolveFolderScope(folders, notes, "root");
    expect(result.sourceIds.sort()).toEqual(["src-child", "src-root"]);
    expect(result.totalNotes).toBe(2);
  });

  it("counts plain (non-CKO) notes toward totalNotes but excludes them from sourceIds (ADR-22)", () => {
    const folders = [makeFolder({ id: "f" })];
    const notes = [
      makeNote({ id: "n-1", folderId: "f", sourceId: "src-1" }),
      makeNote({ id: "n-2", folderId: "f", sourceId: undefined }),
    ];
    const result = resolveFolderScope(folders, notes, "f");
    expect(result.sourceIds).toEqual(["src-1"]);
    expect(result.totalNotes).toBe(2);
  });

  it("an all-plain folder resolves to an empty sourceIds set, not corpus-wide (F1-corollary)", () => {
    const folders = [makeFolder({ id: "f" })];
    const notes = [makeNote({ id: "n-1", folderId: "f", sourceId: undefined })];
    const result = resolveFolderScope(folders, notes, "f");
    expect(result.sourceIds).toEqual([]);
    expect(result.totalNotes).toBe(1);
  });

  it("an empty folder resolves to an empty set", () => {
    const folders = [makeFolder({ id: "f" })];
    const result = resolveFolderScope(folders, [], "f");
    expect(result.sourceIds).toEqual([]);
    expect(result.totalNotes).toBe(0);
  });
});
