import { describe, expect, it } from "vitest";
import { Repo } from "./db";
import { memoryStore } from "./db/memory";
import { BUNDLE_KIND, importPlaylistBundle, isPlaylistBundle, type PlaylistBundle } from "./import";

function bundle(items: PlaylistBundle["items"]): PlaylistBundle {
  return { version: 1, kind: BUNDLE_KIND, items };
}

const okItem = (over: Partial<PlaylistBundle["items"][number]> = {}) => ({
  videoId: "vid1",
  url: "https://www.youtube.com/watch?v=vid1",
  title: "Day 3: Pods",
  playlistIndex: 3,
  language: "English",
  sourceText: "transcript text",
  markdown: "# Pods\n\nA pod is the smallest unit.",
  status: "ok" as const,
  ...over,
});

describe("importPlaylistBundle", () => {
  it("imports a new note with the video title and videoId meta", async () => {
    const repo = new Repo(memoryStore());
    const res = await importPlaylistBundle(repo, bundle([okItem()]));

    expect(res).toMatchObject({ imported: 1, replaced: 0, skipped: 0 });
    const notes = await repo.listNotes();
    expect(notes).toHaveLength(1);
    expect(notes[0].title).toBe("Day 3: Pods");
    expect(notes[0].sourceKind).toBe("youtube");
    expect(notes[0].sourceMeta?.videoId).toBe("vid1");
    expect(notes[0].blocks[0]).toMatchObject({ type: "heading1", text: "Pods" });
  });

  it("replaces an existing note with the same videoId instead of duplicating", async () => {
    const repo = new Repo(memoryStore());
    await importPlaylistBundle(repo, bundle([okItem({ markdown: "# Old\n\nold" })]));
    const first = (await repo.listNotes())[0];

    const res = await importPlaylistBundle(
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

  it("clears derived study material when replacing a note", async () => {
    const repo = new Repo(memoryStore());
    await importPlaylistBundle(repo, bundle([okItem()]));
    const noteId = (await repo.listNotes())[0].id;
    await repo.putCards([
      {
        id: "c1",
        noteId,
        front: "q",
        back: "a",
        topic: "t",
        due: 0,
        stability: 0,
        difficulty: 0,
        reps: 0,
        lapses: 0,
        state: "new",
      },
    ]);
    expect(await repo.cardsFor(noteId)).toHaveLength(1);

    await importPlaylistBundle(repo, bundle([okItem({ markdown: "# New\n\nnew" })]));
    const newNoteId = (await repo.listNotes())[0].id;
    expect(await repo.cardsFor(noteId)).toHaveLength(0); // old note's cards gone
    expect(await repo.cardsFor(newNoteId)).toHaveLength(0); // fresh note has none yet
  });

  it("skips non-ok items and items with empty markdown", async () => {
    const repo = new Repo(memoryStore());
    const res = await importPlaylistBundle(
      repo,
      bundle([
        okItem({ videoId: "a" }),
        okItem({ videoId: "b", status: "skipped", markdown: "" }),
        okItem({ videoId: "c", markdown: "   " }),
      ]),
    );
    expect(res).toMatchObject({ imported: 1, skipped: 2 });
    expect(await repo.listNotes()).toHaveLength(1);
  });

  it("rejects a bundle of the wrong kind", async () => {
    const repo = new Repo(memoryStore());
    await expect(
      importPlaylistBundle(repo, { version: 1, kind: "something-else", items: [] } as PlaylistBundle),
    ).rejects.toThrow();
  });

  it("isPlaylistBundle guards structure", () => {
    expect(isPlaylistBundle(bundle([]))).toBe(true);
    expect(isPlaylistBundle({ kind: "nope", items: [] })).toBe(false);
    expect(isPlaylistBundle(null)).toBe(false);
    expect(isPlaylistBundle({ kind: BUNDLE_KIND })).toBe(false);
  });
});
