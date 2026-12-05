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

export async function saveApiKey(key: string): Promise<void> {
  localStorage.setItem(LS_KEY, key);
}

export async function loadApiKey(): Promise<string> {
  return localStorage.getItem(LS_KEY) ?? "";
}

export async function clearApiKey(): Promise<void> {
  localStorage.removeItem(LS_KEY);
}
