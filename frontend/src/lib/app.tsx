/* App-wide context: opens the local database once, builds the active engine from
   prefs + stored key, and exposes both to every page. A `version` counter lets
   pages cheaply refresh their data after writes. */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { Repo } from "./db";
import { idbStore } from "./db/idb";
import { httpStore } from "./db/http";
import { memoryStore } from "./db/memory";
import { createEngine } from "./engine";
import type { Engine } from "./engine/types";
import { resilient } from "./engine/resilient";
import { detectProvider, loadApiKey } from "./engine/keys";
import { getEnginePrefs, saveEnginePrefs } from "./prefs";
import type { EnginePrefs } from "./types";
import { reconcileJobs } from "./generation/pipeline";
import { resumePendingNoteWrites } from "./db/offlineQueue";

/* P3-3 store cutover (NITRO-CKO-BACKLOG.md; ADR-4, SPEC §7.6): media-worker's
   artifacts.db is now authoritative for notes/folders/cards/chat. `idbStore`
   is kept as the backing store for exactly one collection -- `jobs`, which
   SPEC §2.4 keeps ephemeral and local, never migrated -- and otherwise sits
   on disk untouched as the rollback artifact (§7.6's "retained read-only").
   The point of no return named there is this call: anything written to
   artifacts.db after this ships and lost on a rollback to idbStore is the
   named, accepted cost. Migration (Settings' "Migrate to server", P3-1) must
   run, and land real counts, before this is reachable with real data --
   verified live before this shipped: 59 notes / 4100 blocks / 51 cards / 28
   chat turns confirmed via GET /artifacts/stats. */
let repoPromise: Promise<Repo> | null = null;
export function getRepo(): Promise<Repo> {
  if (!repoPromise) {
    repoPromise = (async () => {
      try {
        const localJobs = await idbStore();
        return new Repo(await httpStore(localJobs));
      } catch {
        return new Repo(memoryStore());
      }
    })();
  }
  return repoPromise;
}

/* Build the engine described by prefs. Returns null if not configured (no mode
   picked, or cloud mode without a valid key). */
export async function buildEngine(
  prefs: EnginePrefs = getEnginePrefs(),
): Promise<Engine | null> {
  if (!prefs.mode) return null;
  if (prefs.mode === "local") {
    return resilient(
      createEngine({
        mode: "local",
        model: prefs.localModel || undefined,
        localBaseUrl: prefs.localBaseUrl || undefined,
      }),
    );
  }
  const key = await loadApiKey();
  const provider = detectProvider(key);
  if (!provider) return null;
  return resilient(
    createEngine({
      mode: "cloud",
      provider,
      apiKey: key,
      model: prefs.cloudModel || undefined,
    }),
  );
}

interface AppCtx {
  repo: Repo | null;
  engine: Engine | null;
  prefs: EnginePrefs;
  ready: boolean;
  version: number;
  bump: () => void;
  reloadEngine: () => void;
  savePrefs: (p: EnginePrefs) => void;
}

const Ctx = createContext<AppCtx | null>(null);

export function AppProvider({ children }: { children: ReactNode }) {
  const [repo, setRepo] = useState<Repo | null>(null);
  const [engine, setEngine] = useState<Engine | null>(null);
  const [prefs, setPrefs] = useState<EnginePrefs>(() => getEnginePrefs());
  const [version, setVersion] = useState(0);
  const [ready, setReady] = useState(false);

  const bump = useCallback(() => setVersion((v) => v + 1), []);

  const reloadEngine = useCallback(() => {
    const p = getEnginePrefs();
    setPrefs(p);
    buildEngine(p).then(setEngine);
  }, []);

  const savePrefs = useCallback(
    (p: EnginePrefs) => {
      saveEnginePrefs(p);
      setPrefs(p);
      buildEngine(p).then(setEngine);
    },
    [],
  );

  useEffect(() => {
    let alive = true;
    (async () => {
      const r = await getRepo();
      await reconcileJobs(r).catch(() => {});
      // P3-3c: pick up any note edit that was queued (network gone, tab
      // closed) in a previous session, same "resume where we left off"
      // spirit as reconcileJobs above.
      await resumePendingNoteWrites(r).catch(() => {});
      const e = await buildEngine().catch(() => null);
      if (!alive) return;
      setRepo(r);
      setEngine(e);
      setReady(true);
    })();
    return () => {
      alive = false;
    };
  }, []);

  const value = useMemo<AppCtx>(
    () => ({ repo, engine, prefs, ready, version, bump, reloadEngine, savePrefs }),
    [repo, engine, prefs, ready, version, bump, reloadEngine, savePrefs],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useApp(): AppCtx {
  const v = useContext(Ctx);
  if (!v) throw new Error("useApp must be used inside <AppProvider>");
  return v;
}
