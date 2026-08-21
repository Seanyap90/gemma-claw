import { defineConfig, loadEnv, type ProxyOptions } from "vite";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { youtubeExtractPlugin } from "./vite.youtube-plugin";
import { cliKeyBridgePlugin } from "./vite.cli-key-plugin";

/* Same-origin path the app talks to instead of media-worker's port directly.
 * Mirrors the /api/cko/* shape SPEC §2.1 gives the (still-deferred, P0-5)
 * reverse proxy, so swapping this dev proxy for the real one needs no client
 * change. */
const CKO_PREFIX = "/cko";

/* Same reasoning as CKO_PREFIX, for the OTHER same-origin dependency: the
 * local engine (lib/engine/local.ts) defaults to llama-server directly on
 * :8080, which has the identical "localhost means the browser's host, not
 * the stack's" problem CKO_PREFIX fixes -- found live when chat/flashcards
 * (both LocalEngine calls) failed with "cannot connect to localhost" from a
 * second device even though the CKO proxy above made frames/ingest work
 * fine from the same device. llama-server has no auth (local.ts's own
 * comment), so unlike ckoProxy() this attaches no header. */
const LLAMA_PREFIX = "/llm";

/* Same reasoning again, for goclaw's runtime WS (P6-2, NITRO-CKO-BACKLOG.md).
 * goclaw's own origin checker (goclaw.json5's gateway.allowedOrigins) is a
 * strict allowlist that does NOT include the Vite dev server's origin
 * (localhost:5173, or a Tailscale IP:5173 from another device) -- only
 * goclaw's own published ports. A same-origin proxy sidesteps that (the
 * upgrade request's Origin is rewritten below to one of the allowed values,
 * server-side, same as ckoProxy attaches the API key server-side) rather
 * than widening goclaw's allowlist to every device this app might be
 * reached from. */
const GOCLAW_PREFIX = "/agent";

/* Why a proxy rather than direct browser -> :9000 calls:
 *
 * 1. CORS. media-worker only echoes Access-Control-Allow-Origin for origins
 *    explicitly listed in MEDIA_WORKER_DEV_CORS_ORIGIN (server.py), and that
 *    list has to name every origin the app is reached from -- localhost:5173
 *    on the machine itself, http://<tailscale-ip>:5173 from a phone, and so
 *    on. Proxied requests are same-origin, so no preflight happens at all.
 * 2. Browser storage is origin-scoped, so an operator-entered base URL and
 *    API key had to be re-entered on every device. Now neither is needed.
 * 3. The key stays on this machine. It is attached here, server-side, and is
 *    never sent to the browser or written to a phone's localStorage.
 *
 * Exposure note: under `--host` anyone who can reach the dev server can reach
 * /cko/* and so borrows the key -- the same exposure the rest of the
 * un-authenticated app already has under --host (see vite.cli-key-plugin.ts).
 */
function ckoProxy(mode: string): Record<string, ProxyOptions> {
  /* The root .env is shared with docker-compose, so the key has one home.
     Loaded with an empty prefix, which is safe *because this file runs in
     Node*: only VITE_-prefixed vars reach the client bundle, and this one is
     deliberately not that (see lib/cko/config.ts). */
  const env = loadEnv(mode, fileURLToPath(new URL("..", import.meta.url)), "");
  const target = env.MEDIA_WORKER_URL || "http://localhost:9000";
  const apiKey = env.MEDIA_WORKER_API_KEY ?? "";

  const llamaTarget = env.LLAMA_SERVER_URL || "http://localhost:8080";
  const goclawTarget = env.GOCLAW_URL || "http://localhost:18789";
  // Must be a literal entry in goclaw.json5's gateway.allowedOrigins.
  const goclawOrigin = env.GOCLAW_ORIGIN || "http://localhost:18789";

  return {
    [CKO_PREFIX]: {
      target,
      changeOrigin: true,
      rewrite: (path) => path.slice(CKO_PREFIX.length) || "/",
      configure: (proxy) => {
        proxy.on("proxyReq", (proxyReq) => {
          /* setHeader overwrites, so the blank placeholder the client sends
             is replaced rather than appended to. Left alone when unset, so a
             MEDIA_WORKER_REQUIRE_AUTH=0 deployment still works. */
          if (apiKey) proxyReq.setHeader("X-API-Key", apiKey);
        });
      },
    },
    [LLAMA_PREFIX]: {
      target: llamaTarget,
      changeOrigin: true,
      rewrite: (path) => path.slice(LLAMA_PREFIX.length) || "/",
    },
    [GOCLAW_PREFIX]: {
      target: goclawTarget,
      ws: true,
      changeOrigin: true,
      rewrite: (path) => path.slice(GOCLAW_PREFIX.length) || "/",
      configure: (proxy) => {
        proxy.on("proxyReqWs", (proxyReq) => {
          proxyReq.setHeader("origin", goclawOrigin);
        });
      },
    },
  };
}

// https://vite.dev/config/
export default defineConfig(async ({ mode }) => {
  const proxy = ckoProxy(mode);
  return {
    plugins: [react(), tailwindcss(), youtubeExtractPlugin(), cliKeyBridgePlugin()],
    // `npm start` serves the built app with `vite preview`, which needs the
    // same proxy or frames break in exactly the way they did before it.
    server: { proxy, allowedHosts: "all" },
    preview: { proxy, allowedHosts: "all" },
  };
});
