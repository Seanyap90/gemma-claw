/* Headless playlist -> notes CLI.
 *
 * Enumerates a YouTube playlist, extracts each video's transcript (captions
 * via yt-dlp), generates study-note Markdown with OpenRouter, and writes a
 * bundle JSON that KnowledgeOS imports (Settings -> Your data -> Import playlist
 * notes). It never touches the browser DB directly — the app owns storage.
 *
 * This is TypeScript that imports app source (src/lib/**) and a server module
 * (server/ytdlp.mjs), so it is meant to be bundled with esbuild before running:
 *
 *   node_modules/.bin/esbuild scripts/playlist-ingest.ts \
 *     --bundle --platform=node --format=esm --outfile=$TMP/pi.mjs
 *   OPENROUTER_API_KEY=sk-or-... node $TMP/pi.mjs <playlistUrl> --start 3 --end 7 --out playlist-notes.json
 *
 * The .claude/skills/playlist-notes skill wraps these two steps.
 *
 * Requirements:
 *   OPENROUTER_API_KEY   (required) OpenRouter key for generation
 *   KNOWLEDGEOS_MODEL        (optional) override model id (default: engine's free tier)
 *   KNOWLEDGEOS_LANG         (optional) note language (default: English)
 */

import path from "node:path";
import fs from "node:fs";
// @ts-expect-error — plain-JS Node module, no type declarations
import { enumeratePlaylist, extractYoutube } from "../server/ytdlp.mjs";
import { OpenRouterEngine } from "../src/lib/engine/openrouter";
import { resilient } from "../src/lib/engine/resilient";
import { generateNoteMarkdown } from "../src/lib/generation/noteMarkdown";
import { BUNDLE_KIND, BUNDLE_VERSION, type PlaylistBundle, type PlaylistBundleItem } from "../src/lib/import";

const CACHE_DIR = path.join(process.cwd(), "node_modules", ".cache", "knowledgeos");

interface Args {
  playlistUrl: string;
  start: number;
  end: number | null;
  all: boolean;
  out: string;
  lang: string;
  list: boolean;
}

function parseArgs(argv: string[]): Args {
  const positional: string[] = [];
  const opts: Record<string, string | boolean> = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith("--")) {
      const key = a.slice(2);
      const next = argv[i + 1];
      if (next && !next.startsWith("--")) {
        opts[key] = next;
        i++;
      } else {
        opts[key] = true;
      }
    } else {
      positional.push(a);
    }
  }
  const playlistUrl = positional[0];
  if (!playlistUrl) {
    throw new Error(
      "Usage: playlist-ingest <playlistUrl> [--list] [--start N] [--end M | --all] [--out file.json] [--lang English]",
    );
  }
  return {
    playlistUrl,
    start: opts.start ? Number(opts.start) : 1,
    end: opts.all ? null : opts.end ? Number(opts.end) : null,
    all: Boolean(opts.all),
    out: typeof opts.out === "string" ? opts.out : "playlist-notes.json",
    lang: typeof opts.lang === "string" ? opts.lang : process.env.KNOWLEDGEOS_LANG || "English",
    list: Boolean(opts.list || opts["dry-run"]),
  };
}

function log(msg: string): void {
  process.stderr.write(`${msg}\n`);
}

/* Resolve the OpenRouter key: explicit env var wins, else the key the app
   bridged to disk (vite.cli-key-plugin.ts writes node_modules/.cache/nitroai/
   openrouter.key when you save an sk-or- key in the UI). */
function resolveApiKey(): string | undefined {
  const fromEnv = process.env.OPENROUTER_API_KEY?.trim();
  if (fromEnv) return fromEnv;
  try {
    const fromFile = fs.readFileSync(path.join(CACHE_DIR, "openrouter.key"), "utf8").trim();
    if (fromFile) return fromFile;
  } catch {
    /* no bridged key file */
  }
  return undefined;
}

/* Load items from an existing bundle so a re-run resumes rather than restarts.
   Tolerates a missing/corrupt file (returns []). */
function loadExistingItems(outPath: string): PlaylistBundleItem[] {
  try {
    const parsed = JSON.parse(fs.readFileSync(outPath, "utf8")) as { items?: unknown };
    if (Array.isArray(parsed.items)) {
      return parsed.items.filter(
        (i): i is PlaylistBundleItem =>
          !!i && typeof (i as PlaylistBundleItem).videoId === "string",
      );
    }
  } catch {
    /* no or invalid existing file — start fresh */
  }
  return [];
}

/* Persist the whole bundle atomically (temp file + rename) so a kill mid-write
   can't corrupt it. Called after EVERY video so completed notes are never lost
   to an interruption or a rate-limit stop. */
function writeBundle(
  outPath: string,
  byVideo: Map<string, PlaylistBundleItem>,
  playlistUrl: string,
): void {
  const items = Array.from(byVideo.values()).sort(
    (a, b) => (a.playlistIndex ?? 1e9) - (b.playlistIndex ?? 1e9),
  );
  const bundle: PlaylistBundle = {
    version: BUNDLE_VERSION,
    kind: BUNDLE_KIND,
    source: { playlistUrl },
    createdAt: Date.now(),
    items,
  };
  const tmp = `${outPath}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(bundle, null, 2));
  fs.renameSync(tmp, outPath);
}

function logSummary(outPath: string, byVideo: Map<string, PlaylistBundleItem>): void {
  const items = Array.from(byVideo.values());
  const ok = items.filter((i) => i.status === "ok").length;
  const skipped = items.filter((i) => i.status === "skipped").length;
  const failed = items.filter((i) => i.status === "error").length;
  log("");
  log(`${outPath}: ${ok} ok, ${skipped} skipped (no captions), ${failed} failed — ${items.length} in bundle.`);
  log("Re-run the same command to resume — already-done videos are skipped, so no quota is wasted.");
  log("Then: KnowledgeOS → Settings → Your data → Import playlist notes (JSON).");
}

async function main(): Promise<void> {
  const args = parseArgs(process.argv.slice(2));

  log(`Enumerating playlist: ${args.playlistUrl}`);
  const entries = (await enumeratePlaylist(args.playlistUrl, CACHE_DIR)) as Array<{
    index: number;
    videoId: string;
    title: string | null;
    url: string;
  }>;
  log(`Playlist has ${entries.length} videos.`);

  // --list: show the index -> title map and exit. Use this to pick --start/--end
  // correctly, since a playlist's position often differs from a "Day N" title
  // (an intro video at position 1 shifts everything by one).
  if (args.list) {
    for (const e of entries) {
      process.stdout.write(`${String(e.index).padStart(3)}  ${e.videoId}  ${e.title ?? ""}\n`);
    }
    log(`\n${entries.length} videos. Re-run with --start/--end (playlist index, from the left column).`);
    return;
  }

  const selected = entries.filter(
    (e) => e.index >= args.start && (args.end == null || e.index <= args.end),
  );
  const rangeLabel = args.end == null ? `${args.start}→end` : `${args.start}–${args.end}`;
  log(`Selected ${selected.length} videos (playlist index ${rangeLabel}).`);

  /* Resume: seed from any existing bundle so completed notes are preserved and
     already-"ok" videos are skipped. Out-of-range items in the file are kept. */
  const byVideo = new Map<string, PlaylistBundleItem>();
  for (const it of loadExistingItems(args.out)) byVideo.set(it.videoId, it);
  const writeNow = () => writeBundle(args.out, byVideo, args.playlistUrl);

  if (selected.length === 0) {
    log("Nothing to do. Check --start/--end against the playlist size (see --list).");
    writeNow(); // preserves any existing bundle; writes an empty one otherwise
    return;
  }

  // Only videos not already completed need work — the rest are reused for free.
  const todo = selected.filter((e) => byVideo.get(e.videoId)?.status !== "ok");
  const reused = selected.length - todo.length;
  if (reused) log(`${reused} of ${selected.length} already done in ${args.out} — skipping those.`);
  if (todo.length === 0) {
    log("All selected videos are already generated. Nothing to do.");
    writeNow();
    logSummary(args.out, byVideo);
    return;
  }

  const apiKey = resolveApiKey();
  if (!apiKey) {
    throw new Error(
      "No OpenRouter key found. Either save your sk-or-... key in KnowledgeOS " +
        "(Settings → Cloud) with the dev server running, or set OPENROUTER_API_KEY.",
    );
  }
  const engine = resilient(new OpenRouterEngine(apiKey, process.env.KNOWLEDGEOS_MODEL || undefined));

  for (const entry of todo) {
    const label = `[${entry.index}] ${entry.title ?? entry.videoId}`;
    try {
      log(`${label} — extracting transcript…`);
      const extracted = await extractYoutube(entry.url, CACHE_DIR);
      const title = (extracted.title || entry.title || "").trim() || null;

      if (!extracted.transcript || !extracted.transcript.trim()) {
        log(`${label} — SKIPPED (no captions; audio-only transcription isn't supported in the CLI).`);
        byVideo.set(entry.videoId, {
          videoId: entry.videoId,
          url: entry.url,
          title,
          playlistIndex: entry.index,
          language: args.lang,
          sourceText: "",
          markdown: "",
          status: "skipped",
          error: "no captions available",
        });
        writeNow();
        continue;
      }

      log(`${label} — generating notes…`);
      const markdown = await generateNoteMarkdown(engine, extracted.transcript, args.lang);
      byVideo.set(entry.videoId, {
        videoId: entry.videoId,
        url: entry.url,
        title,
        playlistIndex: entry.index,
        language: args.lang,
        sourceText: extracted.transcript,
        markdown,
        status: "ok",
      });
      writeNow(); // <-- persist after EVERY success; a later stop never loses this
      log(`${label} — done.`);
    } catch (err) {
      const message = err instanceof Error ? err.message : "generation failed";
      log(`${label} — ERROR: ${message}`);
      byVideo.set(entry.videoId, {
        videoId: entry.videoId,
        url: entry.url,
        title: entry.title,
        playlistIndex: entry.index,
        language: args.lang,
        sourceText: "",
        markdown: "",
        status: "error",
        error: message,
      });
      writeNow();
      // Daily free-tier cap: the rest would just error too (after wasting
      // backoff on each). Stop now; re-running later resumes cleanly.
      if (/rate.?limit|free-models-per-day|quota/i.test(message)) {
        log("Daily free-tier limit reached — stopping. Re-run the same command later to resume where this left off.");
        break;
      }
    }
  }

  logSummary(args.out, byVideo);
}

main().catch((err) => {
  log(`Fatal: ${err instanceof Error ? err.message : String(err)}`);
  process.exit(1);
});
