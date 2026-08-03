# Pinned storage identifiers

P0.5-3 (NITRO-CKO-BACKLOG.md) renamed NitroAI to KnowledgeOS. I-NC41 says two
specific identifiers must not change because they locate existing users'
data: the IndexedDB database name and the Tauri app identifier. Auditing
every reference to the old name for this rename surfaced **six more** the
spec didn't enumerate, because the same reasoning applies to them
identically — they just live in files where a literal find-and-replace of
"nitroai" would have silently broken something. This file is the single
place that lists all of them; the code also carries an inline comment at
each site pointing back here.

**Do not change any of these strings for a "consistent rebrand." That is
exactly the mistake this file exists to prevent.**

| Identifier | Value | File | What breaks if renamed |
|---|---|---|---|
| IndexedDB database name | `"nitroai"` | `src/lib/db/idb.ts` | A fresh, empty database opens under the new name; existing notes/cards/FSRS history become unreachable. **(Spec-named, I-NC41.)** |
| Tauri app identifier | `"com.nitroai.app"` | `src-tauri/tauri.conf.json`'s `identifier` | Tauri's webview storage partition is keyed by this on most platforms; a Tauri build's existing local data becomes unreachable. **(Spec-named, I-NC41.)** |
| Electron `appId` | `"com.nitroai.app"` | `electron-builder.cjs` | No direct storage role (Electron uses `productName` for that — see below), but there's no reason for it to diverge from Tauri's identifier now that both exist. |
| Electron `productName` | *(kept `"NitroAI"` → changed to `"KnowledgeOS"` — operator decision, 2026-08-03)* | `electron-builder.cjs` | Electron derives the on-disk `userData` folder from `app.getName()`, which defaults to `productName` when packaged. Renaming it moves where a packaged build's IndexedDB/localStorage actually live on disk. Judged low-risk: this app has not (to our knowledge) been distributed as an installed `.dmg`/`.exe` with real user data — see the P0.5-3 commit for the full reasoning. If you ever find an installed build with notes you care about, export from its Settings page before upgrading. |
| OS keychain service name | `"com.nitroai.app"` | `src-tauri/src/lib.rs`'s `SERVICE` const | The Tauri build's saved API key lives in the OS keychain (macOS Keychain / Windows Credential Manager / Secret Service) under this service name; renaming it orphans an already-saved key. |
| localStorage: engine prefs | `"nitroai.prefs"` | `src/lib/prefs.ts` | Resets engine mode and onboarding state to defaults. |
| localStorage: API key (web/dev fallback) | `"nitroai.apikey"` | `src/lib/engine/keys.ts` | Orphans a saved cloud API key in non-Tauri builds. |
| localStorage: theme | `"nitroai.theme"` | `src/lib/theme.ts` | Resets to system theme preference. Cosmetic, but still silent data loss. |
| localStorage: dashboard sort | `"nitroai.dashboardSort"` | `src/lib/noteOrder.ts` | Resets sort order to default. Cosmetic. |
| Playlist-bundle magic string | `"nitroai-playlist-notes"` | `src/lib/import.ts`'s `BUNDLE_KIND` | An already-exported bundle JSON file (e.g. via `scripts/playlist-ingest.ts`) has this string embedded in it. `isPlaylistBundle()` would reject a file that used to be valid. Never shown to a user, so there is zero upside to renaming it. |

## What was safe to rename

Everything else that said "NitroAI" — window titles, the npm package name,
User-Agent strings, dev-only cache directories under `node_modules/.cache/`
(rebuildable, not user data), temp-file prefixes, CLI environment variable
names, the internal CLI-bridge header name (both sides live in this repo, so
renaming it consistently is safe), and all UI copy — carries no storage risk
and was renamed to KnowledgeOS/`knowledgeos` directly.
