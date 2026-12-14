/* Ingest YouTube URLs into the CKO and create each one's note through the app's OWN functions --
   the same sequence as pipeline.ts createNoteFromSources' CKO branch: ingestCkoSource -> stamp (read
   BEFORE generation, I-NC20) -> generate_notes (trial) -> markdownToBlocks -> embedFramesAndProvenance
   -> stampGeneratedBlocks -> createNoteForSource (server-side one-note-per-source). No client-side
   generation. Sequential on purpose: ingest is a single worker and generate_notes shares Gemma with chat.
   env: INGEST_URLS (comma list), INGEST_OUT (dir for per-video records), MEDIA_WORKER_API_KEY
   run:  REGEN_TEST=scripts/regen/ingest-notes.test.ts npx vitest run -c scripts/regen/vitest.regen.config.ts */
import { test } from "vitest";
import { writeFileSync, mkdirSync } from "node:fs";

const KEY = process.env.MEDIA_WORKER_API_KEY ?? "";
const MW = "http://127.0.0.1:9000";  // "http://localhost:9000" is a legacy literal the CKO config deliberately clears
const store = new Map<string, string>([["knowledgeos.ckoBaseUrl", MW], ["knowledgeos.ckoApiKey", KEY]]);
(globalThis as any).localStorage = {
  getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v),
  removeItem: (k: string) => store.delete(k), clear: () => store.clear(), key: () => null, length: 0,
};

test("ingest + notes", async () => {
  const { ingestCkoSource } = await import("../../src/lib/cko/ingest");
  const { ckoGetSource, ckoRunCapability, ckoPollCapabilityRun, sourceStampFrom } = await import("../../src/lib/cko/client");
  const { markdownToBlocks } = await import("../../src/lib/markdown");
  const { embedFramesAndProvenance } = await import("../../src/lib/cko/embedFrames");
  const { stampGeneratedBlocks } = await import("../../src/lib/generation/identity");
  const { createNoteForSource } = await import("../../src/lib/artifacts/client");
  const { uuid } = await import("../../src/lib/ids");
  const urls = (process.env.INGEST_URLS ?? "").split(",").filter(Boolean);
  const out = process.env.INGEST_OUT!; mkdirSync(out, { recursive: true });
  for (const url of urls) {
    const t0 = Date.now();
    const rec: any = { url, stages: [] as string[] };
    try {
      const res = await ingestCkoSource(url, (j) => {
        const s = `${j.state}/${j.stage ?? ""}`;
        if (rec.stages[rec.stages.length - 1] !== s) rec.stages.push(s);
      }, undefined, "youtube_video");
      Object.assign(rec, { sid: res.sourceId, title: res.title, visualStatus: res.visualStatus, degraded: res.degraded,
        ingestSecs: Math.round((Date.now() - t0) / 1000) });
      const stamp = await ckoGetSource(res.sourceId).then(sourceStampFrom).catch(() => undefined);
      const t1 = Date.now();
      const { run_id } = await ckoRunCapability("generate_notes", res.sourceId, { trial: true });
      const run = await ckoPollCapabilityRun(run_id);
      rec.run_id = run_id; rec.notesSecs = Math.round((Date.now() - t1) / 1000);
      const md = (run.output as { markdown?: string } | null)?.markdown;
      if (run.state === "failed" || run.state === "cancelled" || !md) throw new Error(`generate_notes ${run.state} ${run.error ?? ""}`);
      writeFileSync(`${out}/${res.sourceId}.notes.md`, md);
      let blocks = markdownToBlocks(md);
      try { blocks = await embedFramesAndProvenance(res.sourceId, blocks); } catch (e) { rec.framesSkipped = String(e); }
      blocks = stampGeneratedBlocks(blocks);
      const now = Date.now();
      const note: any = {
        id: uuid(), title: res.title, sourceKind: "youtube", sourceText: "", sourceId: res.sourceId,
        sourceMeta: { url, visualStatus: res.visualStatus }, blocks,
        createdAt: now, updatedAt: now, lastOpenedAt: now, ...(stamp ?? {}),
      };
      const { note: saved, created } = await createNoteForSource(note);
      Object.assign(rec, { noteId: saved.id, created, blocks: blocks.length,
        frames: blocks.filter((b: any) => b.framePath).length, chars: md.length });
    } catch (e) {
      rec.error = e instanceof Error ? e.message : String(e);
    }
    rec.totalSecs = Math.round((Date.now() - t0) / 1000);
    writeFileSync(`${out}/${rec.sid ?? encodeURIComponent(url)}.record.json`, JSON.stringify(rec, null, 1));
    console.log(JSON.stringify(rec));
  }
}, 0);
