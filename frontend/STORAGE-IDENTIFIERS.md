# Pinned storage identifiers

P0.5-3 (NITRO-CKO-BACKLOG.md) renamed NitroAI to KnowledgeOS. I-NC41 says
storage identifiers must not change because they locate existing users'
data. Auditing every reference to the old name for this rename surfaced
several the spec didn't originally enumerate, because the same reasoning
applies to them identically. This file is the single place that lists all
of them; the code also carries an inline comment at each site pointing
back here.

**Do not change any of these strings for a "consistent rebrand." That is
exactly the mistake this file exists to prevent.**

Q-2 (packaging) was later resolved **hosted-only, no desktop app** — see
"Removed with the desktop app" below for identifiers that mattered only for
Electron/Tauri and no longer apply.

## Currently active

| Identifier | Value | File | What breaks if renamed |
|---|---|---|---|
| IndexedDB database name | `"nitroai"` | `src/lib/db/idb.ts` | A fresh, empty database opens under the new name; existing notes/cards/FSRS history become unreachable. **(Spec-named, I-NC41.)** |
| localStorage: engine prefs | `"nitroai.prefs"` | `src/lib/prefs.ts` | Resets engine mode and onboarding state to defaults. |
| localStorage: API key | `"nitroai.apikey"` | `src/lib/engine/keys.ts` | Orphans a saved cloud API key. This is now the *only* key storage location (Q-2: no OS keychain path). |
| localStorage: theme | `"nitroai.theme"` | `src/lib/theme.ts` | Resets to system theme preference. Cosmetic, but still silent data loss. |
| localStorage: dashboard sort | `"nitroai.dashboardSort"` | `src/lib/noteOrder.ts` | Resets sort order to default. Cosmetic. |
| Playlist-bundle magic string | `"nitroai-playlist-notes"` | `src/lib/import.ts`'s `BUNDLE_KIND` | An already-exported bundle JSON file (e.g. via `scripts/playlist-ingest.ts`) has this string embedded in it. `isPlaylistBundle()` would reject a file that used to be valid. Never shown to a user, so there is zero upside to renaming it. |
| localStorage: CKO base URL | `"knowledgeos.ckoBaseUrl"` | `src/lib/cko/config.ts` | New in P2-2 (NITRO-CKO-BACKLOG.md) — no old data to orphan, so this one got the new prefix directly rather than `nitroai.*`. Resets to the dev-debug-port default. |
| localStorage: CKO API key | `"knowledgeos.ckoApiKey"` | `src/lib/cko/config.ts` | Same as above. Orphans a saved media-worker API key; the operator re-enters it in Settings. |

## Removed with the desktop app (Q-2, no longer applicable)

These mattered only for Electron/Tauri packaging, both deleted once Q-2
resolved hosted-only. Recorded here for history in case old commits or
discussion reference them — there is nothing left in the tree to protect.

| Identifier | Value | Used to live in |
|---|---|---|
| Tauri app identifier | `"com.nitroai.app"` | `src-tauri/tauri.conf.json`'s `identifier` |
| Electron `appId` | `"com.nitroai.app"` | `electron-builder.cjs` |
| Electron `productName` | `"NitroAI"` → `"KnowledgeOS"` | `electron-builder.cjs` |
| OS keychain service name | `"com.nitroai.app"` | `src-tauri/src/lib.rs`'s `SERVICE` const |

## What was safe to rename

Everything else that said "NitroAI" — window titles, the npm package name,
User-Agent strings, dev-only cache directories under `node_modules/.cache/`
(rebuildable, not user data), temp-file prefixes, CLI environment variable
names, the internal CLI-bridge header name (both sides live in this repo, so
renaming it consistently is safe), and all UI copy — carries no storage risk
and was renamed to KnowledgeOS/`knowledgeos` directly.
