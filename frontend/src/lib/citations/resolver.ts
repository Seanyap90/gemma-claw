/* What the CKO knows about a cited source, fetched once per source and kept for the session:
   its title and type (one small request) and, only when a chunk number is cited, the chunk -> place table
   (the digest the app already uses). A source the CKO does not have is `unknown`. */
import { ckoDigest, ckoGetSource, CkoError } from "../cko/client";

export interface CkoFacts {
  title?: string;
  type?: string;
  unknown?: boolean;
  locators?: Record<number, string[]>;
}

const facts = new Map<string, Promise<CkoFacts>>();
const places = new Map<string, Promise<Record<number, string[]>>>();

export function loadFacts(sourceId: string): Promise<CkoFacts> {
  let p = facts.get(sourceId);
  if (!p) {
    p = ckoGetSource(sourceId)
      .then((s): CkoFacts => ({ title: s.manifest?.title || sourceId, type: s.manifest?.source_type }))
      .catch((e): CkoFacts => {
        if (e instanceof CkoError && e.status === 404) return { unknown: true };
        facts.delete(sourceId); // a transient failure is retried next time, never cached as "unknown"
        throw e;
      });
    facts.set(sourceId, p);
  }
  return p;
}

export function loadPlaces(sourceId: string): Promise<Record<number, string[]>> {
  let p = places.get(sourceId);
  if (!p) {
    p = ckoDigest(sourceId)
      .then((d) => {
        const out: Record<number, string[]> = {};
        for (const c of d.chunks ?? []) if (c.timestamp) (out[c.chunk_index] ??= []).push(c.timestamp);
        return out;
      })
      .catch(() => {
        places.delete(sourceId);
        return {};
      });
    places.set(sourceId, p);
  }
  return p;
}

/* test hook */
export function clearCitationCaches(): void {
  facts.clear();
  places.clear();
}
