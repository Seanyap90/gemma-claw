/**
 * ADR-28 boundary guard: nothing outside `src/lib/learning/**` may import
 * from `src/lib/learning/**`, and code inside `src/lib/learning/**` may
 * import substrate but not vice versa. Encodes decoupling invariant #1
 * (`DECOUPLING-IMPLEMENTATION.md`) extended to the flashcards vertical.
 *
 * Passes trivially in Phase 0 (learning/ has no exportable API yet); stays
 * green through Phase 1 (fsrs, FlashcardsView, `Flashcard` type move in) and
 * Phase 2 (registries replace the substrate's hardcoded flashcard hooks).
 *
 * There is no ESLint in this project (see `package.json`), so the boundary
 * is enforced by this vitest suite — a project-owned lint. The ESLint rule
 * `no-restricted-imports` referenced in `FLASHCARDS-BACKEND-SEPARATION.md`
 * §Phase 0-2 maps onto this test one-to-one.
 *
 * `TRANSITIONAL_IMPORTERS` is the risk-mitigation valve
 * `FLASHCARDS-BACKEND-SEPARATION.md` §6 authorizes: mechanical Phase 1 moves
 * leave a small set of substrate call sites still naming the vertical
 * directly, which Phase 2 registries invert one by one. Each entry names the
 * Phase 2 item that removes it, so the allow-list shrinks to empty as
 * Phase 2 lands.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const FRONTEND_SRC = resolve(__dirname, "..", "..");
const LEARNING_DIR = resolve(__dirname);

function walk(dir: string, acc: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, acc);
    else if (/\.(ts|tsx)$/.test(name)) acc.push(p);
  }
  return acc;
}

const IMPORT_RE = /(?:from|import)\s+["']([^"']+)["']/g;

function resolvesInto(target: string, fromFile: string, spec: string): boolean {
  if (spec.startsWith(".")) {
    const abs = resolve(fromFile, "..", spec);
    return abs === target || abs.startsWith(target + "/") || abs.startsWith(target + ".");
  }
  return spec.includes("lib/learning");
}

const TRANSITIONAL_IMPORTERS = new Set<string>([
  // The learning-vertical bootstrap (spec §5 acceptance): a single import in
  // the substrate app entry point that wires the vertical's registrations
  // into substrate registries. Deleting src/lib/learning/ breaks compilation
  // HERE and nowhere deeper — that is the extraction-readiness test the
  // spec requires. This is the one permanent allow-list entry, not
  // transitional.
  "main.tsx",
  // Test-time twin of main.tsx: vitest doesn't run main.tsx, so the setup
  // file imports the vertical bootstrap so tests see the same wired-up
  // registrations. Same rationale as main.tsx; not transitional.
  "test/setup.ts",
  // regenerateNote's card branch still calls mergeCards + newCardState
  // directly. Removed by the 2-1 partial (card helpers off Repo, into
  // learning/cards.ts) — deferred within Phase 2 because the alternative
  // (a card-regeneration handler registry with one registrant) fails the
  // spec §6 "one-registrant = decoration" test.
  "lib/generation/regenerateNote.ts",
]);

describe("ADR-28 boundary — src/lib/learning/", () => {
  it("nothing outside src/lib/learning/ imports from src/lib/learning/ (except transitional Phase-1 importers)", () => {
    const offenders: Array<{ file: string; import: string }> = [];
    for (const file of walk(FRONTEND_SRC)) {
      if (file === LEARNING_DIR || file.startsWith(LEARNING_DIR + "/")) continue;
      const rel = relative(FRONTEND_SRC, file);
      if (TRANSITIONAL_IMPORTERS.has(rel)) continue;
      const text = readFileSync(file, "utf-8");
      IMPORT_RE.lastIndex = 0;
      for (let m; (m = IMPORT_RE.exec(text)); ) {
        if (resolvesInto(LEARNING_DIR, file, m[1])) {
          offenders.push({ file: rel, import: m[1] });
        }
      }
    }
    expect(offenders).toEqual([]);
  });
});
