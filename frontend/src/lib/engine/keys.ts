import type { Provider } from "../types";

/* API key handling. Prefix auto-detects the provider so one input field powers
   either. Storage prefers the OS keychain via a Tauri command; in web/dev mode
   it falls back to a dedicated localStorage slot (documented as such in the UI). */

export function detectProvider(key: string): Provider | null {
  const k = key.trim();
  if (k.startsWith("sk-ant-")) return "anthropic";
  if (k.startsWith("sk-or-")) return "openrouter";
  if (k.startsWith("sk-")) return "openai";
  return null;
}

export function providerLabel(p: Provider): string {
  return { openai: "OpenAI", anthropic: "Anthropic", openrouter: "OpenRouter" }[p];
}

// Pinned storage identifier -- see frontend/STORAGE-IDENTIFIERS.md.
const LS_KEY = "nitroai.apikey";

/* Detect the Tauri runtime without importing the API at module load. */
function inTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

/* Best-effort mirror of an OpenRouter key to the local dev-server so the
   playlist-ingest CLI can read it (see vite.cli-key-plugin.ts). No-ops silently
   when there's no dev server (production/tests) or the key isn't OpenRouter. */
async function bridgeKeyToCli(key: string): Promise<void> {
  if (typeof fetch === "undefined") return;
  const method = detectProvider(key) === "openrouter" ? "POST" : "DELETE";
  try {
    await fetch("/api/cli-key", {
      method,
      headers: { "Content-Type": "application/json", "x-knowledgeos-cli-bridge": "1" },
      body: method === "POST" ? JSON.stringify({ key }) : undefined,
    });
  } catch {
    /* no dev server / offline — the CLI can still take OPENROUTER_API_KEY */
  }
}

export async function saveApiKey(key: string): Promise<void> {
  if (inTauri()) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("save_api_key", { key });
      return;
    } catch {
      /* fall through to localStorage if the command is unavailable */
    }
  }
  localStorage.setItem(LS_KEY, key);
  void bridgeKeyToCli(key);
}

export async function loadApiKey(): Promise<string> {
  if (inTauri()) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      const k = await invoke<string>("load_api_key");
      if (k) return k;
    } catch {
      /* fall through */
    }
  }
  return localStorage.getItem(LS_KEY) ?? "";
}

export async function clearApiKey(): Promise<void> {
  if (inTauri()) {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("clear_api_key");
    } catch {
      /* ignore */
    }
  }
  localStorage.removeItem(LS_KEY);
  /* Also clear the CLI's bridged copy (DELETE) — reuse the bridge with a
     non-OpenRouter marker so it takes the DELETE branch. */
  if (typeof fetch !== "undefined") {
    try {
      await fetch("/api/cli-key", { method: "DELETE", headers: { "x-knowledgeos-cli-bridge": "1" } });
    } catch {
      /* no dev server */
    }
  }
}
