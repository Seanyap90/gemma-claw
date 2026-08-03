/* Shared yt-dlp extraction — used by BOTH the vite dev/preview plugin
 * (vite.youtube-plugin.ts) and the packaged Electron shell's local server
 * (server/httpServer.mjs). YouTube's PoToken/BotGuard gate empties in-browser
 * caption fetches, so the only reliable free path is a local yt-dlp process:
 * captions first, audio fallback for Whisper. yt-dlp is auto-downloaded on
 * first use so a non-technical user installs nothing by hand.
 */

import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { promisify } from "node:util";

const execFileP = promisify(execFile);
const RUN_TIMEOUT_MS = 300_000;
const AUDIO_EXTS = new Set(["m4a", "webm", "mp3", "opus", "wav", "mp4", "aac", "ogg"]);

function ytdlpAsset() {
  if (process.platform === "win32") return "yt-dlp.exe";
  if (process.platform === "darwin") return "yt-dlp_macos";
  return "yt-dlp";
}

/* Download the official standalone yt-dlp build once into `dir`; return its
   path. The caller passes a persistent, writable dir (a cache dir in dev, the
   app's userData/bin in the packaged app). */
export async function ensureYtdlp(dir) {
  fs.mkdirSync(dir, { recursive: true });
  const bin = path.join(dir, process.platform === "win32" ? "yt-dlp.exe" : "yt-dlp");
  if (fs.existsSync(bin)) return bin;
  const url = `https://github.com/yt-dlp/yt-dlp/releases/latest/download/${ytdlpAsset()}`;
  const res = await fetch(url, { headers: { "user-agent": "KnowledgeOS" } });
  if (!res.ok) throw new Error(`Couldn't download yt-dlp (${res.status})`);
  fs.writeFileSync(bin, Buffer.from(await res.arrayBuffer()));
  if (process.platform !== "win32") fs.chmodSync(bin, 0o755);
  return bin;
}

/* Strip WEBVTT headers/timing/markup to plain text, de-duplicating the rolling
   repeated lines auto-subs emit. */
export function vttToText(vtt) {
  const out = [];
  for (const raw of vtt.split("\n")) {
    const line = raw.trim();
    if (
      !line ||
      line === "WEBVTT" ||
      line.includes("-->") ||
      line.startsWith("Kind:") ||
      line.startsWith("Language:")
    ) {
      continue;
    }
    const text = line.replace(/<[^>]*>/g, "").trim();
    if (!text || out[out.length - 1] === text) continue;
    out.push(text);
  }
  return out.join(" ");
}

async function runYtdlp(bin, args) {
  try {
    const { stdout, stderr } = await execFileP(bin, args, {
      timeout: RUN_TIMEOUT_MS,
      maxBuffer: 64 * 1024 * 1024,
    });
    return { ok: true, stdout, stderr };
  } catch (err) {
    return { ok: false, stdout: err.stdout ?? "", stderr: err.stderr ?? err.message ?? "yt-dlp failed" };
  }
}

/* Enumerate a YouTube playlist WITHOUT downloading anything. Returns an ordered
   list of { index, videoId, title, url } — `index` is yt-dlp's 1-based
   playlist_index. Unlike extractYoutube this deliberately does NOT pass
   --no-playlist: here we want the whole list. `--flat-playlist` makes it fast
   (metadata only, no per-video probing). */
export async function enumeratePlaylist(url, binDir) {
  const bin = await ensureYtdlp(binDir);
  const run = await runYtdlp(bin, [
    "--no-warnings", "--flat-playlist",
    "--print", "%(playlist_index)s\t%(id)s\t%(title)s",
    url,
  ]);
  if (!run.ok) {
    throw new Error(`yt-dlp playlist enumeration failed: ${run.stderr.trim().slice(0, 400)}`);
  }
  const entries = [];
  for (const line of run.stdout.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const tab = trimmed.indexOf("\t");
    const tab2 = trimmed.indexOf("\t", tab + 1);
    if (tab < 0 || tab2 < 0) continue;
    const index = Number(trimmed.slice(0, tab));
    const videoId = trimmed.slice(tab + 1, tab2);
    const title = trimmed.slice(tab2 + 1);
    if (!Number.isFinite(index) || !videoId) continue;
    entries.push({
      index,
      videoId,
      title: title || null,
      url: `https://www.youtube.com/watch?v=${videoId}`,
    });
  }
  return entries;
}

/* Extract a YouTube URL. Returns { transcript, audioBase64, audioExt, title }
   — the same shape the desktop Rust command returns, so the client handles
   both identically. `binDir` is where yt-dlp is cached/downloaded. */
export async function extractYoutube(url, binDir) {
  const bin = await ensureYtdlp(binDir);
  const dir = fs.mkdtempSync(
    path.join(os.tmpdir(), `knowledgeos-yt-${createHash("sha1").update(url).digest("hex").slice(0, 8)}-`),
  );
  const outTmpl = path.join(dir, "%(id)s.%(ext)s");
  try {
    /* --no-playlist: a URL copied while browsing a playlist (?v=X&list=Y&index=N)
       must resolve to ONLY video X. Without this flag yt-dlp treats such a URL
       as "play the whole playlist starting here," writing every video's
       captions into `dir` — the loop below would then pick whichever .vtt
       file happened to sort first, silently returning a transcript from the
       wrong video. */
    const titleRun = await runYtdlp(bin, ["--no-warnings", "--no-playlist", "--print", "title", url]);
    const title = titleRun.ok ? titleRun.stdout.trim() || null : null;

    // 1) captions (human + auto)
    await runYtdlp(bin, [
      "--no-warnings", "--no-playlist", "--skip-download", "--write-auto-sub", "--write-sub",
      "--sub-langs", "en.*", "--sub-format", "vtt", "-o", outTmpl, url,
    ]);
    for (const entry of fs.readdirSync(dir)) {
      if (!entry.endsWith(".vtt")) continue;
      const text = vttToText(fs.readFileSync(path.join(dir, entry), "utf8"));
      if (text.split(/\s+/).length > 5) {
        return { transcript: text, audioBase64: null, audioExt: null, title };
      }
    }

    // 2) audio fallback (Whisper accepts m4a/webm/mp3/wav/ogg)
    const audioRun = await runYtdlp(bin, ["--no-warnings", "--no-playlist", "-f", "bestaudio", "-o", outTmpl, url]);
    if (!audioRun.ok) throw new Error(`yt-dlp failed: ${audioRun.stderr.trim().slice(0, 400)}`);
    for (const entry of fs.readdirSync(dir)) {
      const ext = path.extname(entry).slice(1).toLowerCase();
      if (!AUDIO_EXTS.has(ext)) continue;
      const audio = fs.readFileSync(path.join(dir, entry));
      return { transcript: null, audioBase64: audio.toString("base64"), audioExt: ext, title };
    }
    throw new Error("yt-dlp couldn't get captions or audio for this video.");
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
