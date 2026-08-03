import type { Provider } from "../types";

/* API key handling. Prefix auto-detects the provider so one input field powers
   either. Stored in a dedicated localStorage slot (documented as such in the
   UI) -- no desktop app / OS keychain path (Q-2 resolved: hosted-only). */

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
  localStorage.setItem(LS_KEY, key);
  void bridgeKeyToCli(key);
}

export async function loadApiKey(): Promise<string> {
  return localStorage.getItem(LS_KEY) ?? "";
}

export async function clearApiKey(): Promise<void> {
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
