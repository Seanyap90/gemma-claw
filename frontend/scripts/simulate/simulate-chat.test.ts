/* Pose a learner's messages to production KnowledgeOS as ONE conversation, through the app's own chat code
   (noteChat.ts askAboutSource / askAboutCorpus): same retrieval, whole-source decision, templates, history
   window, grounding (goclaw decide stage + context providers) and chained cards as the UI. History is
   KnowledgeOS's own earlier answers, exactly as the app would build it. Nothing is written to notes or chat
   history (the UI component does that); goclaw sessions and diagnosis episodes use evalreplay-sim- keys.
   SIM_EXTRA (optional JSON {turn id: [passages]}): those passages are prepended to what retrieval returns for
   that turn -- a simulated reference shelf retrieved alongside the course. SIM_TURNS: comma list of turn ids.
   SIM_FRESH=1: every turn starts a new conversation (no history), for per-turn checks.
   SIM_SOURCES (optional JSON [{sourceId, title}]): the note list LibraryChat passes for source anchoring.
   SIM_PREFS (optional JSON): engine prefs for the run (e.g. {"pasteOnlyAskEnabled":true}).
   env: SIM_FILE (turns JSON, eval/replay/sim/<name>.json), SIM_OUT (dir), SIM_ARMS (note,corpus),
        SIM_N (samples per arm), MEDIA_WORKER_API_KEY, GOCLAW_WS (default ws://127.0.0.1:18789/ws) */
import { test, vi } from "vitest";
import { readFileSync, writeFileSync, mkdirSync, appendFileSync } from "node:fs";
import { randomBytes } from "node:crypto";

const KEY = process.env.MEDIA_WORKER_API_KEY ?? "";
const MW = "http://127.0.0.1:9000";  // "http://localhost:9000" is a legacy literal the CKO config deliberately clears
const store = new Map<string, string>([["knowledgeos.ckoBaseUrl", MW], ["knowledgeos.ckoApiKey", KEY]]);
// SIM_PREFS (optional JSON): engine prefs for this run, e.g. {"pasteOnlyAskEnabled":true} (stored as the UI would).
if (process.env.SIM_PREFS) store.set("nitroai.prefs", process.env.SIM_PREFS);
(globalThis as any).localStorage = {
  getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v),
  removeItem: (k: string) => store.delete(k), clear: () => store.clear(), key: () => null, length: 0,
};

const extra = { current: [] as any[] };
vi.mock("../../src/lib/cko/client", async (importOriginal) => {
  const orig: any = await importOriginal();
  return { ...orig, ckoRetrieve: async (...args: any[]) => [...extra.current, ...(await orig.ckoRetrieve(...args))] };
});

test("simulate a learner conversation", async () => {
  const { askAboutSource, askAboutCorpus } = await import("../../src/lib/chat/noteChat");
  const { GoclawClient } = await import("../../src/lib/chat/goclawClient");
  const sim = JSON.parse(readFileSync(process.env.SIM_FILE!, "utf8"));
  const out = process.env.SIM_OUT!; mkdirSync(out, { recursive: true });
  const arms = (process.env.SIM_ARMS ?? "note,corpus").split(",");
  const n = Number(process.env.SIM_N ?? "1");
  const nonce = randomBytes(3).toString("hex");
  const extraByTurn = process.env.SIM_EXTRA ? JSON.parse(readFileSync(process.env.SIM_EXTRA, "utf8")) : {};
  const only = process.env.SIM_TURNS ? new Set(process.env.SIM_TURNS.split(",")) : null;
  const fresh = process.env.SIM_FRESH === "1";
  const sources = process.env.SIM_SOURCES ? JSON.parse(readFileSync(process.env.SIM_SOURCES, "utf8")) : [];
  for (let s = 0; s < n; s++) {
    for (const arm of arms) {
      const client = new GoclawClient(process.env.GOCLAW_WS ?? "ws://127.0.0.1:18789/ws",
                                      (u: string) => new WebSocket(u) as any);
      await client.connect();
      const conv = `evalreplay-sim-${nonce}-${arm}-s${s}`;
      const recent: { role: "user" | "assistant"; content: string }[] = [];
      for (const turn of sim.turns) {
        if (only && !only.has(turn.id)) continue;
        if (fresh) recent.length = 0;
        extra.current = (extraByTurn[turn.id] ?? []).map((p: any) => ({ ...p, timestamp: null, content_type: "reference" }));
        const t0 = Date.now();
        let res: any, error: string | null = null;
        const key = fresh ? `${conv}-${turn.id}` : conv;
        try {
          res = arm === "note"
            ? await askAboutSource(client as any, sim.source_id, key, turn.message, [...recent])
            : await askAboutCorpus(client as any, turn.message, key, [...recent], undefined, sources);
        } catch (e) { error = String(e); res = { text: "" }; }
        const row = {
          arm, sample: s, turn: turn.id, extra_passages: extra.current.length, secs: Math.round((Date.now() - t0) / 1000), error,
          answer: res.text, degraded: res.degraded, decisions: res.decisions,
          claim_verify: res.claimVerification ? (res.claimVerification.claims ?? []).map((c: any) => c.classification) : null,
          general_reference: res.generalReference ?? null, synthesized: res.synthesized ?? null,
          passages: (res.passages ?? res.results ?? []).length,
          learner_text_trimmed: res.learnerTextTrimmed ?? null,
          decision_notice: res.decisionNotice ?? null,
        };
        appendFileSync(`${out}/answers.jsonl`, JSON.stringify(row) + "\n");
        console.log(`[${arm} s${s}] ${turn.id}: ${(res.text ?? "").length} chars (${row.secs}s)${error ? " ERROR " + error : ""}`);
        recent.push({ role: "user", content: turn.message }, { role: "assistant", content: res.text ?? "" });
      }
      client.close();
    }
  }
  writeFileSync(`${out}/meta.json`, JSON.stringify({ sim_file: process.env.SIM_FILE, arms, n, nonce, prefs: process.env.SIM_PREFS ?? null }, null, 1));
}, 0);
