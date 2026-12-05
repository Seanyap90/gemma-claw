import { describe, expect, it } from "vitest";
import { capTokens } from "./chunk";

describe("chunk utilities", () => {
  it("capTokens trims to the token budget", () => {
    const text = "x".repeat(1000);
    expect(capTokens(text, 100).length).toBe(400); // 100 tokens * 4
    expect(capTokens("short", 100)).toBe("short");
  });
});
