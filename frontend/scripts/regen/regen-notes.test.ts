/* Regenerate CKO-backed notes through the ONE note generator: media-worker's generate_notes
   capability (trial run, exactly as the app's Regenerate does -- regenerateNote.ts), then the app's
   own markdownToBlocks -> embedFramesAndProvenance -> stampGeneratedBlocks. No client-side generation.
   REGEN_APPLY=1 overwrites the note's blocks via the artifacts API with If-Match; otherwise writes
   sample files only. Refuses to run if REGEN_OUT already holds files for a sid (an earlier run's
   <sid>.old.json is the only copy of that note's previous version).
   env: REGEN_SIDS (comma list), REGEN_OUT (dir), MEDIA_WORKER_API_KEY, REGEN_APPLY */
import { test } from "vitest";
import { writeFileSync, mkdirSync, existsSync } from "node:fs";

const KEY = process.env.MEDIA_WORKER_API_KEY ?? "";
const MW = "http://127.0.0.1:9000";  // "http://localhost:9000" is a legacy literal the CKO config deliberately clears
const store = new Map<string, string>([["knowledgeos.ckoBaseUrl", MW], ["knowledgeos.ckoApiKey", KEY]]);
(globalThis as any).localStorage = {
  getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v),
  removeItem: (k: string) => store.delete(k), clear: () => store.clear(), key: () => null, length: 0,
};

async function api(path: string, init: RequestInit = {}) {
  const r = await fetch(MW + path, { ...init, headers: { "X-API-Key": KEY, "Content-Type": "application/json", ...(init.headers ?? {}) } });
  if (!r.ok) throw new Error(`${init.method ?? "GET"} ${path} -> ${r.status} ${await r.text()}`);
  return { json: await r.json(), etag: r.headers.get("ETag") };
}

test("regenerate notes", async () => {
  const { markdownToBlocks } = await import("../../src/lib/markdown");
  const { embedFramesAndProvenance } = await import("../../src/lib/cko/embedFrames");
  const { stampGeneratedBlocks } = await import("../../src/lib/generation/identity");
  const { ckoGetSource, ckoRunCapability, ckoPollCapabilityRun, sourceStampFrom } = await import("../../src/lib/cko/client");
  const sids = (process.env.REGEN_SIDS ?? "").split(",").filter(Boolean);
  const out = process.env.REGEN_OUT!; mkdirSync(out, { recursive: true });
  const apply = process.env.REGEN_APPLY === "1";
  for (const sid of sids) {
    if (existsSync(`${out}/${sid}.old.json`)) throw new Error(`${out}/${sid}.old.json exists -- use a fresh REGEN_OUT`);
  }
  const list: any = (await api("/artifacts/notes")).json;
  const notes: any[] = list.notes ?? list;
  for (const sid of sids) {
    const t0 = Date.now();
    let note: any, etag: string | null = null;
    for (const n of notes) {
      const g = await api(`/artifacts/notes/${n.id}`);
      if ((g.json.sourceId ?? g.json.blocks?.find((b: any) => b.sourceId)?.sourceId) === sid) { note = g.json; etag = g.etag; break; }
    }
    if (!note) { console.log(`${sid}: no note, skipped`); continue; }
    const stamp = await ckoGetSource(sid).then(sourceStampFrom).catch(() => undefined);   // read BEFORE the digest (I-NC20)
    const { run_id } = await ckoRunCapability("generate_notes", sid, { trial: true });
    const run = await ckoPollCapabilityRun(run_id);
    const md = (run.output as { markdown?: string } | null)?.markdown;
    if (run.state === "failed" || run.state === "cancelled" || !md) { console.log(`${sid}: capability ${run.state} ${run.error ?? ""}`); continue; }
    let blocks = markdownToBlocks(md);
    try { blocks = await embedFramesAndProvenance(sid, blocks); } catch (e) { console.warn(`  frames skipped: ${e}`); }
    blocks = stampGeneratedBlocks(blocks);
    const stats = (bs: any[]) => ({ blocks: bs.length, chars: bs.map((b) => b.text ?? "").join("\n").length,
      frames: bs.filter((b) => b.framePath).length, stamps: new Set(bs.map((b) => b.text ?? "").join(" ").match(/\[\d\d:\d\d\]/g) ?? []).size });
    const rec = { sid, run_id, title: note.title, old: stats(note.blocks), new: stats(blocks), secs: Math.round((Date.now() - t0) / 1000) };
    writeFileSync(`${out}/${sid}.old.json`, JSON.stringify(note, null, 1));
    writeFileSync(`${out}/${sid}.new.md`, md);
    writeFileSync(`${out}/${sid}.new.blocks.json`, JSON.stringify(blocks, null, 1));
    if (apply) {
      const fresh = await api(`/artifacts/notes/${note.id}`);
      const updated = { ...fresh.json, blocks, updatedAt: Date.now(), ...(stamp ?? {}) };
      await api(`/artifacts/notes/${note.id}`, { method: "PUT", body: JSON.stringify(updated), headers: { "If-Match": fresh.etag ?? "" } });
      (rec as any).written = true;
    }
    console.log(JSON.stringify(rec));
  }
}, 0);
