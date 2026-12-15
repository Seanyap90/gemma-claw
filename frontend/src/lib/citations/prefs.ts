/* Readable-citation settings under their own localStorage key (storage may be blocked: always try/catch). */
import type { CiteStyle } from "./format";

const KEY = "knowledgeos.citations";

export interface CitePrefs {
  enabled: boolean;
  style: CiteStyle;
}

export const DEFAULT_CITE_PREFS: CitePrefs = { enabled: true, style: "name" };

export function loadCitePrefs(): CitePrefs {
  try {
    const p = JSON.parse(localStorage.getItem(KEY) ?? "null") as Partial<CitePrefs> | null;
    return {
      enabled: p?.enabled !== false,
      style: p?.style === "full" || p?.style === "code" || p?.style === "name" ? p.style : "name",
    };
  } catch {
    return { ...DEFAULT_CITE_PREFS };
  }
}

export function saveCitePrefs(p: CitePrefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(p));
    window.dispatchEvent(new Event("knowledgeos-citations"));
  } catch {
    /* not remembered */
  }
}
