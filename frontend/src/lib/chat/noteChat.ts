/* Note-scoped and corpus-scoped chat over goclaw's runtime (P6-2,
   NITRO-CKO-BACKLOG.md; I-NC11, §7.4, §6.11). Ties GoclawClient's raw
   JSON-RPC stream to either a specific CKO-backed note (a stable per-note
   session so history round-trips across turns, and a grounding instruction
   naming the note's source_id) or the whole library (a single fixed
   session, and a grounding instruction that omits source_id entirely --
   retrieve.sh's own source_id argument is optional, and SPEC §6.11 names
   "cross-source retrieval... plain HTTP on media-worker" as exactly this
   shape; no server change needed for the corpus-scoped half).

   The agent has exactly one tool, "bash" (goclaw.json5's allowlist gates it
   to retrieve.sh/digest.sh/etc by SCRIPT name, not by exposing them as
   separate tools -- see goclaw/vendor/goclaw/internal/tools/bash.go). So
   "did this turn ground itself in the CKO" is read from the bash command
   STRING a tool call ran, not from a tool name.

   Corpus-scoped turns are NOT persisted (confirmed with the operator):
   artifacts.db's chat_turns table has note_id NOT NULL, and there is no
   note for a library-wide conversation to belong to. A conversation lasts
   for the browser tab's lifetime (goclaw's own runtime session keeps
   history while connected) and resets on reload -- P6-2's own acceptance
   test only requires note-scoped turns to persist. */

import type { ChatEvent, ChatGrounding, Decision, GoclawClient } from "./goclawClient";
import { sha256Hex } from "../generation/sha256";
import { ckoDigest, ckoRetrieve, ckoRunReasoningCapability, ckoPollCapabilityRun, CkoError } from "../cko/client";
import type { CkoDigestChunk, CkoRetrieveResult } from "../cko/client";
import { getEnginePrefs } from "../prefs";
import type { AnnotatedAnswer, GeneralReference, SynthesizedAnswer } from "../types";

/** E-2 (I-CR10): a turn from the recent conversation, passed by the caller
 *  so the model retains short-term context without goclaw session replay. */
export interface RecentTurn {
  role: "user" | "assistant";
  content: string;
}

/** E-2 (I-CR10, Q-7): max number of recent turns embedded in each grounded
 *  prompt. 6 keeps follow-up continuity while staying well under --ctx-size
 *  alongside passages (~2.3k tok) and grounding instructions. */
const TURN_WINDOW = 6;

/* P11-4 (ADR-21, §0.6 ch.2): all three source_id-scoped scripts, not just
   retrieve.sh -- digest.sh/reinspect.sh are equally capable of reading
   outside a stated scope, so degrade detection (and the grounding
   instructions below) must cover all three or two of them are silent holes. */
const RETRIEVAL_SCRIPTS = ["retrieve.sh", "digest.sh", "reinspect.sh"];

function isRetrievalCommand(input: unknown): boolean {
  const command = (input as { command?: unknown } | null)?.command;
  return typeof command === "string" && RETRIEVAL_SCRIPTS.some((s) => command.includes(s));
}

/* Small models default to refusing whenever no single retrieved passage
   states the answer verbatim, even when the passages together clearly
   imply one -- the abstract "you MAY synthesize" rule alone wasn't enough
   to overcome that default in testing (gemma-4-E4B kept answering "I do
   not have any content that addresses X" after multiple retrievals that
   DID contain relevant material). A worked example of connecting two
   partial passages into an inference-marked answer is what actually
   changed the behavior -- demonstrated synthesis, not just permission to
   synthesize. */
/* Capability proposals were removed from the learner-facing grounded chat
   (note/corpus/folder-scope) 2026-09-09. The prior in-prompt "capability
   menu" (ADR-CR6, validated 2026-09-08/09) pushed the default agent to
   propose diagnose_error/coverage_report/decompose_and_answer mid-turn,
   which surfaced a confirm-then-run card in chat. That is the wrong shape
   for this surface: these are pure read-over-grounded-passages tasks with
   no side effect, so a pasted error (etc.) should just be ANSWERED
   directly, not gated behind a confirmation. Capability invocation now
   lives only where it belongs -- operator chat (the capability lifecycle)
   and the flow-6 "run" UI (a deliberate learner action) -- and the default
   agent no longer even carries propose_capability/request_capability in its
   goclaw.json5 tool allowlist, so it structurally cannot propose. claim_verify
   still chains deterministically after an answer (maybeVerifyClaims below);
   that is not a proposal and is unaffected. */

const SYNTHESIS_EXAMPLE =
  `Example: if one retrieved passage says a tool is "for local, single-node ` +
  `development" and another says a workload "requires multi-node GPU scheduling," ` +
  `and the user asks whether the tool can run that workload, the right answer is ` +
  `NOT "the sources don't address this." It is something like: "The sources don't ` +
  `state this directly, but based on X (tool is single-node/local-only) and Y ` +
  `(the workload needs multi-node GPU scheduling), it follows that the tool likely ` +
  `isn't suited for that workload." Connect what the retrieved passages DO say ` +
  `before concluding they say nothing.`;

export function sessionKeyForNote(noteId: string): string {
  return `note-${noteId}`;
}

/** @deprecated E-1 (I-CR9): callers now supply a per-conversation session
 *  key. Retained only for backward compatibility in tests that import it. */
export const CORPUS_SESSION_KEY = "corpus";

export interface CapabilityProposal {
  proposalId: string;
  name: string;
  arguments: unknown;
}

export interface CapabilityGap {
  gapId: string;
  description: string;
}

export interface NoteChatResult {
  text: string;
  /** True when retrieval was attempted at least once and EVERY attempt
   *  failed -- I-NC11/§7.4's "stated outage, never the generated summary".
   *  False (not degraded) both when retrieval succeeded and when no
   *  retrieval tool call happened at all: the client has no way to tell
   *  "the model chose not to ground this" from "this question needed no
   *  grounding" without intent resolution (P7, not built) -- see the
   *  Result note on this in NITRO-CKO-BACKLOG.md. */
  degraded: boolean;
  /** Set when this turn proposed a capability (P7-2) -- the caller must
   *  render a confirm/deny affordance and call client.chatConfirm() before
   *  anything runs. Undefined on every ordinary turn. */
  proposal?: CapabilityProposal;
  /** C-4 (I-CR4, AC-9/AC-10): claim_verify's output, chained automatically
   *  after this turn when passages were pre-fetched and the toggle is on.
   *  Undefined when the toggle is off, no passages were fetched, the turn
   *  degraded (I-NC11 stated outage -- nothing to verify), or claim_verify
   *  itself degraded/failed (the kill condition -- silent no-op, never
   *  surfaced as an error). */
  claimVerification?: AnnotatedAnswer;
  /** F-1 (CR-SPEC §11, ADR-CR8): set when the model detected a
   *  capability-shaped request with no matching capability. The caller
   *  renders a "preview — not a saved capability" marker. */
  capabilityGap?: CapabilityGap;
  /** ADR-CR9: general_reference's ungrounded fallback answer, attached ONLY
   *  when the corpus pre-fetch returned zero passages (the corpus genuinely
   *  doesn't cover the question) and the toggle is on. Undefined otherwise --
   *  including on any turn that DID retrieve passages, on a degrade (an
   *  outage must never be masked by a guess), and when general_reference
   *  itself degrades/fails (silent no-op, same posture as claimVerification).
   *  The caller MUST render it with distinct "general knowledge, not from
   *  your notes" chrome and never the grounded-answer/"Claims verified" UI. */
  generalReference?: GeneralReference;
  /** ADR-CR9: synthesize_with_knowledge's blended answer, attached on a
   *  troubleshooting/how-to turn that DID retrieve passages. Carries
   *  from_notes (grounded, cited), from_general_knowledge (fenced), and a
   *  combined recommendation. Undefined on non-troubleshooting turns, zero-
   *  passage turns (general_reference handles those), degrades, and failures. */
  synthesized?: SynthesizedAnswer;
  /** #1 capture loop: the source_id that contributed the most passages to this
   *  answer (the DOMINANT source, ties broken toward the top-ranked passage),
   *  set only by the note-less corpus/scope paths (askAboutCorpus/askAboutScope)
   *  when passages came back. A synthesized answer may span several sources; its
   *  captured cards are one topical unit filed under the note that grounded it
   *  most. The caller resolves it to a note and files the cards there. Undefined
   *  on note-scoped turns (caller already has the note), zero-passage/ungrounded
   *  turns, and degrades. */
  groundingSourceId?: string;
  /** DD-2-5: decide-stage results for this turn, when goclaw's decide stage
   *  ran (pref + agent config). Collected only; nothing reads them until
   *  DD-2-6. */
  decisions?: Decision[];
}

/** Sends one already-grounded question over a given session and resolves
 *  once the run reaches a terminal event. Shared by askAboutSource and
 *  askAboutCorpus below -- everything about degrade detection (I-NC11) is
 *  identical between the two; only the grounding text and session key
 *  differ, and those are the caller's job to supply.
 *
 *  preFetchSucceeded: true when the frontend's ckoRetrieve call returned
 *  at least one passage. A successful pre-fetch MUST mask a subsequent
 *  tool-failure degrade (R1 rule: the model already had evidence; a
 *  redundant retrieve.sh failing is not an outage). */
function formatRecentHistory(turns: RecentTurn[]): string {
  const window = turns.slice(-TURN_WINDOW);
  if (window.length === 0) return "";
  const lines = window
    .map((t) => `${t.role === "user" ? "User" : "Assistant"}: ${t.content}`)
    .join("\n\n");
  return `Recent conversation:\n\n${lines}\n\n---\n\n`;
}

/* DD-2-6: what the frontend does with decide-stage results. The question ids
   ("intent", "sufficient") are the ones the learner agent's decide config
   asks (goclaw.json5). Uncalibrated decisions may only widen today's rules
   (ADR-DD7 / I-DD3), which is why both are used purely as extra OR-triggers:
   no decision event, an abstained decision, or a missing question means
   exactly today's behaviour. */
export const SUFFICIENCY_TAU = 0.3; // I-DD3: the uncalibrated threshold

/** The decision contract with the learner agent's `decide` block in
 *  goclaw/goclaw.json5: question ids and the option keys this file acts on.
 *  goclaw treats them as opaque; noteChatContract.test.ts asserts the config
 *  still defines them, so a rename fails a test instead of silently turning
 *  DD-2-6 off. */
export const DECISION = {
  intent: "intent",
  sufficient: "sufficient",
  diagnose: "diagnose",
  other: "other",
  yes: "yes",
} as const;

function findDecision(decisions: Decision[] | undefined, id: string): Decision | undefined {
  return decisions?.find((d) => d.id === id && !d.abstained);
}

/** P(passages sufficient), from the yes/no choice form or a noul form. */
function sufficiencyYes(decisions: Decision[] | undefined): number | undefined {
  const probs = findDecision(decisions, DECISION.sufficient)?.probabilities;
  const p = probs?.[DECISION.yes] ?? probs?.["true"];
  return typeof p === "number" ? p : undefined;
}

/** DD-2-8 tweak: the intent trigger adds the blend only when the passages are
 *  not clearly sufficient (P(yes) >= 0.9 means the grounded answer already
 *  covers it -- e.g. "I deleted a pod and it came back", where the blend only
 *  repeated the answer). This narrows only the NEW trigger; the regex rule is
 *  untouched (ADR-DD7). A missing sufficiency decision keeps the trigger. */
export const SUFFICIENT_ENOUGH = 0.9;

export function decidedDiagnose(decisions: Decision[] | undefined): boolean {
  if (!getEnginePrefs().troubleshootingDecideEnabled) return false;
  if (findDecision(decisions, DECISION.intent)?.answer !== DECISION.diagnose) return false;
  const p = sufficiencyYes(decisions);
  return p === undefined || p < SUFFICIENT_ENOUGH;
}

/** DD-2-8: chit-chat / feature requests (intent = other). */
/** A fresh computed fix from the diagnosis provider: a deterministic check,
 *  not a model decision, so it may narrow what runs (ADR-DD7 limits only
 *  uncalibrated model decisions). */
export function decidedComputedFix(decisions: Decision[] | undefined): boolean {
  return findDecision(decisions, "computed_fix")?.answer === true;
}

export function decidedChitChat(decisions: Decision[] | undefined): boolean {
  if (!getEnginePrefs().chitChatSkipClaimVerifyEnabled) return false;
  return findDecision(decisions, DECISION.intent)?.answer === DECISION.other;
}

export function decidedInsufficient(decisions: Decision[] | undefined): boolean {
  if (!getEnginePrefs().sufficiencyDecideEnabled) return false;
  // Chit-chat ("hi", "thanks") and feature requests are not questions the
  // passages could answer, so low sufficiency there is meaningless -- found
  // in the DD-2-8 prep probes ("hi" P(yes)=0.13 ran general_reference).
  if (findDecision(decisions, DECISION.intent)?.answer === DECISION.other) return false;
  // The learner agent asks sufficiency as a yes/no choice (the exact form
  // DD-0 calibrated); a noul form reports "true". Either is accepted.
  const p = sufficiencyYes(decisions);
  return p !== undefined && p < SUFFICIENCY_TAU;
}

/** Q-7 = A'' (DD-SPEC; simulated 2026-10-18): the passages claim_verify
 *  checks an answer against. On a `diagnose` turn the learner's own message
 *  (their pasted file and output) is added as a labelled passage, because the
 *  correct diagnosis is mostly about what they pasted: simulated on the lab's
 *  three correct answers, unsupported claims fell 74% -> 10%, while a wrong
 *  answer stayed 5/5 unsupported. Only `diagnose` (never `check`/`concept`),
 *  so a self-check can't get its own assumption confirmed. */
export const LEARNER_MESSAGE_SOURCE = "learner-message";

/** Lines that look pasted (config `key: value` / `key=value`, a shell
 *  prompt, or column-aligned tool output), not typed prose. */
const PASTED_LINE = /^\s*(?:[-\w."'/]+\s*:\s*\S|[-\w."'/]+=\S|\$\s|\S+\s{2,}\S+)/;

/** DD-3 operator test 2026-10-19: "here are my YAML files" read as intent
 *  `check`, so the learner's message was left out and a correct answer about
 *  their files got "5 unsupported". A message carrying >= 3 pasted lines is
 *  material, not an assertion, so it counts as evidence whatever the intent.
 *  A one-line self-check ("the range is 30001-31767, right?") still never does. */
export function hasPastedMaterial(question: string): boolean {
  return question.split("\n").filter((l) => PASTED_LINE.test(l)).length >= 3;
}

export function verificationPassages(
  question: string,
  results: CkoRetrieveResult[],
  decisions: Decision[] | undefined,
): CkoRetrieveResult[] {
  if (!getEnginePrefs().verifyAgainstLearnerMessageEnabled) return results;
  const diagnose = findDecision(decisions, DECISION.intent)?.answer === DECISION.diagnose;
  if (!diagnose && !hasPastedMaterial(question)) return results;
  return [
    ...results,
    {
      source_id: LEARNER_MESSAGE_SOURCE,
      timestamp: null,
      content_type: "learner_message",
      text: question,
      frame_path: null,
      chunk_index: 0,
    },
  ];
}

/** DD-2-4: structured grounding for goclaw's decide stage, or undefined when
 *  this browser opted out (`decideStageDisabled`; then chat.send is unchanged).
 *  goclaw ignores it unless the agent's `decide.enabled` is on. */
function groundingFor(
  sessionKey: string,
  scope: ChatGrounding["scope"],
  question: string,
  results: CkoRetrieveResult[],
): ChatGrounding | undefined {
  if (getEnginePrefs().decideStageDisabled) return undefined;
  return {
    conversationKey: sessionKey,
    scope,
    question,
    passages: results.map((r) => ({ source_id: r.source_id, chunk_index: r.chunk_index, text: r.text })),
  };
}

function runGroundedChat(
  client: GoclawClient,
  sessionKey: string,
  groundedText: string,
  recentTurns: RecentTurn[] = [],
  onToken?: (delta: string) => void,
  preFetchSucceeded = false,
  grounding?: ChatGrounding,
): Promise<NoteChatResult> {
  const history = formatRecentHistory(recentTurns);
  const fullText = history + groundedText;
  const turnSessionKey = `${sessionKey}-${Date.now()}`;

  return new Promise((resolve, reject) => {
    let text = "";
    let retrievalAttempted = false;
    let retrievalSucceeded = false;
    let lastRetrievalError: string | undefined;
    let proposal: CapabilityProposal | undefined;
    let capabilityGap: CapabilityGap | undefined;
    const decisions: Decision[] = [];

    const onEvent = (ev: ChatEvent) => {
      switch (ev.type) {
        case "text_delta":
          text += ev.text;
          onToken?.(ev.text);
          break;
        case "tool_result":
          if (isRetrievalCommand(ev.input)) {
            retrievalAttempted = true;
            if (ev.error) lastRetrievalError = ev.error;
            else retrievalSucceeded = true;
          }
          break;
        case "capability_proposal":
          // Not terminal (see ChatEvent's own doc comment) -- `done`
          // follows right after, same as any other tool result.
          proposal = { proposalId: ev.proposalId, name: ev.name, arguments: ev.arguments };
          break;
        case "capability_gap":
          capabilityGap = { gapId: ev.gapId, description: ev.description };
          break;
        case "decision":
          // DD-2-5: collected only; DD-2-6 decides what they change.
          decisions.push(...ev.decisions);
          break;
        case "done": {
          /* R1 degrade rule: pre-fetch success masks any tool failure
             (model had evidence already); otherwise fall back to the
             original "every retrieval attempt failed" condition. */
          const degraded = !preFetchSucceeded && retrievalAttempted && !retrievalSucceeded;
          resolve(
            degraded
              ? {
                  text:
                    `I couldn't ground this answer in the source -- retrieval failed` +
                    (lastRetrievalError ? ` (${lastRetrievalError})` : "") +
                    `. This is a stated outage, not a guess; try again once the CKO is reachable.`,
                  degraded: true,
                }
              : {
                  text,
                  degraded: false,
                  proposal,
                  capabilityGap,
                  ...(decisions.length > 0 ? { decisions } : {}),
                },
          );
          break;
        }
        case "error":
          reject(new Error(ev.message));
          break;
        case "aborted":
          reject(new Error("Cancelled"));
          break;
      }
    };

    client.chatSend(
      grounding
        ? { text: fullText, sessionKey: turnSessionKey, grounding }
        : { text: fullText, sessionKey: turnSessionKey },
      onEvent,
    );
  });
}

/* R1 helpers ---------------------------------------------------------------- */

/* #1 capture loop: the source that contributed the MOST retrieved passages --
 *  the best single topical home for cards generated from a synthesized answer
 *  that may span several sources (a focused question is single-source; a
 *  cross-cutting one spreads across many). `results` is relevance-ordered, and
 *  the strict `>` keeps the FIRST source to reach the max, so a flat 1-1-1
 *  spread falls back to the top-ranked passage's source. Undefined when no
 *  passage carried a source_id. */
export function dominantSourceId(results: CkoRetrieveResult[]): string | undefined {
  const counts = new Map<string, number>();
  for (const r of results) {
    if (r.source_id) counts.set(r.source_id, (counts.get(r.source_id) ?? 0) + 1);
  }
  let best: string | undefined;
  let bestN = 0;
  for (const r of results) {
    if (!r.source_id) continue;
    const n = counts.get(r.source_id)!;
    if (n > bestN) {
      bestN = n;
      best = r.source_id;
    }
  }
  return best;
}

function formatPassages(results: CkoRetrieveResult[]): string {
  return results
    .map((r) => `[source_id: ${r.source_id} | chunk: ${r.chunk_index}]\n${r.text}`)
    .join("\n\n");
}

/* ADR-RS2: a source that fits the budget is sent whole, so nothing depends on
   ranking picking the right 8 chunks; a larger one falls back to the top-8.
   Headroom: 32k pool - system prompt - one tool result - answer. */
const WHOLE_SOURCE_BUDGET_TOKENS = 16_000;
/* Budget for recent history on a whole-source turn: it is the elastic slot. */
const WHOLE_SOURCE_HISTORY_TOKENS = 1_500;
/* The browser has no tokenizer. Measured over the corpus, compacted sources run
   3.3-5.4 chars per token (median 4.1), so this errs towards the top-8. */
const CHARS_PER_TOKEN = 3.3;
const STAMP_RE = /\[\d{1,2}:\d{2}(?::\d{2})?\]/;
const WHOLE_SOURCE_TTL_MS = 5 * 60_000;

/** One [mm:ss] per chunk: per-line stamps cost ~40% of a source's tokens (RS-8). */
export function compactChunk(text: string): string {
  const split = text.indexOf("\n\n");
  const body = split >= 0 ? text.slice(split + 2) : text;
  const first = body.match(STAMP_RE)?.[0];
  const plain = body
    .replace(new RegExp(`\\s*${STAMP_RE.source}\\s*`, "g"), " ")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ");
  return first ? `${first} ${plain}` : plain;
}

interface WholeSource {
  body: string;
  chunks: CkoDigestChunk[];
  at: number;
}
const wholeSources = new Map<string, WholeSource>();

export function clearWholeSourceCache(): void {
  wholeSources.clear();
}

/** The source's compacted text when it fits the budget, else null. Any failure
 *  is null too: the top-8 path is always there. Cached so a follow-up sends a
 *  byte-identical prefix, briefly so a new correction shows up. */
async function wholeSourceFor(sourceId: string): Promise<WholeSource | null> {
  if (!getEnginePrefs().wholeSourceContextEnabled) return null;
  const cached = wholeSources.get(sourceId);
  if (cached && Date.now() - cached.at < WHOLE_SOURCE_TTL_MS) return cached;
  try {
    const { chunks } = await ckoDigest(sourceId);
    const body = chunks.map((c) => compactChunk(c.text)).join("\n\n");
    if (!body || body.length / CHARS_PER_TOKEN > WHOLE_SOURCE_BUDGET_TOKENS) return null;
    const whole = { body, chunks, at: Date.now() };
    wholeSources.set(sourceId, whole);
    return whole;
  } catch {
    return null;
  }
}

/** ADR-RS9 order: source -> history -> question, so the source stays a stable
 *  prefix llama-server can reuse. eval/diagnosis/r1.py mirrors this. */
export function r1WholeSourceQuestion(sourceId: string, body: string, history: string, question: string): string {
  return (
    `This conversation is about a specific ingested source (source_id: "${sourceId}"). ` +
    `The COMPLETE source follows, in timeline order, including on-screen text. There is nothing ` +
    `further to retrieve; do not call any tool.\n\n<source>\n${body}\n</source>\n\n` +
    `Ground every factual claim in this source. You MAY synthesize across parts of it, draw ` +
    `reasonable inferences it supports (mark them as inference, e.g. "the source suggests" / ` +
    `"based on X, it follows that"), and describe what it DOES cover when it only partially ` +
    `answers the question. You MUST NOT introduce facts, names, numbers, or recommendations ` +
    `that are not in the source, and MUST NOT fall back on general world knowledge to fill gaps.\n\n` +
    `${history}Question: ${question}`
  );
}

/** Newest turns that fit the history budget. */
export function cappedHistory(turns: RecentTurn[]): RecentTurn[] {
  const kept: RecentTurn[] = [];
  let chars = 0;
  for (const t of turns.slice(-TURN_WINDOW).reverse()) {
    chars += t.content.length;
    if (chars / CHARS_PER_TOKEN > WHOLE_SOURCE_HISTORY_TOKENS) break;
    kept.unshift(t);
  }
  return kept;
}

/** ADR-RS6: the chunks an answer cites by [mm:ss], so claim_verify can see what
 *  a whole-source answer drew on without checking against the whole source. */
export function citedChunks(answer: string, sourceId: string, chunks: CkoDigestChunk[]): CkoRetrieveResult[] {
  const seconds = (stamp: string) => stamp.replace(/[[\]]/g, "").split(":").reduce((n, p) => n * 60 + Number(p), 0);
  // A stamp can point at narration or at what was on screen, so take the
  // chunk of each kind that covers it.
  const byType = new Map<string, { chunk: CkoDigestChunk; start: number }[]>();
  for (const c of chunks) {
    if (!c.timestamp) continue;
    const list = byType.get(c.content_type) ?? [];
    list.push({ chunk: c, start: seconds(c.timestamp) });
    byType.set(c.content_type, list);
  }
  const cited = new Set<CkoDigestChunk>();
  for (const m of answer.matchAll(new RegExp(STAMP_RE.source, "g"))) {
    const at = seconds(m[0]);
    for (const list of byType.values()) {
      const hit = list.filter((t) => t.start <= at).pop();
      if (hit) cited.add(hit.chunk);
    }
  }
  return [...cited].slice(0, MAX_CITED_CHUNKS).map((c) => ({
    source_id: sourceId,
    timestamp: c.timestamp,
    content_type: c.content_type,
    text: c.text,
    frame_path: c.frame_path,
    chunk_index: c.chunk_index,
  }));
}
const MAX_CITED_CHUNKS = 12;

function r1GroundedQuestion(sourceId: string, question: string, passages: CkoRetrieveResult[]): string {
  const hasPassages = passages.length > 0;
  const passageBlock = hasPassages
    ? `The following passages have been pre-fetched to ground your answer:\n\n${formatPassages(passages)}`
    : `The retrieval pre-fetch returned no results for this question. ` +
      `Call retrieve.sh scoped to source_id "${sourceId}" to retrieve relevant passages before answering.`;

  const escalation = hasPassages
    ? `If these passages are insufficient or do not address the question, you MAY call ` +
      `retrieve.sh or digest.sh, scoped to source_id "${sourceId}", for additional evidence. ` +
      `Try to answer from the passages above before falling back.`
    : `If retrieval fails, or the returned passages contain nothing relevant even after a ` +
      `reformulated query, say so explicitly rather than guessing. Before concluding "no ` +
      `information," try at least one alternate phrasing of the retrieval query (broader ` +
      `terms, related concepts) so vocabulary mismatch doesn't read as absence.`;

  return (
    `This conversation is about a specific ingested source (source_id: "${sourceId}"). ` +
    `${passageBlock}\n\n` +
    `Ground every factual claim in the retrieved passages. You MAY synthesize across ` +
    `multiple retrieved passages, draw reasonable inferences the passages support ` +
    `(mark them as inference, e.g. "the source suggests" / "based on X, it follows that"), ` +
    `and describe what the source DOES cover when it only partially answers the question. ` +
    `You MUST NOT introduce facts, names, numbers, or recommendations that are not in the ` +
    `retrieved passages, and MUST NOT fall back on general world knowledge to fill gaps.\n\n` +
    `${SYNTHESIS_EXAMPLE}\n\n` +
    `${escalation}\n\n` +
    `Question: ${question}`
  );
}

function r1GroundedCorpusQuestion(question: string, passages: CkoRetrieveResult[]): string {
  const hasPassages = passages.length > 0;
  const passageBlock = hasPassages
    ? `The following passages have been pre-fetched across your knowledge base to ground your answer:\n\n${formatPassages(passages)}`
    : `The retrieval pre-fetch returned no results for this question. ` +
      `Call retrieve.sh with NO source_id argument to search across every ingested source.`;

  const escalation = hasPassages
    ? `If these passages are insufficient, you MAY call retrieve.sh with NO source_id argument ` +
      `for additional evidence. If results make one source_id clearly relevant, you may narrow ` +
      `follow-up retrieval to it. Try to answer from the passages above before falling back.`
    : `If retrieval fails, or the returned passages contain nothing relevant even after a ` +
      `reformulated query, say so explicitly rather than guessing. Before concluding "no ` +
      `information," try at least one alternate phrasing of the retrieval query (broader ` +
      `terms, related concepts) so vocabulary mismatch doesn't read as absence.`;

  return (
    `This conversation is about the user's whole knowledge base, not one specific source. ` +
    `${passageBlock}\n\n` +
    `Ground every factual claim in the retrieved passages. You MAY synthesize across ` +
    `multiple retrieved passages, draw reasonable inferences the passages support ` +
    `(mark them as inference, e.g. "the sources suggest" / "based on X, it follows that"), ` +
    `and describe what the sources DO cover when they only partially answer the question. ` +
    `You MUST NOT introduce facts, names, numbers, or recommendations that are not in the ` +
    `retrieved passages, and MUST NOT fall back on general world knowledge to fill gaps.\n\n` +
    `${SYNTHESIS_EXAMPLE}\n\n` +
    `${escalation}\n\n` +
    `Question: ${question}`
  );
}

function r1GroundedScopeQuestion(sourceIds: string[], question: string, passages: CkoRetrieveResult[]): string {
  const idList = sourceIds.join(", ");
  const hasPassages = passages.length > 0;
  const passageBlock = hasPassages
    ? `The following passages have been pre-fetched from the scoped sources to ground your answer:\n\n${formatPassages(passages)}`
    : `The retrieval pre-fetch returned no results for this question. ` +
      `Call retrieve.sh with source_ids "${idList}" to retrieve relevant passages before answering.`;

  const escalation = hasPassages
    ? `If these passages are insufficient, you MAY call retrieve.sh, digest.sh, or reinspect.sh ` +
      `scoped to this set of source_ids (${idList}) for additional evidence. ` +
      `retrieve.sh takes the set as a comma-separated second argument (e.g. "id1,id2,id3"); ` +
      `digest.sh and reinspect.sh take one id at a time, so scope any call to one of them to ` +
      `an id from this set only. Never retrieve or ground on a source outside this set. ` +
      `Try to answer from the passages above before falling back.`
    : `If retrieval fails, or the returned passages contain nothing relevant even after a ` +
      `reformulated query, say so explicitly rather than guessing. Before concluding "no ` +
      `information," try at least one alternate phrasing of the retrieval query (broader ` +
      `terms, related concepts) so vocabulary mismatch doesn't read as absence.`;

  return (
    `This conversation is scoped to a specific set of ingested sources ` +
    `(source_ids: ${idList}). ${passageBlock}\n\n` +
    `Ground every factual claim in the retrieved passages. You MAY synthesize across ` +
    `multiple retrieved passages, draw reasonable inferences the passages support ` +
    `(mark them as inference, e.g. "the sources suggest" / "based on X, it follows that"), ` +
    `and describe what the sources DO cover when they only partially answer the question. ` +
    `You MUST NOT introduce facts, names, numbers, or recommendations that are not in the ` +
    `retrieved passages, and MUST NOT fall back on general world knowledge to fill gaps.\n\n` +
    `${SYNTHESIS_EXAMPLE}\n\n` +
    `${escalation}\n\n` +
    `Question: ${question}`
  );
}

/* C-4 (Q-3: on-by-default + toggle). Chains claim_verify after an
 *  R1-grounded answer -- deterministically (I-CR4: the model never decides
 *  whether this runs), via a direct HTTP call, never a second model turn.
 *  Never throws and never blocks the visible answer: any failure (network,
 *  timeout, claim_verify's own kill-condition degrade) resolves to
 *  undefined, same posture as a capability the caller silently didn't run.
 */
async function maybeVerifyClaims(
  answerText: string,
  passages: CkoRetrieveResult[],
): Promise<AnnotatedAnswer | undefined> {
  if (!getEnginePrefs().claimVerifyEnabled || passages.length === 0) return undefined;
  try {
    const { run_id } = await ckoRunReasoningCapability("claim_verify", {
      scope: "answer",
      passages,
      answerText,
    });
    const run = await ckoPollCapabilityRun(run_id);
    if (run.state !== "succeeded" && run.state !== "degraded") return undefined;
    const output = run.output as AnnotatedAnswer | null;
    if (!output) return undefined;
    // Kill-condition carry-through (C-3/C-4 §9): a degraded run may still
    // carry a "claim_verify_degraded" warning rather than a null output --
    // treated identically as a silent no-op either way.
    if (output.warnings?.some((w) => w.startsWith("claim_verify_degraded"))) return undefined;
    return output;
  } catch {
    return undefined;
  }
}

/* ADR-CR9: does the user's QUESTION ask for troubleshooting / how-to help
 *  (vs. a plain factual lookup)? This is what decides whether a turn that DID
 *  retrieve passages also runs synthesize_with_knowledge (corpus + gemma).
 *
 *  This is a keyword match, but note the deliberate shift from the earlier
 *  (removed) refusal detector: this reads the USER'S INPUT, not the model's
 *  OUTPUT. Input phrasing for "help me fix/do X" is a small, bounded, stable
 *  set a user picks from; model refusal phrasing was unbounded (the model can
 *  invent new ways to say "no"), which is why matching it was a treadmill.
 *  Matching intent on input is robust in a way matching refusal on output was
 *  not. A miss just falls back to today's plain grounded answer -- no harm. */
const TROUBLESHOOTING_PATTERNS: RegExp[] = [
  // error / failure register (mostly syntactic, very stable)
  /\b(error|exception|traceback|stack ?trace|validationerror|failed|failing|crash(?:loop)?|backoff|oomkilled|refused|forbidden|denied|timed? ?out|not ?found|no endpoints|notready|pending)\b/i,
  // help / how-to register
  /\b(how (?:do|can|to|would)|why (?:is|are|does|won'?t|can'?t)|what'?s wrong|troubleshoot|debug|diagnose|resolve|fix|stuck|not working|doesn'?t work|won'?t|can'?t|unable to|help me)\b/i,
];

export function wantsTroubleshooting(question: string): boolean {
  return TROUBLESHOOTING_PATTERNS.some((re) => re.test(question));
}

/* ADR-CR9: the general_reference fallback. Fired when a turn's corpus
 *  pre-fetch returned zero passages -- the deterministic "the corpus doesn't
 *  cover this at all" signal (the client decides, never the model, same
 *  posture as maybeVerifyClaims). When passages DID come back, the richer
 *  synthesize_with_knowledge path handles blending instead (see below). Never
 *  throws and never blocks the visible grounded turn: any failure (toggle off,
 *  network, timeout, its own degrade) resolves to undefined, a silent no-op. */
async function maybeGeneralReference(question: string): Promise<GeneralReference | undefined> {
  if (!getEnginePrefs().generalReferenceFallbackEnabled) return undefined;
  try {
    const { run_id } = await ckoRunReasoningCapability("general_reference", {
      scope: "knowledge",
      question,
    });
    const run = await ckoPollCapabilityRun(run_id);
    if (run.state !== "succeeded" && run.state !== "degraded") return undefined;
    const output = run.output as GeneralReference | null;
    if (!output || !output.answer) return undefined;
    return output;
  } catch {
    return undefined;
  }
}

/* ADR-CR9: the intelligent-librarian synthesis. Fired on a turn that DID
 *  retrieve passages AND whose question asks for troubleshooting/how-to help
 *  (wantsTroubleshooting) -- blends what the notes support (from_notes, each
 *  cited) with gemma's own knowledge (from_general_knowledge, fenced) into one
 *  actionable recommendation. Same no-op-on-any-failure posture as
 *  maybeGeneralReference; gated by the same toggle so one flip disables the
 *  whole beyond-retrieval layer. */
async function maybeSynthesize(
  question: string,
  passages: CkoRetrieveResult[],
): Promise<SynthesizedAnswer | undefined> {
  if (!getEnginePrefs().generalReferenceFallbackEnabled || passages.length === 0) return undefined;
  try {
    const { run_id } = await ckoRunReasoningCapability("synthesize_with_knowledge", {
      scope: "passage_set",
      passages,
      question,
    });
    const run = await ckoPollCapabilityRun(run_id);
    if (run.state !== "succeeded" && run.state !== "degraded") return undefined;
    const output = run.output as SynthesizedAnswer | null;
    if (!output || !output.recommendation) return undefined;
    return output;
  } catch {
    return undefined;
  }
}

function preFetchDegradeResult(e: unknown): NoteChatResult {
  const detail = e instanceof CkoError ? ` (${e.message})` : "";
  return {
    degraded: true,
    text:
      `I couldn't ground this answer — the knowledge source pre-fetch failed${detail}. ` +
      `This is a stated outage, not a guess; try again once the CKO is reachable.`,
  };
}

/* -------------------------------------------------------------------------- */

/** Sends one note-scoped question. `onToken` streams text as it arrives,
 *  same shape as generation/chatAnswer's TokenHandler so Assistant.tsx
 *  needs no new streaming plumbing to switch between the two. */
export async function askAboutSource(
  client: GoclawClient,
  sourceId: string,
  noteId: string,
  question: string,
  recentTurns: RecentTurn[] = [],
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  let results: CkoRetrieveResult[];
  try {
    results = await ckoRetrieve(question, { sourceId, n: 8, frames: false });
  } catch (e) {
    return preFetchDegradeResult(e);
  }

  const whole = await wholeSourceFor(sourceId);
  const grounding = groundingFor(sessionKeyForNote(noteId), "note", question, results);
  const wholeHistory = whole ? cappedHistory(recentTurns) : [];
  if (whole && grounding && wholeHistory.length > 0)
    grounding.history = wholeHistory.map((t) => ({ role: t.role, text: t.content }));
  const result = await runGroundedChat(
    client,
    sessionKeyForNote(noteId),
    whole
      ? r1WholeSourceQuestion(sourceId, whole.body, formatRecentHistory(wholeHistory), question)
      : r1GroundedQuestion(sourceId, question, results),
    whole ? [] : recentTurns,
    onToken,
    whole !== null || results.length > 0,
    grounding,
  );
  // F-1: a capability-request turn is a meta-response, not a grounded answer
  // -- there is nothing to verify, and claim_verify would flag the honest
  // "not available yet" message as unsupported (misleading noise).
  if (!result.degraded && !result.capabilityGap) {
    if (results.length === 0) {
      // No corpus coverage at all -> pure general_reference (ADR-CR9).
      result.generalReference = await maybeGeneralReference(question);
    } else {
      // Passages came back: verify the grounded answer, and for a
      // troubleshooting/how-to question also blend in gemma's knowledge
      // (synthesize_with_knowledge). A plain factual lookup gets neither
      // extra -- just the grounded answer + claim_verify, as before.
      if (!decidedChitChat(result.decisions))
        result.claimVerification = await maybeVerifyClaims(
          result.text,
          verificationPassages(
            question,
            whole ? [...results, ...citedChunks(result.text, sourceId, whole.chunks)] : results,
            result.decisions,
          ),
        );
      // No parametric box when it could only contradict the answer: a verified
      // computed fix already answers the turn, and a whole-source answer saw
      // more than the top-8 the box would be judged from (Q-RS2).
      if (decidedComputedFix(result.decisions) || whole) result.synthesized = undefined;
      else if (wantsTroubleshooting(question) || decidedDiagnose(result.decisions))
        result.synthesized = await maybeSynthesize(question, results);
      else if (decidedInsufficient(result.decisions))
        // DD-2-6: passages came back but the decide stage judged them
        // insufficient -> also attach the fenced general_reference answer.
        result.generalReference = await maybeGeneralReference(question);
    }
  }
  return result;
}

/** Sends one corpus-scoped question -- not tied to any note, grounded
 *  across the whole library via retrieve.sh with no source_id. */
export async function askAboutCorpus(
  client: GoclawClient,
  question: string,
  sessionKey: string,
  recentTurns: RecentTurn[] = [],
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  let results: CkoRetrieveResult[];
  try {
    results = await ckoRetrieve(question, { n: 8, frames: false });
  } catch (e) {
    return preFetchDegradeResult(e);
  }

  const result = await runGroundedChat(
    client,
    sessionKey,
    r1GroundedCorpusQuestion(question, results),
    recentTurns,
    onToken,
    results.length > 0,
    groundingFor(sessionKey, "corpus", question, results),
  );
  if (!result.degraded && !result.capabilityGap) {
    if (results.length === 0) {
      // No corpus coverage at all -> pure general_reference (ADR-CR9).
      result.generalReference = await maybeGeneralReference(question);
    } else {
      // Passages came back: verify the grounded answer, and for a
      // troubleshooting/how-to question also blend in gemma's knowledge
      // (synthesize_with_knowledge). A plain factual lookup gets neither
      // extra -- just the grounded answer + claim_verify, as before.
      if (!decidedChitChat(result.decisions))
        result.claimVerification = await maybeVerifyClaims(
          result.text,
          verificationPassages(question, results, result.decisions),
        );
      // A verified computed fix already answers this turn; a parametric box
      // could only contradict it.
      if (decidedComputedFix(result.decisions)) result.synthesized = undefined;
      else if (wantsTroubleshooting(question) || decidedDiagnose(result.decisions))
        result.synthesized = await maybeSynthesize(question, results);
      else if (decidedInsufficient(result.decisions))
        // DD-2-6: passages came back but the decide stage judged them
        // insufficient -> also attach the fenced general_reference answer.
        result.generalReference = await maybeGeneralReference(question);
      // #1 capture loop: the dominant (most-cited) source is this answer's
      // topical home for captured cards (the caller resolves it to a note).
      result.groundingSourceId = dominantSourceId(results);
    }
  }
  return result;
}

/** P11-4: a stable session key for an arbitrary source_id set (a folder's
 *  resolved subtree, or a future multi-select). Sorted so the same set in
 *  any order reuses the same session. Like corpus chat, scope chat is
 *  ephemeral -- chat_turns.note_id is NOT NULL and no note owns a scope.
 *
 *  Hashed, not the raw joined ids: goclaw's session store uses this key
 *  verbatim as a filename (`sessionPath`, goclaw's session/store.go), and a
 *  folder with enough sources produces a joined string past Linux's 255-byte
 *  filename limit -- observed live as "open session file: ... file name too
 *  long" on a real admin-vids folder. sha256Hex is already used elsewhere in
 *  this codebase for stable, non-cryptographic keys (see its own doc
 *  comment); truncated to 32 hex chars, which is both far below any
 *  filename limit and collision-resistant enough for this purpose. */
export function sessionKeyForScope(sourceIds: string[]): string {
  return `scope-${sha256Hex([...sourceIds].sort().join(",")).slice(0, 32)}`;
}

/** Sends one scope-limited question (a folder or an arbitrary set of
 *  sources) via advisory scope (ADR-21, Option A -- not an enforced
 *  boundary, P11-7 is). `sourceIds` must already be resolved (e.g. by
 *  `resolveFolderScope` in `lib/chat/scope.ts`) to the CKO-backed sources in
 *  scope. An empty set short-circuits BEFORE any model call -- an
 *  all-plain/empty folder must read as "nothing to search", never silently
 *  fall through to an unscoped corpus-wide answer (ADR-21's F1-corollary
 *  guard, client-side half; media-worker/server.py's /retrieve carries the
 *  same guard server-side for any other caller). */
export async function askAboutScope(
  client: GoclawClient,
  sourceIds: string[],
  question: string,
  sessionKey: string,
  recentTurns: RecentTurn[] = [],
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  if (sourceIds.length === 0) {
    return {
      text: "Nothing searchable here — none of the notes in this scope have been made searchable yet.",
      degraded: false,
    };
  }

  let results: CkoRetrieveResult[];
  try {
    results = await ckoRetrieve(question, { sourceIds, n: 8, frames: false });
  } catch (e) {
    return preFetchDegradeResult(e);
  }

  const result = await runGroundedChat(
    client,
    sessionKey,
    r1GroundedScopeQuestion(sourceIds, question, results),
    recentTurns,
    onToken,
    results.length > 0,
    groundingFor(sessionKey, "scope", question, results),
  );
  if (!result.degraded && !result.capabilityGap) {
    if (results.length === 0) {
      // No corpus coverage at all -> pure general_reference (ADR-CR9).
      result.generalReference = await maybeGeneralReference(question);
    } else {
      // Passages came back: verify the grounded answer, and for a
      // troubleshooting/how-to question also blend in gemma's knowledge
      // (synthesize_with_knowledge). A plain factual lookup gets neither
      // extra -- just the grounded answer + claim_verify, as before.
      if (!decidedChitChat(result.decisions))
        result.claimVerification = await maybeVerifyClaims(
          result.text,
          verificationPassages(question, results, result.decisions),
        );
      // A verified computed fix already answers this turn; a parametric box
      // could only contradict it.
      if (decidedComputedFix(result.decisions)) result.synthesized = undefined;
      else if (wantsTroubleshooting(question) || decidedDiagnose(result.decisions))
        result.synthesized = await maybeSynthesize(question, results);
      else if (decidedInsufficient(result.decisions))
        // DD-2-6: passages came back but the decide stage judged them
        // insufficient -> also attach the fenced general_reference answer.
        result.generalReference = await maybeGeneralReference(question);
      // #1 capture loop: same dominant-source topical home as the corpus path.
      result.groundingSourceId = dominantSourceId(results);
    }
  }
  return result;
}
