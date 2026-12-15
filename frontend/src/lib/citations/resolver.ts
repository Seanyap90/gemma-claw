/* What the CKO knows about a cited source, fetched once per source and kept for the session:
   its title and type (one small request) and, only when a chunk number is cited, the chunk -> place table
   (the digest the app already uses). A source the CKO does not have is `unknown`. */
import { ckoDigest, ckoGetSource, ckoGetSources, CkoError } from "../cko/client";

export interface CkoFacts {
  title?: string;
  type?: string;
  unknown?: boolean;
  locators?: Record<number, string[]>;
  /* the model mistyped the id: the real source it unambiguously meant */
  realId?: string;
}

/* Models copy 11-character ids with a letter off. An id that is not in the library but is one or two edits from exactly
   one id that is gets treated as that source (the CKO's own retrieve route does the same, ADR-RS7). */
export function editDistance(a: string, b: string): number {
  const d = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)] as number[]);
  for (let j = 1; j <= b.length; j++) d[0][j] = j;
  for (let i = 1; i <= a.length; i++)
    for (let j = 1; j <= b.length; j++)
      d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
  return d[a.length][b.length];
}

export function nearMiss(id: string, known: string[]): string | null {
  if (id.length < 8) return null;
  const limit = id.length >= 16 ? 3 : 2;
  const scored = known.map((k) => [k, editDistance(id, k)] as const).filter(([, d]) => d <= limit).sort((x, y) => x[1] - y[1]);
  return scored.length && (scored.length === 1 || scored[0][1] < scored[1][1]) ? scored[0][0] : null;
}

let knownIds: Promise<string[]> | null = null;
const listIds = () => (knownIds ??= Promise.resolve().then(() => ckoGetSources()).then((s) => s.map((x) => x.source_id)).catch(() => { knownIds = null; return [] as string[]; }));

const facts = new Map<string, Promise<CkoFacts>>();
const places = new Map<string, Promise<Record<number, string[]>>>();

export function loadFacts(sourceId: string): Promise<CkoFacts> {
  let p = facts.get(sourceId);
  if (!p) {
    p = ckoGetSource(sourceId)
      .then((s): CkoFacts => ({ title: s.manifest?.title || sourceId, type: s.manifest?.source_type }))
      .catch(async (e): Promise<CkoFacts> => {
        if (e instanceof CkoError && e.status === 404) {
          const real = nearMiss(sourceId, await listIds());
          if (real && real !== sourceId) return { ...(await loadFacts(real)), realId: real };
          return { unknown: true };
        }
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
  knownIds = null;
}
