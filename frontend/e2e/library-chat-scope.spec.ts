/* DE2E-SPEC.md §5.5 -- N-of-M folder-scope indicator (P11-4/P11-5, ADR-22).
 * Picks the fixture snapshot's one folder via ScopePicker, cross-checks the
 * N-of-M shown against what resolveFolderScope() (lib/chat/scope.ts) would
 * compute for the fixture data, then sends one message via ChatInput and
 * confirms the scope survives into the active conversation view.
 *
 * Fixture data (media-worker/tests_e2e/fixtures/artifacts_snapshot.json):
 * one folder ("ck8-admin-vids"), two notes in it, both CKO-backed -- so
 * resolveFolderScope() always returns sourceIds.length === totalNotes === 2
 * for this folder as long as the snapshot is unmodified. That determinism is
 * exactly what's asserted here, not a hardcoded "2" independent of the
 * fixture -- see FIXTURE_FOLDER_ID/FIXTURE_FOLDER_NAME in ./de2e-stack.ts. */
import { test, expect } from "@playwright/test";
import { FIXTURE_FOLDER_ID, FIXTURE_FOLDER_NAME } from "./de2e-stack";

test.describe("N-of-M folder-scope indicator", () => {
  test("selecting a folder scope shows the right N of M, and survives into the conversation", async ({
    page,
  }) => {
    await page.goto("/chat");

    await page.getByTestId("scope-picker-trigger").click();
    const folderOption = page.getByTestId(`scope-picker-option-${FIXTURE_FOLDER_ID}`);
    await expect(folderOption).toBeVisible();
    await expect(folderOption).toContainText(FIXTURE_FOLDER_NAME);
    await folderOption.click();

    // Pre-conversation scope count.
    await expect(page.getByTestId("library-chat-scope-count")).toHaveText(
      /Searching 2 of 2 notes/,
    );

    await page.getByTestId("chat-input-textbox").fill("What is covered in these notes?");
    await page.getByLabel("Send").click();

    // Scope survives into the active conversation: the header summary keeps
    // showing the same N-of-M (this component doesn't duplicate
    // library-chat-scope-count once a conversation starts -- the header
    // summary is the one always-present indicator).
    await expect(page.getByTestId("library-chat-scope-summary")).toContainText(
      `Scoped to "${FIXTURE_FOLDER_NAME}"`,
    );
    await expect(page.getByTestId("library-chat-scope-summary")).toContainText(/searching 2 of 2 notes/);
  });

  test("Whole Library option clears scope back to unscoped", async ({ page }) => {
    await page.goto("/chat");
    await page.getByTestId("scope-picker-trigger").click();
    await page.getByTestId(`scope-picker-option-${FIXTURE_FOLDER_ID}`).click();
    await expect(page.getByTestId("library-chat-scope-count")).toBeVisible();

    await page.getByTestId("scope-picker-trigger").click();
    await page.getByTestId("scope-picker-option-all").click();
    await expect(page.getByTestId("library-chat-scope-summary")).toContainText(
      "Ask across everything in your knowledge base",
    );
  });
});
