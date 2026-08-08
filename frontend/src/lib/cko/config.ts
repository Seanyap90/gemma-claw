/* Connection to media-worker's CKO API (P2-2, NITRO-CKO-BACKLOG.md).

   By default the app talks to the same-origin /cko path, which the dev and
   preview servers proxy to media-worker and stamp with the API key
   server-side (vite.config.ts). That default needs no setup on any device,
   which matters because localStorage is origin-scoped: reaching the app over
   Tailscale from a phone is a different origin from localhost on the machine,
   and previously each one had to be configured by hand before frames or
   ingestion would work.

   The fields below stay for the case the default can't cover -- pointing the
   app at a media-worker on another host, which then needs its own base URL,
   its own key, and its own MEDIA_WORKER_DEV_CORS_ORIGIN entry. Those are
   stored in localStorage the same way the cloud-engine key is
   (engine/keys.ts), never as a VITE_-prefixed var, so no key is ever baked
   into the static bundle. */

const LS_BASE_URL = "knowledgeos.ckoBaseUrl";
const LS_API_KEY = "knowledgeos.ckoApiKey";

/* Relative on purpose: same-origin means no CORS preflight, and no key in the
   browser. Keep in sync with CKO_PREFIX in vite.config.ts. */
export const DEFAULT_CKO_BASE_URL = "/cko";

/* Every browser that ran "Save & connect" before the /cko proxy existed --
   which was mandatory, since without it neither frames nor ingestion worked
   at all -- has this exact literal sitting in localStorage (it was both the
   placeholder and DEFAULT_CKO_BASE_URL until this change). It is now
   strictly worse than the new default: a hardcoded "localhost" breaks on any
   origin other than the machine media-worker runs on (a phone, a Tailscale
   hostname), which is the failure this migration exists to stop silently
   overriding the fix below. */
const LEGACY_DEBUG_PORT_URL = "http://localhost:9000";

export interface CkoConfig {
  baseUrl: string;
  apiKey: string;
}

/* Explicitly-saved values only, with no default substituted in -- "" means
   "nothing overridden", not "here is the internal proxy path". Settings uses
   this to populate its inputs: a controlled input showing "/cko" as literal
   text looks broken (it's an implementation detail, not a URL a human typed),
   which invites exactly the kind of "let me just fix this" edit that
   overwrites a working default with a wrong guess. clearCkoConfig() runs the
   same legacy-literal migration loadCkoConfig() does, so a browser holding
   the pre-proxy debug-port default shows blank fields here too, not a stale
   value the operator never actually chose. */
export function loadCkoOverride(): CkoConfig {
  let storedBase = localStorage.getItem(LS_BASE_URL);
  if (storedBase && storedBase.trim().replace(/\/$/, "") === LEGACY_DEBUG_PORT_URL) {
    clearCkoConfig();
    storedBase = null;
  }
  return {
    baseUrl: storedBase ?? "",
    apiKey: localStorage.getItem(LS_API_KEY) ?? "",
  };
}

export function loadCkoConfig(): CkoConfig {
  const override = loadCkoOverride();
  return {
    baseUrl: (override.baseUrl.trim() || DEFAULT_CKO_BASE_URL).replace(/\/$/, ""),
    apiKey: override.apiKey,
  };
}

/* A blank base URL/key means "use the default", so it clears rather than
   writing the internal "/cko" path into storage as if it were a deliberate
   override -- keeps storage empty (and Settings' inputs blank) for the
   common case of nobody having overridden anything. */
export function saveCkoConfig(cfg: CkoConfig): void {
  const baseUrl = cfg.baseUrl.trim().replace(/\/$/, "");
  const apiKey = cfg.apiKey.trim();
  if (!baseUrl && !apiKey) {
    clearCkoConfig();
    return;
  }
  localStorage.setItem(LS_BASE_URL, baseUrl || DEFAULT_CKO_BASE_URL);
  localStorage.setItem(LS_API_KEY, apiKey);
}

export function clearCkoConfig(): void {
  localStorage.removeItem(LS_BASE_URL);
  localStorage.removeItem(LS_API_KEY);
}

export function hasCkoConfig(): boolean {
  return loadCkoConfig().apiKey.length > 0;
}

/* True once Settings has been saved at least once, even with a blank API key.
   No longer gates requests -- the same-origin proxy default is always usable,
   so there is no "never set up" state to refuse on. It reports whether an
   explicit override is in play, which is what Settings shows. */
export function isCkoConfigured(): boolean {
  return localStorage.getItem(LS_BASE_URL) !== null || localStorage.getItem(LS_API_KEY) !== null;
}
