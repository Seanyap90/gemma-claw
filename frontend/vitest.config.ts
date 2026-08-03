import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "node",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    setupFiles: ["./src/test/setup.ts"],
    // Vitest 4 removed environmentMatchGlobs (silently ignored here rather
    // than erroring, until P0.5-1's first .test.tsx file hit `document is
    // not defined`) -- .test.tsx files now opt into jsdom with a per-file
    // `// @vitest-environment jsdom` docblock instead.
    coverage: {
      provider: "v8",
      include: ["src/lib/**"],
    },
  },
});
