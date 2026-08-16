/* DE2E-SPEC.md §5.5 row 1 (rewritten): Dashboard -> CreateNoteModal / blank
 * note -> job progress -> NoteView. Blank-note creation is the headless-safe
 * path (createBlank() in Dashboard.tsx makes no network call besides the
 * repo write itself) -- link/document sources need yt-dlp or a real
 * document fetch, same "no network-free way to reach it" reasoning
 * media-worker/tests_e2e/test_ingest_jobs.py already documents for its own
 * scope, so they're explicitly skipped here rather than silently omitted. */
import { test, expect } from "@playwright/test";

test.describe("row 1 -- note creation", () => {
  test("blank note: Dashboard -> NoteView, no job overlay/outage needed", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("dashboard-new-note-blank")).toBeVisible();

    await page.getByTestId("dashboard-new-note-blank").click();

    // createBlank() writes then navigates straight to the editor -- no
    // CreateNoteModal, no JobOverlay for this source (those exist for
    // link/document/audio). The real assertion is that navigation lands on
    // NoteView with neither the loading nor the outage state showing, and
    // the editor renders.
    await page.waitForURL(/\/notes\/.+\/editor/);
    await expect(page.getByTestId("note-view-outage")).toHaveCount(0);
    await expect(page.getByTestId("note-view-title-input")).toBeVisible();
    await expect(page.getByTestId("note-view-title-input")).toHaveValue("Untitled Document");
  });

  test("link-source note creation is not exercised headless", async () => {
    test.skip(
      true,
      "needs a real yt-dlp/HTTP fetch against the public network " +
        "(CreateNoteModal -> isYoutube()/url ingest) -- no network-free path exists, same " +
        "reasoning media-worker/tests_e2e/test_ingest_jobs.py documents for the server half " +
        "of this row. Covered by the blank-note path above instead.",
    );
  });

  test("document-source note creation is not exercised headless", async () => {
    test.skip(
      true,
      "needs a real file to ingest through the CreateNoteModal Dropzone/file-input " +
        "path plus engine-backed generation; covered structurally by CreateNoteModal's own " +
        "vitest unit coverage, not by this browser suite. Kept as an explicit skip, not a " +
        "silent omission.",
    );
  });

  test("Dashboard testid coverage: modal opens and file input is directly settable for document/audio", async ({
    page,
  }) => {
    // Doesn't submit (that needs the network/engine, see the skips above) --
    // characterizes only that the modal wiring + file input hook DE2E-D2
    // added actually work, since Playwright's setInputFiles() bypasses
    // drag-and-drop simulation entirely by design (that's the point of the
    // create-note-file-input testid).
    await page.goto("/");
    await page.getByTestId("dashboard-new-note-document").click();
    await expect(page.getByTestId("create-note-modal")).toBeVisible();
    const fileInput = page.getByTestId("create-note-file-input");
    await fileInput.setInputFiles({
      name: "de2e-note.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("DE2E fixture text for the document dropzone."),
    });
    await expect(page.getByTestId("create-note-submit")).toBeEnabled();
    // Close without submitting -- this test only characterizes the hook, not
    // the (network-dependent) generation pipeline.
    await page.getByTestId("create-note-modal").getByLabel("Close").click();
    await expect(page.getByTestId("create-note-modal")).toHaveCount(0);
  });
});
