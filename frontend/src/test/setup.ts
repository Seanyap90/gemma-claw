import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
// Wires learning-vertical registrations (renderers, snapshot contributor,
// view rail) into the substrate registries so tests see the same wired-up
// state the production app does at main.tsx. Side-effect import.
// ADR-28 / FLASHCARDS-BACKEND-SEPARATION.md Phase 2.
import "../lib/learning";
// Registers toBeInTheDocument() and friends on vitest's `expect`. Never
// imported anywhere in this codebase before P0.5-1's first .test.tsx file,
// so it silently didn't exist -- observed as an "Invalid Chai property"
// failure that only appeared inconsistently depending on test/worker order.
import "@testing-library/jest-dom/vitest";

// @testing-library/react's automatic cleanup only registers itself against a
// *global* afterEach (Jest provides one; this project's vitest.config.ts
// doesn't set `globals: true`, so `import { afterEach }` per file is the
// convention here too) -- wire it explicitly so component renders don't leak
// between tests within a file.
afterEach(() => {
  cleanup();
});
