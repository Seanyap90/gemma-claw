/* DE2E-D2 (DE2E-BACKLOG.md) -- Layer C Playwright harness. Browser journeys
 * for DE2E-SPEC.md §5.5 rows 1, 3, 7, 13 and the N-of-M folder-scope
 * indicator, against the same GPU-free/gpu-profile e2e stack the Python
 * suite (media-worker/tests_e2e/) characterizes (tools/e2e_stack.sh).
 *
 * This file does NOT bring the docker stack up or down -- that stays
 * e2e_stack.sh's job, same division of responsibility media-worker's
 * conftest.py documents for itself. `globalSetup` only asserts the stack is
 * reachable and refuses to run with a stated reason otherwise (mirrors
 * AC-4's "the suite refuses to run, with a stated reason" pattern), and
 * ensures the fixture corpus used for the N-of-M / stale-queue journeys is
 * loaded (idempotent, same technique conftest.py's _ensure_fixture_loaded
 * uses).
 *
 * webServer starts the frontend itself (vite preview, i.e. a real production
 * build) pointed at the e2e media-worker via MEDIA_WORKER_URL/
 * MEDIA_WORKER_API_KEY -- vite.config.ts's ckoProxy() reads these directly
 * (not VITE_-prefixed), so the browser talks to the SAME-ORIGIN /cko proxy
 * exactly like a real device would, with no localStorage override needed
 * (DEFAULT_CKO_BASE_URL is "/cko" already -- see lib/cko/config.ts).
 */
import { defineConfig, devices } from "@playwright/test";

const PORT = Number(process.env.DE2E_FRONTEND_PORT ?? 4173);
const BASE_URL = `http://localhost:${PORT}`;

// Matches docker-compose.e2e.yml's DE2E_MEDIA_WORKER_PORT/API_KEY defaults
// and tools/e2e_stack.sh's PORT default -- must be started first via
// `tools/e2e_stack.sh up` (or `up-gpu` for the GPU-dependent rows).
const MEDIA_WORKER_URL =
  process.env.DE2E_MEDIA_WORKER_URL ?? `http://localhost:${process.env.DE2E_MEDIA_WORKER_PORT ?? 19000}`;
const MEDIA_WORKER_API_KEY = process.env.DE2E_MEDIA_WORKER_API_KEY ?? "de2e-test-key";

/* Isolation guarantee (same one DE2E-B1 established for the media-worker
 * stack): this suite must NEVER reach the live dev stack's goclaw (18789)
 * or llama-server (8080) -- both vite.config.ts's ckoProxy() defaults to
 * when GOCLAW_URL/LLAMA_SERVER_URL are unset, since those defaults exist
 * for local dev against the real dev stack, not for this suite. The e2e
 * gpu profile's goclaw is published at 127.0.0.1:${DE2E_GOCLAW_PORT:-18790}
 * and, as of the docker-compose.e2e.yml amendment below, its llama-server at
 * 127.0.0.1:${DE2E_LLAMA_PORT:-18080} -- both only when `up-gpu` is running.
 * With no GPU stack up, both env vars point at deliberately-unreachable
 * local ports, so any stray request from the frontend's LocalEngine fails
 * fast with ECONNREFUSED instead of silently reaching the dev stack's
 * :18789/:8080. */
const GOCLAW_URL = process.env.DE2E_GPU === "1"
  ? `http://localhost:${process.env.DE2E_GOCLAW_PORT ?? 18790}`
  : "http://localhost:18799"; // nothing listens here -- deliberate dead end
const LLAMA_SERVER_URL = process.env.DE2E_GPU === "1"
  ? `http://localhost:${process.env.DE2E_LLAMA_PORT ?? 18080}`
  : "http://localhost:18998"; // nothing listens here -- deliberate dead end

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false, // I-DE6: capability/ingest-adjacent rows are serialized, mirrored here
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0, // I-DE1/AC-5 spirit: this suite characterizes reality, it does not paper over flakiness with retries
  reporter: [["list"]],
  globalSetup: "./e2e/global-setup.ts",
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: {
    // `preview` after `build` is more reliable headless than `dev` (no HMR
    // websocket, no lazy on-demand transform -- closer to what a real
    // deployment serves, and avoids first-request-is-slow flakiness dev
    // sometimes has under Playwright's own timeout).
    command: "npm run build && npm run preview -- --port " + PORT,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
    env: {
      MEDIA_WORKER_URL,
      MEDIA_WORKER_API_KEY,
      GOCLAW_URL,
      GOCLAW_ORIGIN: GOCLAW_URL,
      LLAMA_SERVER_URL,
    },
  },
});
