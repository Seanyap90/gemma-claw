/* DE2E-SPEC.md §5.5 row 3 (amended): note formation reaching NoteView needs
 * a real model call (A-model tier, I-DE4 -- structural assertions only,
 * never prose). Gated on DE2E_GPU, set only once an operator has confirmed
 * `tools/e2e_stack.sh up-gpu` is actually healthy AND reachable from the
 * frontend process (docker-compose.e2e.yml's gpu profile now publishes
 * llama-server at 127.0.0.1:${DE2E_LLAMA_PORT:-18080}, wired into
 * playwright.config.ts's LLAMA_SERVER_URL when DE2E_GPU=1).
 *
 * Uses a "document" (.pdf upload) source, not "link" or a .txt upload:
 * - CreateNoteModal's link path does a same-origin-unproxied `fetch(url)`
 *   straight from the browser (src/lib/ingest/url.ts), which is blocked by
 *   the target site's CORS policy for any real external URL -- a browser
 *   security constraint, not something fixable from this repo's test infra.
 * - A .txt/.md upload hits a real, pre-existing product bug (dates to the
 *   original P0.5 transfer, unrelated to DE2E): CreateNoteModal.tsx's
 *   `kindForFile()` maps those extensions to `kind: "text"`, but
 *   `ingest/index.ts`'s "text" branch reads `input.text` -- which
 *   CreateNoteModal never populates for a file upload (only `input.file` is
 *   set) -- so it always ingests an empty string ("No readable content
 *   found."). Product code is off-limits to this suite (I-DE1), so this test
 *   avoids the bug rather than characterizing it as a false failure.
 * - .pdf and .docx are the two kinds whose ingest functions actually read
 *   the file's bytes (`ingestPdf`/`ingestDocx`). A tiny valid PDF is
 *   constructed by hand below (byte offsets computed at build time, not
 *   hardcoded) rather than depending on a docx-writing library the frontend
 *   doesn't otherwise have as a dependency. */
import { test, expect } from "@playwright/test";

/** A minimal, valid single-page PDF containing one line of extractable text,
 * built as raw bytes so this test has no binary-fixture-file dependency.
 * xref offsets are computed from the actual accumulated byte length of each
 * object as it's appended, not hand-counted, so this stays correct if the
 * object bodies above are ever edited. */
function buildMinimalPdf(text: string): Buffer {
  const stream = `BT /F1 18 Tf 20 100 Td (${text}) Tj ET`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 300 144] /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    `<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`,
  ];

  let body = "%PDF-1.4\n";
  const offsets: number[] = [];
  objects.forEach((content, i) => {
    offsets.push(body.length);
    body += `${i + 1} 0 obj\n${content}\nendobj\n`;
  });

  const xrefStart = body.length;
  let xref = `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const off of offsets) {
    xref += `${String(off).padStart(10, "0")} 00000 n \n`;
  }
  body += xref;
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefStart}\n%%EOF`;

  return Buffer.from(body, "ascii");
}

test.skip(
  process.env.DE2E_GPU !== "1",
  "needs the GPU stack (tools/e2e_stack.sh up-gpu) plus a real model reachable from " +
    "this process via LLAMA_SERVER_URL -- unset in this environment.",
);

test.describe("row 3 -- note formation (model-dependent)", () => {
  test("document source generates a note that lands on NoteView", async ({ page }) => {
    // Default Playwright test timeout (30s) is shorter than the 120s
    // waitForURL below needs for a real model call -- bump it so the inner
    // timeout can actually be honored instead of the whole test aborting first.
    test.setTimeout(150_000);
    await page.goto("/");
    await page.getByTestId("dashboard-new-note-document").click();
    await expect(page.getByTestId("create-note-modal")).toBeVisible();
    await page.getByTestId("create-note-file-input").setInputFiles({
      name: "de2e-fixture.pdf",
      mimeType: "application/pdf",
      buffer: buildMinimalPdf("DE2E row 3 fixture note."),
    });
    await page.getByTestId("create-note-submit").click();

    await expect(page.getByTestId("dashboard-job-overlay")).toBeVisible();
    await page.waitForURL(/\/notes\/.+\/editor/, { timeout: 120_000 });
    await expect(page.getByTestId("note-view-outage")).toHaveCount(0);
    await expect(page.getByTestId("note-view-title-input")).toBeVisible();
    // Structural only (I-DE4) -- never assert on generated title/content text.
    await expect(page.getByTestId("note-view-title-input")).not.toHaveValue("");
  });
});
