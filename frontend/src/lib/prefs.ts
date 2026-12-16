import type { EnginePrefs } from "./types";

/* Engine preferences persist in localStorage. The API key is NOT here — it
   lives in its own localStorage slot; see engine/keys.ts.

   Defaults straight to local mode (llama-server, ADR-12), already onboarded
   -- the mode-choice screen was removed until cloud provider integrations
   are actually being used day-to-day; Settings still lets you switch to a
   cloud key at any time. */

// Pinned storage identifier -- see frontend/STORAGE-IDENTIFIERS.md.
const KEY = "nitroai.prefs";

const defaults: EnginePrefs = {
  mode: "local",
  onboarded: true,
  cloudModel: "",
  localModel: "",
  localBaseUrl: "",
  language: "English",
  claimVerifyEnabled: true,
  generalReferenceFallbackEnabled: true,
  chatCaptureEnabled: true,
  decideStageDisabled: false,
  troubleshootingDecideEnabled: true,
  sufficiencyDecideEnabled: true,
  chitChatSkipClaimVerifyEnabled: true,
  verifyAgainstLearnerMessageEnabled: true,
  cardAgreementCheckEnabled: true,
  declaredDecisionsEnabled: true,
  wholeSourceContextEnabled: true,
  pasteOnlyAskEnabled: false,
};

export function getEnginePrefs(): EnginePrefs {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return { ...defaults };
    return { ...defaults, ...(JSON.parse(raw) as Partial<EnginePrefs>) };
  } catch {
    return { ...defaults };
  }
}

export function saveEnginePrefs(prefs: EnginePrefs): void {
  localStorage.setItem(KEY, JSON.stringify(prefs));
}

export function updateEnginePrefs(patch: Partial<EnginePrefs>): EnginePrefs {
  const next = { ...getEnginePrefs(), ...patch };
  saveEnginePrefs(next);
  return next;
}
