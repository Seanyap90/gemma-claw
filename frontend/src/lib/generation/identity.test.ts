import { describe, expect, it } from "vitest";
import type { Block, Flashcard } from "../types";
import {
  blockStableKeyFor,
  cardStableKeys,
  duplicateStableKeys,
  genHashFor,
  stampGeneratedBlocks,
  stampGeneratedCards,
} from "./identity";

const block = (over: Partial<Block> = {}): Block => ({
  id: "b1",
  type: "paragraph",
  text: "Plants convert light into energy.",
  ...over,
});

const card = (over: Partial<Flashcard> = {}): Flashcard => ({
  id: "c1",
  noteId: "n1",
  front: "Q?",
  back: "A.",
  topic: "General",
  due: 0,
  stability: 0,
  difficulty: 0,
  reps: 0,
  lapses: 0,
  state: "new",
  ...over,
});

describe("genHashFor — what counts as an edit (I-NC18)", () => {
  it("is stable for identical content", () => {
    expect(genHashFor(block())).toBe(genHashFor(block()));
  });

  it("changes when the text changes", () => {
    expect(genHashFor(block())).not.toBe(genHashFor(block({ text: "Other." })));
  });

  it("changes when the block type changes", () => {
    // A user converting a paragraph to a bullet HAS edited it; the operator
    // chose type+text precisely so this is not invisible.
    expect(genHashFor(block())).not.toBe(
      genHashFor(block({ type: "bullet" })),
    );
  });

  it("does NOT change when a todo is ticked (I-NC10: todo state is user state)", () => {
    // The trap this test exists for: hashing `checked` would make ticking a
    // checkbox read as a content edit, and every regeneration would then stop
    // to ask about a block nobody touched.
    const todo = block({ type: "todo", text: "Water the plants", checked: false });
    const ticked: Block = { ...todo, checked: true };
    expect(genHashFor(todo)).toBe(genHashFor(ticked));
  });

  it("does NOT change when provenance is attached", () => {
    // Frame enrichment recomputes provenance against the live digest. If that
    // fed the hash, a reindex would look like a user edit and I-NC18 would
    // freeze the block against regeneration permanently.
    expect(genHashFor(block())).toBe(
      genHashFor({
        ...block(),
        sourceId: "abc",
        contentType: "transcript",
        chunkIndex: 4,
        verbatim: true,
      } as Block),
    );
  });

  it("does not collide across the type/text boundary", () => {
    // "paragraph" + "a\nb" must not hash the same as "paragraph\na" + "b".
    expect(genHashFor({ type: "paragraph", text: "a\nb" } as Block)).not.toBe(
      genHashFor({ type: "paragraph\na" as Block["type"], text: "b" } as Block),
    );
  });
});

describe("blockStableKeyFor — I-NC19's two branches", () => {
  it("uses the provenance triple when verbatim", () => {
    const blocks = [
      block({ sourceId: "abc", contentType: "transcript", chunkIndex: 7, verbatim: true }),
    ];
    expect(blockStableKeyFor(blocks, 0)).toBe("abc:transcript:7");
  });

  it("uses chunk 0, which is a real chunk and not a falsy absence", () => {
    const blocks = [
      block({ sourceId: "abc", contentType: "transcript", chunkIndex: 0, verbatim: true }),
    ];
    expect(blockStableKeyFor(blocks, 0)).toBe("abc:transcript:0");
  });

  it("falls back to heading-path + ordinal when verbatim is false", () => {
    const blocks = [
      block({ id: "h", type: "heading1", text: "Overview" }),
      block({ id: "p", sourceId: "abc", contentType: "transcript", chunkIndex: 7, verbatim: false }),
    ];
    expect(blockStableKeyFor(blocks, 1)).toBe("Overview#0");
  });

  it("falls back when the triple is incomplete even though verbatim is true", () => {
    // provenanceFor returns {sourceId, verbatim:false} with no chunk key for
    // synthesized text; a half-resolved triple must not produce a half key.
    const blocks = [
      block({ id: "h", type: "heading1", text: "Overview" }),
      block({ id: "p", sourceId: "abc", verbatim: true }),
    ];
    expect(blockStableKeyFor(blocks, 1)).toBe("Overview#0");
  });
});

describe("duplicateStableKeys — the collision P3-5 must not assume away", () => {
  it("reports nothing for distinct keys", () => {
    const blocks = [block({ id: "a", text: "one" }), block({ id: "b", text: "two" })];
    expect(duplicateStableKeys(blocks)).toEqual([]);
  });

  /* Regression test for the P3-2b FINDING, now fixed in
     cko/blockProvenance.ts (see stableKeyFor/headingKeyFor there): a heading
     used to resolve to itself via headingPathFor and its ordinal loop
     terminated immediately, so a heading and the first block beneath it got
     the SAME key -- systematically, on every note's first heading. Headings
     now key into a separate `#H<n>` numberspace that a content key's plain-
     digit ordinal can never match. */
  it("a heading no longer collides with the first block under it", () => {
    const blocks = [
      block({ id: "h", type: "heading1", text: "Overview" }),
      block({ id: "a", text: "one" }),
      block({ id: "b", text: "two" }),
    ];
    expect(blockStableKeyFor(blocks, 0)).toBe("Overview#H0");
    expect(blockStableKeyFor(blocks, 1)).toBe("Overview#0");
    expect(duplicateStableKeys(blocks)).toEqual([]);
  });

  /* Second half of the same FINDING, now fixed: a heading's ordinal used to
     count backwards until the PREVIOUS heading, so it encoded how many
     blocks the previous section had, and inserting one paragraph into
     section 1 renamed section 2's heading key. The ordinal now counts only
     headings before it, so it is unaffected by content insertions anywhere
     before it. */
  it("a heading's own key no longer depends on the previous section's length", () => {
    const withOne = [
      block({ id: "h1", type: "heading1", text: "Overview" }),
      block({ id: "a", text: "one" }),
      block({ id: "h2", type: "heading2", text: "Details" }),
    ];
    const withTwo = [
      block({ id: "h1", type: "heading1", text: "Overview" }),
      block({ id: "a", text: "one" }),
      block({ id: "a2", text: "inserted" }),
      block({ id: "h2", type: "heading2", text: "Details" }),
    ];
    expect(blockStableKeyFor(withOne, 2)).toBe("Details#H1");
    expect(blockStableKeyFor(withTwo, 3)).toBe("Details#H1");
  });

  it("detects two blocks quoting the same chunk verbatim", () => {
    const prov = { sourceId: "abc", contentType: "transcript", chunkIndex: 7, verbatim: true };
    const blocks = [block({ id: "a", ...prov }), block({ id: "b", text: "other", ...prov })];
    expect(duplicateStableKeys(blocks)).toEqual(["abc:transcript:7"]);
  });

  it("detects two sections sharing a heading", () => {
    const blocks = [
      block({ id: "h1", type: "heading1", text: "Overview" }),
      block({ id: "a", text: "one" }),
      block({ id: "h2", type: "heading1", text: "Overview" }),
      block({ id: "b", text: "two" }),
    ];
    expect(duplicateStableKeys(blocks)).toContain("Overview#0");
  });
});

describe("stampGeneratedBlocks", () => {
  it("stamps every block with a genHash and a stableKey", () => {
    const out = stampGeneratedBlocks([
      block({ id: "h", type: "heading1", text: "Overview" }),
      block({ id: "p" }),
    ]);
    expect(out.every((b) => !!b.genHash && !!b.stableKey)).toBe(true);
  });

  it("never overwrites an existing genHash", () => {
    // genHash records what the model produced. Re-stamping an edited block
    // would erase the evidence that it was edited, which is the one thing
    // I-NC10's confirmation prompt depends on.
    const out = stampGeneratedBlocks([block({ genHash: "original", text: "edited by user" })]);
    expect(out[0].genHash).toBe("original");
  });

  it("does refresh stableKey, which is positional and can move", () => {
    const out = stampGeneratedBlocks([
      block({ id: "h", type: "heading1", text: "Overview" }),
      block({ id: "p", stableKey: "Stale#9" }),
    ]);
    expect(out[1].stableKey).toBe("Overview#0");
  });

  it("leaves the rest of the block untouched", () => {
    const original = block({ checked: false, emoji: "🌱" });
    const [out] = stampGeneratedBlocks([original]);
    expect({ ...out, genHash: undefined, stableKey: undefined }).toEqual({
      ...original,
      genHash: undefined,
      stableKey: undefined,
    });
  });
});

describe("cardStableKeys — I-NC9 identity that survives a model rerun", () => {
  it("keys on the provenance triple, not on wording", () => {
    // The point of AC-10: a reworded card from the same chunk still matches,
    // so its FSRS history is not retired.
    const prov = { sourceId: "abc", contentType: "transcript", chunkIndex: 7 };
    const [before] = cardStableKeys([card({ front: "What?", ...prov })]);
    const [after] = cardStableKeys([card({ front: "Which one?", ...prov })]);
    expect(before).toBe(after);
    expect(before).toBe("abc:transcript:7#0");
  });

  it("disambiguates multiple cards from one chunk by ordinal", () => {
    const prov = { sourceId: "abc", contentType: "transcript", chunkIndex: 7 };
    expect(cardStableKeys([card(prov), card(prov), card(prov)])).toEqual([
      "abc:transcript:7#0",
      "abc:transcript:7#1",
      "abc:transcript:7#2",
    ]);
  });

  it("counts ordinals per triple, not globally", () => {
    expect(
      cardStableKeys([
        card({ sourceId: "abc", contentType: "transcript", chunkIndex: 1 }),
        card({ sourceId: "abc", contentType: "transcript", chunkIndex: 2 }),
        card({ sourceId: "abc", contentType: "transcript", chunkIndex: 1 }),
      ]),
    ).toEqual(["abc:transcript:1#0", "abc:transcript:2#0", "abc:transcript:1#1"]);
  });

  it("returns undefined when the triple did not resolve", () => {
    // I-NC6: absence is a valid state. An unkeyed card is retired rather than
    // replaced, which loses history recoverably instead of misattributing it.
    expect(cardStableKeys([card()])).toEqual([undefined]);
    expect(cardStableKeys([card({ sourceId: "abc" })])).toEqual([undefined]);
  });

  it("treats chunk 0 as a real chunk", () => {
    expect(
      cardStableKeys([card({ sourceId: "abc", contentType: "transcript", chunkIndex: 0 })]),
    ).toEqual(["abc:transcript:0#0"]);
  });
});

describe("stampGeneratedCards", () => {
  it("adds stableKey where the triple resolved and no key otherwise", () => {
    const [keyed, unkeyed] = stampGeneratedCards([
      card({ id: "a", sourceId: "abc", contentType: "transcript", chunkIndex: 7 }),
      card({ id: "b" }),
    ]);
    expect(keyed.stableKey).toBe("abc:transcript:7#0");
    expect(unkeyed).not.toHaveProperty("stableKey");
  });

  it("never writes scheduling fields (I-NC9)", () => {
    const reviewed = card({
      sourceId: "abc",
      contentType: "transcript",
      chunkIndex: 7,
      reps: 5,
      lapses: 1,
      stability: 4.400000000000002,
      difficulty: 6.1,
      due: 1_770_000_000_000,
      lastReview: 1_760_000_000_000,
      state: "review",
    });
    const [out] = stampGeneratedCards([reviewed]);
    expect({ ...out, stableKey: undefined }).toEqual({ ...reviewed, stableKey: undefined });
  });
});
