/* DE2E-D2 -- shared constants + stack helpers for the Playwright suite.
 * Deliberately mirrors media-worker/tests_e2e/conftest.py's fixture-loading
 * approach (same fixture corpus, same docker-cp technique) rather than
 * inventing a second one -- there is exactly one committed fixture corpus
 * (DE2E-B2), and this is a second consumer of it, not a fork of it. */
import { execFileSync } from "node:child_process";
import { readdirSync, existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export const MEDIA_WORKER_URL =
  process.env.DE2E_MEDIA_WORKER_URL ??
  `http://localhost:${process.env.DE2E_MEDIA_WORKER_PORT ?? 19000}`;
export const MEDIA_WORKER_API_KEY = process.env.DE2E_MEDIA_WORKER_API_KEY ?? "de2e-test-key";
export const CONTAINER_NAME = process.env.DE2E_CONTAINER ?? "gemma-openclaw-e2e-media-worker";

// Same fixture corpus DE2E-B2/DE2E-C3 use (media-worker/tests_e2e/fixtures).
export const FIXTURES_DIR = path.resolve(
  __dirname,
  "../../media-worker/tests_e2e/fixtures",
);
export const VISUAL_SOURCE_ID = "l9_UDSaiFj4";
export const TRANSCRIPT_SOURCE_ID = "srINQe3iB14";
// The fixture snapshot's one folder (artifacts_snapshot.json) -- both fixture
// notes live in it, both CKO-backed, so N-of-M for this folder is always "2
// of 2" as long as the snapshot is unmodified.
export const FIXTURE_FOLDER_ID = "975616fa-f2cd-49f1-a5b8-50bc6f69dc5e";
export const FIXTURE_FOLDER_NAME = "ck8-admin-vids";
// The fixture snapshot's two notes (artifacts_snapshot.json), both in
// FIXTURE_FOLDER_ID and both CKO-backed.
export const FIXTURE_NOTE_ID_VISUAL = "153f8596-4bda-4129-bfbc-3cecf9f2763f"; // sourceId: VISUAL_SOURCE_ID
export const FIXTURE_NOTE_ID_TRANSCRIPT = "1dbb880c-8e41-4edf-99a2-f29659151e0e"; // sourceId: TRANSCRIPT_SOURCE_ID

async function fetchJson(url: string, init?: RequestInit): Promise<unknown> {
  const res = await fetch(url, {
    ...init,
    headers: { "X-API-Key": MEDIA_WORKER_API_KEY, ...(init?.headers ?? {}) },
  });
  if (!res.ok) throw new Error(`${init?.method ?? "GET"} ${url} -> ${res.status}`);
  return res.json();
}

export async function waitForHealth(timeoutMs = 60_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastErr: unknown;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${MEDIA_WORKER_URL}/health`);
      if (res.ok) return;
    } catch (e) {
      lastErr = e;
    }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(
    `DE2E: media-worker at ${MEDIA_WORKER_URL} never became healthy within ${timeoutMs}ms ` +
      `(bring it up with tools/e2e_stack.sh up first). Last error: ${String(lastErr)}`,
  );
}

async function sourcesPresent(): Promise<boolean> {
  try {
    const body = (await fetchJson(`${MEDIA_WORKER_URL}/sources`)) as {
      sources?: { source_id: string }[];
    };
    const ids = new Set((body.sources ?? []).map((s) => s.source_id));
    return ids.has(VISUAL_SOURCE_ID) && ids.has(TRANSCRIPT_SOURCE_ID);
  } catch {
    return false;
  }
}

/** Idempotent: loads the committed fixture corpus into the running e2e
 * media-worker container if it isn't already present. Mirrors
 * conftest.py's _ensure_fixture_loaded exactly (same docker-cp technique,
 * same entries/frames layout, same /reindex_all + /artifacts/import calls)
 * so the two suites characterize the identical corpus. Safe to call from
 * both the Playwright suite and the Python suite in either order -- whoever
 * runs first loads it, the second is a no-op. */
export async function ensureFixtureLoaded(): Promise<void> {
  if (await sourcesPresent()) return;

  if (process.env.DE2E_SKIP_FIXTURE_LOAD) {
    throw new Error(
      "DE2E: fixture corpus not present and DE2E_SKIP_FIXTURE_LOAD is set -- " +
        "load it out-of-band first (see media-worker/tests_e2e/fixtures/, or run " +
        "the media-worker Python e2e suite once against the same stack).",
    );
  }

  const entriesDir = path.join(FIXTURES_DIR, "entries");
  const framesDir = path.join(FIXTURES_DIR, "frames", VISUAL_SOURCE_ID);
  const snapshotPath = path.join(FIXTURES_DIR, "artifacts_snapshot.json");
  if (!existsSync(entriesDir) || !existsSync(snapshotPath)) {
    throw new Error(
      `DE2E: fixture files missing under ${FIXTURES_DIR} -- run ` +
        `tools/make_e2e_fixture.sh against a live corpus first.`,
    );
  }

  try {
    execFileSync("docker", [
      "exec",
      CONTAINER_NAME,
      "mkdir",
      "-p",
      "/home/goclaw/.goclaw/memory/entries",
      `/home/goclaw/.goclaw/memory/frames/${VISUAL_SOURCE_ID}`,
    ]);
    for (const f of readdirSync(entriesDir).sort()) {
      execFileSync("docker", [
        "cp",
        path.join(entriesDir, f),
        `${CONTAINER_NAME}:/home/goclaw/.goclaw/memory/entries/`,
      ]);
    }
    if (existsSync(framesDir)) {
      for (const f of readdirSync(framesDir).sort()) {
        execFileSync("docker", [
          "cp",
          path.join(framesDir, f),
          `${CONTAINER_NAME}:/home/goclaw/.goclaw/memory/frames/${VISUAL_SOURCE_ID}/`,
        ]);
      }
    }
  } catch (e) {
    throw new Error(
      `DE2E: could not load fixture entries into container ${CONTAINER_NAME} via ` +
        `\`docker cp\` (${String(e)}). If the target stack is remote/CI without a docker ` +
        `socket here, pre-load the fixture out-of-band and set DE2E_SKIP_FIXTURE_LOAD=1.`,
    );
  }

  await fetchJson(`${MEDIA_WORKER_URL}/reindex_all`, { method: "POST" });

  const snapshot = readFileSync(snapshotPath, "utf8");
  await fetchJson(`${MEDIA_WORKER_URL}/artifacts/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: snapshot,
  });

  if (!(await sourcesPresent())) {
    throw new Error(
      "DE2E: fixture load completed but sources are still missing -- inspect the " +
        "container's entries directory.",
    );
  }
}

/** DE2E_GPU gates rows 3/7 (note formation, flashcards) which need a real
 * model. Set this only when `tools/e2e_stack.sh up-gpu` is confirmed healthy
 * -- never inferred automatically, so a flaky/absent GPU never silently
 * downgrades these rows to "passed" when they didn't really run. */
export const GPU_STACK_AVAILABLE = process.env.DE2E_GPU === "1";
