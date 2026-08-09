import { describe, expect, it } from "vitest";
import { sha256Hex } from "./sha256";

/* Published FIPS 180-4 / NIST CAVP vectors. These are the whole reason a
   hand-rolled hash is acceptable under backlog Rule 1: the algorithm is a
   fixed external standard, so "did I implement it correctly" is a question
   with a published answer rather than a judgement call. */
describe("sha256Hex — NIST vectors", () => {
  it("hashes the empty string", () => {
    expect(sha256Hex("")).toBe(
      "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    );
  });

  it('hashes "abc" (FIPS 180-4 §B.1, one block)', () => {
    expect(sha256Hex("abc")).toBe(
      "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    );
  });

  it("hashes the 56-byte two-block vector (FIPS 180-4 §B.2)", () => {
    // 56 bytes is exactly the padding boundary: the 0x80 + length no longer
    // fit in the first block, so this is the case that catches an off-by-one
    // in the padding calculation.
    expect(
      sha256Hex(
        "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
      ),
    ).toBe("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
  });

  it("hashes the 112-byte multi-block vector", () => {
    expect(
      sha256Hex(
        "abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmn" +
          "hijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu",
      ),
    ).toBe("cf5b16a778af8380036ce59e7b0492370b249b11e8f07a51afac45037afee9d1");
  });

  it("hashes one million 'a' (the long-message vector)", () => {
    expect(sha256Hex("a".repeat(1_000_000))).toBe(
      "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0",
    );
  });
});

describe("sha256Hex — padding boundaries", () => {
  /* Every length from 0..130 exercises each position of the 0x80 byte and both
     sides of the 55/56 and 119/120 block boundaries. Checked structurally
     (64 lowercase hex chars) rather than against 131 published constants --
     the vectors above pin correctness; this pins that no length crashes or
     produces a malformed digest. */
  it("produces a 64-char lowercase hex digest at every length up to 130", () => {
    for (let n = 0; n <= 130; n++) {
      expect(sha256Hex("x".repeat(n))).toMatch(/^[0-9a-f]{64}$/);
    }
  });

  it("differs for inputs straddling the 55/56-byte boundary", () => {
    expect(sha256Hex("x".repeat(55))).not.toBe(sha256Hex("x".repeat(56)));
  });
});

describe("sha256Hex — UTF-8", () => {
  it("hashes non-Latin text by its UTF-8 bytes", () => {
    // Real note text contains these; a UTF-16-code-unit implementation would
    // silently produce a different digest here than a UTF-8 one.
    expect(sha256Hex("你好")).toBe(
      "670d9743542cae3ea7ebe36af56bd53648b0a1126162e78d81a32934a711302e",
    );
  });

  it("hashes an emoji (surrogate pair) consistently", () => {
    expect(sha256Hex("🎉")).toMatch(/^[0-9a-f]{64}$/);
    expect(sha256Hex("🎉")).toBe(sha256Hex("🎉"));
  });

  it("distinguishes strings that differ only outside the BMP", () => {
    expect(sha256Hex("🎉")).not.toBe(sha256Hex("🎊"));
  });
});
