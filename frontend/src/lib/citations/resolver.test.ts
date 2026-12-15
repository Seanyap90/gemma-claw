import { describe, expect, it } from "vitest";
import { editDistance, nearMiss } from "./resolver";

const KNOWN = ["3xraEGGQJDY", "Q9fHJLSyd7Q", "ZqGDdETii8c", "art-3681ecf24bb3b106", "pdfb-78a06ff670b0d6f7"];

describe("nearMiss (a mistyped id)", () => {
  it("counts edits", () => {
    expect(editDistance("kitten", "sitting")).toBe(3);
    expect(editDistance("abc", "abc")).toBe(0);
  });
  it("resolves a one- or two-letter slip to the one id it must mean", () => {
    expect(nearMiss("3xraEGGQJDy", KNOWN)).toBe("3xraEGGQJDY");
    expect(nearMiss("3xraEGGQJJDY", KNOWN)).toBe("3xraEGGQJDY");
    expect(nearMiss("3xraEGGQQDY", KNOWN)).toBe("3xraEGGQJDY");
  });
  it("does not guess when nothing is close, when it is too short, or when two ids are equally close", () => {
    expect(nearMiss("totally-other-id", KNOWN)).toBeNull();
    expect(nearMiss("abc", ["abd"])).toBeNull();
    expect(nearMiss("AAAAAAAAAAB", ["AAAAAAAAAAC", "AAAAAAAAAAD"])).toBeNull();
  });
  it("accepts the nearest of several candidates only when it is strictly nearer", () => {
    expect(nearMiss("AAAAAAAAAAB", ["AAAAAAAAAAB".replace("B", "C"), "AAAAAAAAXXC"])).toBe("AAAAAAAAAAC");
  });
});
