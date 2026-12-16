/* Readable citations.

   The model copies a passage header such as `[source_id: 3xraEGGQJDY | chunk: 34]` into its answer. Nothing
   about that tells a person which video, PDF or article it is. This module finds those references in an answer
   and rewrites them, for display only, into a name the learner recognises plus where in it:

       🎬 Day 39/40 - Troubleshooting Worker N… · 09:33      📄 CKA Study Guide · p. 12      📰 Some Article · § Networking

   Nothing here depends on how a title is written or on the subject. The name is the learner's own note title if a
   note exists, else the source's title; the place comes from the source's locator, which has one grammar per media
   type (media-worker/locator.py). Pure functions: no fetching, no React. The stored answer is never changed. */

export type CiteStyle = "name" | "full" | "code";

export interface CiteRef {
  raw: string;
  sourceId: string;
  chunks: number[];
  start: number;
  end: number;
  /* the reference opened a `code span` of quoted text: the chip replaces the opening backtick, which is put back after it */
  reopen?: boolean;
}

export interface SourceInfo {
  /* the source's own title; absent until loaded */
  title?: string;
  type?: string;
  /* the id is not in the library (a model can invent one) */
  unknown?: boolean;
  /* chunk_index -> the locator(s) that index can mean, e.g. ["[09:33]"] or ["p12¶3"]. A chunk number is only unique
     within one kind of chunk (a video's transcript and its on-screen text both have a chunk 15), so there can be two. */
  locators?: Record<number, string[]>;
  /* the learner's own note for this source, if there is one */
  noteId?: string;
  noteTitle?: string;
  /* the model mistyped the id and this is the source it meant */
  realId?: string;
}

export interface SourceEntry {
  sourceId: string;
  name: string;
  fullName: string;
  type: string;
  icon: string;
  places: string[];
  noteId?: string;
  unknown: boolean;
  /* 1, 2, ... among the answer's sources of the same media type (the "short code" style) */
  n: number;
}

/* ---- finding citations ----------------------------------------------------------------------------------------- */

/* Forms seen in real answers (the model mangles the separator and sometimes drops the label):
     [source_id: X | chunk: 34]   (source_id: X, chunk 34)   [source_id: X | chunks: 34, 36]   [source_id: X]
     (Source: X | chunk: 31)   [source_id: X%7Cchunk: 31]   [source_id: X /chunk: 35]   [X | chunk: 47]   [source_ID: X chunk: 36]
     (quoted, with markdown-escaped underscores)   `source_id: X`   source_id: X
   The model also writes markdown-escaped forms -- `\[source\_id: X | chunk: 32\]`, escaped bracket and label -- in
   close to half of stored answers; a rendered page hides the backslashes, so they are read the same way.
   A reference with no `source_id` label is only taken inside brackets and together with a chunk number, so ordinary
   prose such as "Source: the official docs" or "[1]" is never mistaken for one. */
const SEP = String.raw`(?:\s|%7C|[|,;/_])*`;
const ID = String.raw`(?:[A-Za-z0-9-]|\\?_(?!${SEP}chunks?\b))+`;
const CHUNKS = String.raw`chunks?:?\s*(\d+(?:\s*(?:,|&|and|-|–)\s*\d+)*)`;
const LABELED = String.raw`(source\\?[_ ]id|sources?|src)\s*:\s*["']?(${ID})["']?(?:${SEP}${CHUNKS})?`;
const UNLABELED = String.raw`["']?(${ID})["']?${SEP}${CHUNKS}`;
const CITE_RE = new RegExp(String.raw`(?:\\?[\[(]\s*(?:${LABELED}|${UNLABELED})\s*\\?[\])]|${LABELED})`, "gi");
/* capture groups: enclosed+labeled 1-3, enclosed+unlabeled 4-5, bare+labeled 6-8 */

/* Text inside fenced code blocks is code, not prose: citations there are left alone. */
function codeRanges(md: string): Array<[number, number]> {
  const out: Array<[number, number]> = [];
  const fence = /^(```|~~~)[^\n]*\n[\s\S]*?(?:\n\1[^\n]*(?=\n|$)|$)/gm;
  for (let m; (m = fence.exec(md)); ) out.push([m.index, m.index + m[0].length]);
  return out;
}

export function findCitations(md: string): CiteRef[] {
  const skip = codeRanges(md);
  const refs: CiteRef[] = [];
  CITE_RE.lastIndex = 0;
  for (let m; (m = CITE_RE.exec(md)); ) {
    const label = (m[1] ?? m[6] ?? "").toLowerCase().replace(/\\/g, "");
    const idText = m[2] ?? m[4] ?? m[7];
    const chunkText = m[3] ?? m[5] ?? m[8];
    if (!idText) continue;
    if (label && !/^source[_ ]id$/.test(label) && !chunkText) continue; // loose label without a chunk number: just prose
    let start = m.index;
    let end = m.index + m[0].length;
    if (skip.some(([a, b]) => start >= a && start < b)) continue;
    /* inside an inline `code span`: a chip cannot render there. If the span holds only this reference the
       backticks are dropped with it; if it holds other text (a quoted passage) the reference is left as written. */
    const line = md.slice(md.lastIndexOf("\n", start - 1) + 1, start);
    let reopen = false;
    if (((line.match(/`/g) ?? []).length & 1) === 1) {
      const rest = md.slice(end, md.indexOf("\n", end) === -1 ? md.length : md.indexOf("\n", end));
      if (md[start - 1] === "`" && md[end] === "`") { start -= 1; end += 1; }
      else if (md[start - 1] === "`" && rest.includes("`")) { start -= 1; reopen = true; } // `[cit] quoted passage...`
      else continue;
    }
    refs.push({
      raw: md.slice(start, end),
      sourceId: idText.replace(/\\_/g, "_"),
      chunks: chunkText ? (chunkText.match(/\d+/g) ?? []).map(Number) : [],
      start,
      end,
      ...(reopen ? { reopen } : {}),
    });
  }
  return refs;
}

/* ---- names, icons, places -------------------------------------------------------------------------------------- */

const ICONS: Record<string, [string, string]> = {
  youtube_video: ["🎬", "Video"],
  course_recording: ["🎬", "Video"],
  article: ["📰", "Article"],
  pdf_born: ["📄", "PDF"],
  pdf_ocr: ["📄", "PDF"],
  docx: ["📃", "Document"],
  ppt: ["📊", "Slides"],
  repo: ["💻", "Code"],
  audio: ["🎧", "Audio"],
};

export function typeIcon(type?: string): string {
  return (type && ICONS[type]?.[0]) || "📎";
}

export function typeWord(type?: string): string {
  return (type && ICONS[type]?.[1]) || "Source";
}

/* Cut at a whole word, never mid-word, with an ellipsis. No assumption about separators or title shape. */
export function shortName(name: string, max = 40): string {
  const n = name.replace(/\s+/g, " ").trim();
  if (n.length <= max) return n;
  const cut = n.slice(0, max + 1);
  const at = cut.lastIndexOf(" ");
  return `${(at > max * 0.5 ? cut.slice(0, at) : n.slice(0, max)).replace(/[\s,.;:\-–—|/]+$/, "")}…`;
}

/* One grammar per media type, from the CKO's locator ladder. Anything unrecognised is shown as it is. */
export function placeLabel(locator: string | null | undefined): string | null {
  if (!locator) return null;
  const s = locator.trim().replace(/^\[/, "").replace(/\]$/, "");
  let m = /^(\d+):(\d{2})$/.exec(s);
  if (m) {
    const mm = Number(m[1]);
    return mm >= 60 ? `${Math.floor(mm / 60)}:${String(mm % 60).padStart(2, "0")}:${m[2]}` : `${String(mm).padStart(2, "0")}:${m[2]}`;
  }
  if ((m = /^p(\d+)(?:¶\d+)?$/.exec(s))) return `p. ${m[1]}`;
  if ((m = /^p(\d+)#/.exec(s))) return `p. ${m[1]}`;
  if ((m = /^§(.+?)(?:#\d+)?$/.exec(s))) return `§ ${m[1].trim()}`;
  if ((m = /^(.+)#L(\d+)-L(\d+)$/.exec(s))) return `${m[1]}:L${m[2]}-${m[3]}`;
  return s || null;
}

/* ---- rewriting ------------------------------------------------------------------------------------------------- */

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

export interface CitedAnswer {
  /* markdown with citation chips written as inline HTML (rendered and sanitised by renderMarkdown) */
  md: string;
  /* one entry per distinct source, in order of first appearance */
  sources: SourceEntry[];
}

export function applyCitations(md: string, info: (id: string) => SourceInfo | undefined, style: CiteStyle): CitedAnswer {
  const refs = findCitations(md);
  const entries = new Map<string, SourceEntry>();
  const labels = new Map<string, string>(); // chip text -> source id, to keep two different sources apart
  const perType = new Map<string, number>();
  let out = "";
  let at = 0;

  for (const ref of refs) {
    const i = info(ref.sourceId);
    if (!i || (i.title === undefined && !i.unknown)) continue; // not loaded yet: leave the raw text for now
    /* a [mm:ss] the model wrote right after the reference, or just before it, picks the matching candidate */
    const after = /^\s*\[(\d+:\d{2})\]/.exec(md.slice(ref.end, ref.end + 14));
    const before = [...md.slice(Math.max(0, ref.start - 300), ref.start).matchAll(/\[(\d+:\d{2})\]/g)].pop();
    const hints = [after?.[1], before?.[1]].map((h) => (h ? placeLabel(h) : null));
    const places = [...new Set(ref.chunks.map((c) => {
      const all = [...new Set((i.locators?.[c] ?? []).map((l) => placeLabel(l)).filter((p): p is string => !!p))];
      const pick = hints.find((h) => h && all.includes(h)); // the first hint that names one of the candidates
      return (pick ? [pick] : all).join(" / ");
    }).filter(Boolean))];
    const key = i.realId ?? ref.sourceId;   // a mistyped id and the right one are the same source
    let entry = entries.get(key);
    if (!entry) {
      const fullName = i.noteTitle?.trim() || i.title?.trim() || ref.sourceId;
      const type = i.type ?? "";
      perType.set(type, (perType.get(type) ?? 0) + 1);
      entry = { sourceId: key, name: fullName, fullName, type, icon: typeIcon(type), places: [], noteId: i.noteId, unknown: !!i.unknown, n: perType.get(type)! };
      entries.set(key, entry);
    }
    for (const p of places) if (!entry.places.includes(p)) entry.places.push(p);

    let text: string;
    if (entry.unknown) {
      text = "unknown source";
    } else {
      let name = style === "full" ? entry.fullName : style === "code" ? `${typeWord(entry.type)} ${entry.n}` : shortName(entry.fullName);
      const holder = labels.get(name);
      if (holder && holder !== key) {
        for (let n = 2; ; n++) if (!labels.has(`${name} (${n})`) || labels.get(`${name} (${n})`) === key) { name = `${name} (${n})`; break; }
      }
      labels.set(name, key);
      text = `${entry.icon} ${name}${places.length ? ` · ${places.join(", ")}` : ""}`;
    }

    const tip = entry.unknown
      ? `source_id ${ref.sourceId} is not in the library. The model may have invented it.`
      : `${typeWord(entry.type)}: ${entry.fullName}${places.length ? ` at ${places.join(", ")}` : ""} (id ${key}${i.realId ? `; the model wrote ${ref.sourceId}` : ""})`;
    const cls = `cite-chip${entry.unknown ? " cite-unknown" : ""}${entry.noteId ? " cite-link" : ""}`;
    const html = entry.noteId && !entry.unknown
      ? `<a class="${cls}" href="/notes/${esc(entry.noteId)}/editor" title="${esc(tip)}" data-cite-source="${esc(key)}">${esc(text)}</a>`
      : `<span class="${cls}" title="${esc(tip)}" data-cite-source="${esc(key)}">${esc(text)}</span>`;
    out += md.slice(at, ref.start) + html + (ref.reopen ? "`" : "");
    at = ref.end;
  }
  return { md: out + md.slice(at), sources: [...entries.values()] };
}

/* A structured `source` field (e.g. "Q9fHJLSyd7Q/chunk: 31") as a reference, or null when it is not one. */
export function parseSourceField(text: string): Pick<CiteRef, "sourceId" | "chunks"> | null {
  const r = findCitations(`[${text.trim()}]`)[0];
  return r ? { sourceId: r.sourceId, chunks: r.chunks } : null;
}
