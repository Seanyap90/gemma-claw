# KnowledgeOS

**Turn any lecture, PDF, or video into study notes, flashcards, and a study chat — free, and private by default.**

KnowledgeOS is an open-source, local-first study app. Point it at a document, a website, a YouTube link, or an audio file and it generates clean notes (with math), spaced-repetition flashcards, and a chat that knows your material. You can run it **fully locally** (no account, no cloud, nothing leaves your machine) or **bring your own** OpenAI / Anthropic key for top-tier quality. There is no subscription, ever.

> [!IMPORTANT]
> **This is a starting point, not a finished product.** It's an open-source foundation meant to be forked, extended, and improved. It works and it's genuinely useful, but expect rough edges — treat it as a solid base to build on rather than a polished commercial app.

> [!NOTE]
> **Hosted-only (Q-2).** There is no desktop app. Local mode expects an already-running local AI runtime ([Ollama](https://ollama.com)) rather than auto-provisioning one — install it once and KnowledgeOS will use it, or just use a cloud key.

## How it works

KnowledgeOS is a static single-page app: build it and serve the `dist/` output from any web server. `npm run dev`/`npm run preview` also ship a YouTube-transcript helper (`yt-dlp`) for local development, so you don't need it installed by hand while working on the project.

### Two ways to run the AI

You pick one on first launch (and can switch any time in Settings):

- **Fully local** — expects an already-running local AI runtime ([Ollama](https://ollama.com)) on your machine. Everything then runs on your device: no key, no cloud, no cost.
- **Bring your own key** — paste an OpenAI (`sk-…`) or Anthropic (`sk-ant-…`) key for the highest-quality notes, flashcards, and chat. The key is stored locally in your browser and used only to call your provider directly.

Your notes and generated content live only in your browser's local database; you can export everything from Settings at any time.

## For developers

Requires **Node ≥ 20.19** (Node 21.x is not supported — use 20.19+ or 22 LTS).

```bash
npm install

npm run dev       # Vite dev server (hot reload) — includes the YouTube helper
npm run build     # production build -> dist/
npm run preview   # serve the built dist/ locally
```

Other scripts: `npm test` (Vitest), `npm run typecheck`.

### Project layout

```
src/            React app (UI + all generation/engine/ingest logic, TypeScript)
  lib/engine/   provider abstraction: OpenAI, Anthropic, and local Ollama
  lib/ingest/   text / url / youtube / pdf / docx / audio → normalized text
  lib/generation/  notes, flashcards, chat
server/ytdlp.mjs  yt-dlp download + caption/audio extraction, used by the dev-mode
                  YouTube helper (vite.youtube-plugin.ts) and scripts/playlist-ingest.ts
scripts/playlist-ingest.ts  headless CLI: YouTube playlist -> notes bundle (JSON),
                            importable from Settings -> Your data -> Import playlist notes
```

## Tech

React 19 · Vite · Tailwind · Ollama (local) · OpenAI / Anthropic (cloud) · KaTeX · FSRS spaced repetition. No backend, no telemetry, no account.

## License

[AGPL-3.0-or-later](../LICENSE). Fork it, ship it, improve it — just keep it open.
