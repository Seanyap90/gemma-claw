import { describe, expect, it } from "vitest";
import { GraduationCap } from "lucide-react";
import { registerNavRoute, navRoutes } from "./navRegistry";

function Dummy() {
  return null;
}

describe("navRegistry", () => {
  it("registers a route and lists it", () => {
    registerNavRoute({ path: "/x-test", label: "X", icon: GraduationCap, Component: Dummy });
    expect(navRoutes().some((r) => r.path === "/x-test")).toBe(true);
  });

  it("is idempotent by path (no duplicate on re-register)", () => {
    registerNavRoute({ path: "/y-test", label: "Y", icon: GraduationCap, Component: Dummy });
    registerNavRoute({ path: "/y-test", label: "Y again", icon: GraduationCap, Component: Dummy });
    expect(navRoutes().filter((r) => r.path === "/y-test")).toHaveLength(1);
  });
});
