import { describe, expect, it } from "vitest";
import type { Block, Flashcard } from "../types";
import { genHashFor, stampGeneratedBlocks, stampGeneratedCards } from "./identity";
import { classifyBlock, mergeBlocks, mergeCards, regenerationNeedsConfirmation } from "./regenerate";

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

describe("classifyBlock", () => {
  it("no genHash -> user-authored", () => {
    expect(classifyBlock(block())).toBe("user-authored");
  });

  it("genHash matches current content -> generated-untouched", () => {
    const b = block({ genHash: genHashFor(block()) });
    expect(classifyBlock(b)).toBe("generated-untouched");
  });

  it("genHash predates an edit -> generated-then-edited", () => {
    const original = block({ text: "Original." });
    const edited = { ...original, genHash: genHashFor(original), text: "Edited." };
    expect(classifyBlock(edited)).toBe("generated-then-edited");
  });
});

describe("regenerationNeedsConfirmation", () => {
  it("false when every block is generated-untouched or absent", () => {
    const gen = stampGeneratedBlocks([block()])[0];
    expect(regenerationNeedsConfirmation([gen])).toBe(false);
  });

  it("false for a hand-written block alone (AC-18: no prompt for it)", () => {
    expect(regenerationNeedsConfirmation([block()])).toBe(false);
  });

  it("true when a generated block was edited (AC-11)", () => {
    const gen = stampGeneratedBlocks([block({ text: "Original." })])[0];
    const edited = { ...gen, text: "Edited." };
    expect(regenerationNeedsConfirmation([edited])).toBe(true);
  });
});

describe("mergeBlocks", () => {
  it("AC-17: an edited block is preserved, an untouched sibling is replaced", () => {
    const oldBlocks = stampGeneratedBlocks([
      block({ id: "h", type: "heading1", text: "Overview" }),
      block({ id: "a", text: "Old paragraph A." }),
      block({ id: "b", text: "Old paragraph B." }),
    ]);
    // The user edits block "a" after generation.
    const edited = oldBlocks.map((b) => (b.id === "a" ? { ...b, text: "User-edited A." } : b));

    const newBlocks = [
      block({ id: "h2", type: "heading1", text: "Overview" }),
      block({ id: "a2", text: "Freshly generated A." }),
      block({ id: "b2", text: "Freshly generated B." }),
    ];

    const merged = mergeBlocks(edited, newBlocks);
    expect(merged.map((b) => b.text)).toEqual([
      "Overview",              // heading: untouched, replaced by new
      "User-edited A.",        // edited block: preserved verbatim
      "Freshly generated B.",  // untouched sibling: replaced
    ]);
  });

  it("AC-18: a hand-written block added to a generated note survives, with no matching new key", () => {
    const oldBlocks = [
      ...stampGeneratedBlocks([
        block({ id: "h", type: "heading1", text: "Overview" }),
        block({ id: "a", text: "Generated A." }),
      ]),
      block({ id: "handwritten", text: "A note the user typed themselves." }), // no genHash
    ];
    const newBlocks = [
      block({ id: "h2", type: "heading1", text: "Overview" }),
      block({ id: "a2", text: "Freshly generated A." }),
    ];

    const merged = mergeBlocks(oldBlocks, newBlocks);
    expect(merged.map((b) => b.text)).toEqual([
      "Overview",
      "Freshly generated A.",
      "A note the user typed themselves.", // survives, appended
    ]);
  });

  it("generated-untouched blocks are fully replaced end to end", () => {
    const oldBlocks = stampGeneratedBlocks([
      block({ id: "h", type: "heading1", text: "Overview" }),
      block({ id: "a", text: "Old A." }),
    ]);
    const newBlocks = [
      block({ id: "h2", type: "heading1", text: "Overview" }),
      block({ id: "a2", text: "New A." }),
    ];
    expect(mergeBlocks(oldBlocks, newBlocks).map((b) => b.text)).toEqual(["Overview", "New A."]);
  });

  it("a block with an ambiguous (duplicate) old key is never silently dropped", () => {
    // Two sections sharing a heading text -- both first-children key to the
    // same "Overview#0" (see identity.test.ts's own duplicate-key test).
    const oldBlocks = [
      block({ id: "h1", type: "heading1", text: "Overview" }),
      { ...block({ id: "a", text: "First edit." }), genHash: "stale-hash" }, // generated-then-edited
      block({ id: "h2", type: "heading1", text: "Overview" }),
      { ...block({ id: "b", text: "Second edit." }), genHash: "stale-hash" }, // generated-then-edited
    ];
    const newBlocks = [
      block({ id: "h3", type: "heading1", text: "Overview" }),
      block({ id: "c", text: "Fresh content." }),
    ];
    const merged = mergeBlocks(oldBlocks, newBlocks);
    expect(merged.map((b) => b.text)).toContain("First edit.");
    expect(merged.map((b) => b.text)).toContain("Second edit.");
  });
});

describe("mergeCards", () => {
  const triple = { sourceId: "src1", contentType: "transcript" as const, chunkIndex: 4, verbatim: true };

  it("AC-10: scheduling survives regeneration for a matched card", () => {
    const [oldCard] = stampGeneratedCards([card({ id: "old", front: "Old front?", ...triple })]);
    const reviewed: Flashcard = { ...oldCard, due: 12345, stability: 9, difficulty: 3, reps: 5, lapses: 1, lastReview: 999, state: "review" };

    const newCards = [card({ id: "new", front: "New front?", back: "New back.", ...triple })];
    const merged = mergeCards([reviewed], newCards);

    expect(merged).toHaveLength(1);
    expect(merged[0].front).toBe("New front?"); // content: from the new generation
    expect(merged[0].id).toBe("old");
    expect(merged[0]).toMatchObject({ due: 12345, stability: 9, difficulty: 3, reps: 5, lapses: 1, lastReview: 999, state: "review" });
  });

  it("retires an unmatched old card instead of deleting it", () => {
    const [oldCard] = stampGeneratedCards([card({ id: "old", ...triple })]);
    const merged = mergeCards([oldCard], []);
    expect(merged).toHaveLength(1);
    expect(merged[0].id).toBe("old");
    expect(merged[0].retiredAt).toBeTypeOf("number");
  });

  it("retires a card whose triple never resolved (no stableKey)", () => {
    const unkeyed = card({ id: "unkeyed" }); // no sourceId/contentType/chunkIndex
    const merged = mergeCards([unkeyed], []);
    expect(merged[0].retiredAt).toBeTypeOf("number");
  });

  it("a new unmatched card is added as-is", () => {
    const merged = mergeCards([], [card({ id: "brand-new", ...triple })]);
    expect(merged).toHaveLength(1);
    expect(merged[0].retiredAt).toBeUndefined();
  });

  it("re-matching un-retires a previously retired card", () => {
    const [oldCard] = stampGeneratedCards([card({ id: "old", ...triple })]);
    const retired = { ...oldCard, retiredAt: Date.now() - 1000 };
    const newCards = [card({ id: "new", ...triple })];
    const merged = mergeCards([retired], newCards);
    expect(merged[0].retiredAt).toBeUndefined();
  });
});
