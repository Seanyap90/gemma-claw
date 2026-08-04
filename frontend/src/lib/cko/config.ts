/* Operator-entered connection to media-worker's CKO API (P2-2,
   NITRO-CKO-BACKLOG.md). Stored in localStorage the same way the cloud-engine
   API key is (engine/keys.ts) -- never a VITE_-prefixed build-time env var,
   so it's never baked into the static bundle. Until P0-5's reverse proxy
   ships, this points at media-worker's dev-only debug port directly. */

const LS_BASE_URL = "knowledgeos.ckoBaseUrl";
const LS_API_KEY = "knowledgeos.ckoApiKey";

export const DEFAULT_CKO_BASE_URL = "http://localhost:9000";

export interface CkoConfig {
  baseUrl: string;
  apiKey: string;
}

export function loadCkoConfig(): CkoConfig {
  const storedBase = localStorage.getItem(LS_BASE_URL);
  return {
    baseUrl: (storedBase && storedBase.trim() ? storedBase : DEFAULT_CKO_BASE_URL).replace(/\/$/, ""),
    apiKey: localStorage.getItem(LS_API_KEY) ?? "",
  };
}

export function saveCkoConfig(cfg: CkoConfig): void {
  const baseUrl = cfg.baseUrl.trim().replace(/\/$/, "") || DEFAULT_CKO_BASE_URL;
  localStorage.setItem(LS_BASE_URL, baseUrl);
  localStorage.setItem(LS_API_KEY, cfg.apiKey.trim());
}

export function clearCkoConfig(): void {
  localStorage.removeItem(LS_BASE_URL);
  localStorage.removeItem(LS_API_KEY);
}

export function hasCkoConfig(): boolean {
  return loadCkoConfig().apiKey.length > 0;
}
