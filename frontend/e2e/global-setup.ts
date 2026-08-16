/* DE2E-D2 globalSetup: runs once before the webServer's build/preview starts
 * serving traffic to tests. Refuses to run, with a stated reason, if the
 * e2e media-worker stack isn't up (mirrors AC-4's "the suite refuses to
 * run" pattern from the Python suite) -- this suite does not manage
 * `tools/e2e_stack.sh up`/`up-gpu` itself, same separation of concerns
 * media-worker/tests_e2e/conftest.py documents for its own autouse
 * fixture. */
import { waitForHealth, ensureFixtureLoaded, MEDIA_WORKER_URL } from "./de2e-stack";

export default async function globalSetup() {
  try {
    await waitForHealth();
  } catch (e) {
    // eslint-disable-next-line no-console
    console.error(String(e));
    throw e;
  }
  await ensureFixtureLoaded();
  // eslint-disable-next-line no-console
  console.log(`DE2E: e2e media-worker healthy and fixture loaded at ${MEDIA_WORKER_URL}`);
}
