/* Triage settings under the vertical's OWN localStorage key; the substrate prefs.ts is not touched (BC-11).
   Every access is try/catch: a private window or blocked storage falls back to defaults. */
const KEY = "triage.prefs";

export interface TriagePrefs {
  pack: string;
  tab: "map" | "drill" | "pack";
}

export const DEFAULT_TRIAGE_PREFS: TriagePrefs = { pack: "", tab: "map" }  /* "" = the first pack the server lists; no topic named here */;

export function loadTriagePrefs(): TriagePrefs {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return { ...DEFAULT_TRIAGE_PREFS };
    const p = JSON.parse(raw) as Partial<TriagePrefs>;
    return {
      pack: typeof p.pack === "string" ? p.pack : DEFAULT_TRIAGE_PREFS.pack,
      tab: p.tab === "drill" || p.tab === "pack" || p.tab === "map" ? p.tab : DEFAULT_TRIAGE_PREFS.tab,
    };
  } catch {
    return { ...DEFAULT_TRIAGE_PREFS };
  }
}

export function saveTriagePrefs(p: TriagePrefs): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(p));
  } catch {
    /* storage unavailable: the choice just isn't remembered */
  }
}
