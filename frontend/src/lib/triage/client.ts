/* API client over the existing /cko proxy (ckoFetch adds the key; no proxy change). */
import { ckoFetch, CkoError } from "../cko/client";
import type { TriageFamilies, TriagePackSummary } from "./types";

/* Every triage call can fail because media-worker is stopped or runs an image without the vertical:
   callers show one clear state for that, never a crash. */
export class TriageUnavailable extends Error {
  constructor(message: string) {
    super(message);
    this.name = "TriageUnavailable";
  }
}

async function getJson<T>(path: string): Promise<T> {
  try {
    const res = await ckoFetch(path);
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof CkoError) {
      throw new TriageUnavailable(
        e.status === 404
          ? "The server does not have the Triage feature yet."
          : e.status
            ? `Triage is unavailable (server said ${e.status}).`
            : "Triage is unavailable: the server cannot be reached.",
      );
    }
    throw new TriageUnavailable("Triage is unavailable.");
  }
}

export const triagePacks = async (): Promise<TriagePackSummary[]> =>
  (await getJson<{ packs: TriagePackSummary[] }>("/triage/packs")).packs;

export const triageFamilies = (pack: string): Promise<TriageFamilies> =>
  getJson<TriageFamilies>(`/triage/families?pack=${encodeURIComponent(pack)}`);
