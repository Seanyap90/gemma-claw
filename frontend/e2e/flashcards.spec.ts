/* DE2E-SPEC.md §5.5 row 7 (as row 3): flashcard generation needs a real
 * model call. `fsrs.ts` is pure and already unit-tested (vitest) -- this
 * journey only characterizes the browser wiring around it: generate ->
 * counters/flip/rate -> "Study again". Structural assertions only, never
 * generated card text (I-DE4). Same DE2E_GPU gate and networking caveat as
 * note-formation.spec.ts -- see that file's header comment. */
import { test, expect } from "@playwright/test";
import { FIXTURE_NOTE_ID_VISUAL } from "./de2e-stack";

test.skip(
  process.env.DE2E_GPU !== "1",
  "needs the GPU stack (tools/e2e_stack.sh up-gpu) plus a real model reachable from " +
    "this process -- unset in this environment. See note-formation.spec.ts's header " +
    "comment for the current frontend/llama-server networking gap.",
);

test.describe("row 7 -- flashcards (model-dependent)", () => {
  test("generate -> flip -> rate -> counts update", async ({ page }) => {
    // Default Playwright test timeout (30s) is shorter than the 120s
    // flashcards-card-counter wait below needs for a real model call -- bump it
    // so the inner timeout can actually be honored instead of the whole test
    // aborting first.
    test.setTimeout(150_000);
    // Uses the committed fixture note directly (artifacts_snapshot.json) --
    // no Dashboard-row testid exists for this (out of the ADR-25 list), so
    // this navigates straight to its flashcards view by id rather than
    // clicking through the note list.
    await page.goto(`/notes/${FIXTURE_NOTE_ID_VISUAL}/flashcards`);

    await expect(page.getByTestId("flashcards-generate")).toBeVisible();
    await page.getByTestId("flashcards-generate").click();
    await expect(page.getByTestId("flashcards-job-progress")).toBeVisible();
    await expect(page.getByTestId("flashcards-card-counter")).toBeVisible({ timeout: 120_000 });

    const newCount = await page.getByTestId("flashcards-count-new").textContent();
    expect(Number(newCount)).toBeGreaterThan(0);

    await page.getByTestId("flashcards-card").click();
    await expect(page.getByTestId("flashcards-card-side")).toHaveText("Answer");
    await page.getByTestId("flashcards-rate-good").click();

    // Either another card counter renders, or the "all caught up" state with
    // Study again does -- both are valid post-rate states.
    const studyAgain = page.getByTestId("flashcards-study-again");
    if (await studyAgain.isVisible().catch(() => false)) {
      await studyAgain.click();
      await expect(page.getByTestId("flashcards-card-counter")).toBeVisible();
    }
  });
});
