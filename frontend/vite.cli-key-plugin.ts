/* Dev-only key bridge for the playlist-ingest CLI.
 *
 * The OpenRouter key the user saves in the UI lives in browser localStorage,
 * which a headless Node CLI can't read. This plugin lets the app hand that key
 * to the local machine: the browser POSTs it here and we write it to a
 * gitignored file (node_modules/.cache/knowledgeos/openrouter.key, mode 0600) that
 * scripts/playlist-ingest.ts reads. DELETE removes it (mirrors "Remove key").
 *
 * Hardening: dev/preview only (this plugin isn't in the production bundle);
 * requires a custom request header the app sets, which a cross-origin page
 * cannot send without a CORS preflight (that this endpoint never approves) —
 * so a malicious site can't silently plant a key (CSRF); 0600 perms; the key
 * is never logged. NOTE: under `--host` this is reachable by anyone who can
 * reach the dev server, exactly like the rest of the un-authenticated app.
 * This does write the secret to plaintext on the local disk — an explicit,
 * opt-in tradeoff for autonomous CLI runs.
 */

import fs from "node:fs";
import path from "node:path";
import type { Connect, Plugin } from "vite";
import type { IncomingMessage, ServerResponse } from "node:http";

const CACHE_DIR = path.join(process.cwd(), "node_modules", ".cache", "knowledgeos");
const KEY_FILE = path.join(CACHE_DIR, "openrouter.key");

/* The app sends this header on its bridge requests. A cross-origin attacker's
   fetch cannot set a custom header without triggering a CORS preflight, which
   this endpoint does not answer — so such requests are blocked by the browser
   before they reach us. Same-origin requests (our own app) set it freely. */
const BRIDGE_HEADER = "x-knowledgeos-cli-bridge";

function readBody(req: IncomingMessage, limitBytes = 8192): Promise<string> {
  return new Promise((resolve, reject) => {
    let data = "";
    req.on("data", (chunk) => {
      data += chunk;
      if (data.length > limitBytes) reject(new Error("body too large"));
    });
    req.on("end", () => resolve(data));
    req.on("error", reject);
  });
}

function middleware(): Connect.NextHandleFunction {
  return (req, res: ServerResponse, next) => {
    const url = new URL(req.url ?? "/", "http://localhost");
    if (url.pathname !== "/api/cli-key") return next();

    const send = (status: number, body: unknown) => {
      res.statusCode = status;
      res.setHeader("content-type", "application/json");
      res.setHeader("cache-control", "no-store");
      res.end(JSON.stringify(body));
    };

    /* CSRF guard: require the app's custom header (see BRIDGE_HEADER note). */
    if (req.headers[BRIDGE_HEADER] !== "1") {
      return send(403, { error: "missing bridge header" });
    }

    if (req.method === "DELETE") {
      try {
        fs.rmSync(KEY_FILE, { force: true });
      } catch {
        /* ignore */
      }
      return send(200, { ok: true, cleared: true });
    }

    if (req.method !== "POST") return send(405, { error: "use POST or DELETE" });

    readBody(req)
      .then((raw) => {
        let key = "";
        try {
          key = String((JSON.parse(raw) as { key?: unknown }).key ?? "").trim();
        } catch {
          return send(400, { error: "invalid JSON body" });
        }
        /* Only bridge OpenRouter keys — the CLI is OpenRouter-only, and we don't
           want to spill an OpenAI/Anthropic key to disk. */
        if (!key.startsWith("sk-or-")) {
          return send(400, { error: "only sk-or- (OpenRouter) keys are bridged" });
        }
        fs.mkdirSync(CACHE_DIR, { recursive: true });
        fs.writeFileSync(KEY_FILE, key, { mode: 0o600 });
        try {
          fs.chmodSync(KEY_FILE, 0o600); // enforce perms if the file pre-existed
        } catch {
          /* best effort */
        }
        send(200, { ok: true });
      })
      .catch(() => send(400, { error: "could not read request body" }));
  };
}

export function cliKeyBridgePlugin(): Plugin {
  return {
    name: "knowledgeos-cli-key-bridge",
    apply: "serve", // dev + preview only, never in the production build
    configureServer(server) {
      server.middlewares.use(middleware());
    },
    configurePreviewServer(server) {
      server.middlewares.use(middleware());
    },
  };
}
