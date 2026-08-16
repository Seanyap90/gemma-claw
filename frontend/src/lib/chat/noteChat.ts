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

import type { ChatEvent, GoclawClient } from "./goclawClient";
import { sha256Hex } from "../generation/sha256";

/* P11-4 (ADR-21, §0.6 ch.2): all three source_id-scoped scripts, not just
   retrieve.sh -- digest.sh/reinspect.sh are equally capable of reading
   outside a stated scope, so degrade detection (and the grounding
   instructions below) must cover all three or two of them are silent holes. */
const RETRIEVAL_SCRIPTS = ["retrieve.sh", "digest.sh", "reinspect.sh"];

function isRetrievalCommand(input: unknown): boolean {
  const command = (input as { command?: unknown } | null)?.command;
  return typeof command === "string" && RETRIEVAL_SCRIPTS.some((s) => command.includes(s));
}

export function sessionKeyForNote(noteId: string): string {
  return `note-${noteId}`;
}

/** Single shared session for library-wide chat -- there is no per-note
 *  identity to key it by. */
export const CORPUS_SESSION_KEY = "corpus";

function groundedQuestion(sourceId: string, question: string): string {
  return (
    `This conversation is about a specific ingested source (source_id: "${sourceId}"). ` +
    `Use retrieve.sh or digest.sh, scoped to that source_id, to ground your answer in the ` +
    `actual transcript/visual content -- never answer from assumption or general knowledge. ` +
    `If retrieval fails or returns nothing usable, say so explicitly rather than guessing.\n\n` +
    `Question: ${question}`
  );
}

function groundedCorpusQuestion(question: string): string {
  return (
    `This conversation is about the user's whole knowledge base, not one specific source. ` +
    `Use retrieve.sh with NO source_id argument to search across every ingested source, and ` +
    `ground your answer in the actual retrieved content -- never answer from assumption or ` +
    `general knowledge. If the question is clearly about one particular source, retrieve.sh's ` +
    `results will make that source_id apparent and you may narrow follow-up retrieval to it. ` +
    `If retrieval fails or returns nothing usable, say so explicitly rather than guessing.\n\n` +
    `Question: ${question}`
  );
}

/* P11-4 (ADR-21): advisory scope (Option A) -- the set is embedded in the
   grounding instruction, same mechanism groundedQuestion already uses for a
   single source_id. This is NOT an enforced boundary (P11-7 is); the model
   can still retrieve outside the set if it chooses to, same trust model
   note chat already has. */
function groundedScopeQuestion(sourceIds: string[], question: string): string {
  const idList = sourceIds.join(", ");
  return (
    `This conversation is scoped to a specific set of ingested sources ` +
    `(source_ids: ${idList}). Use retrieve.sh, digest.sh and reinspect.sh, ALL scoped to ` +
    `exactly this set of source_ids, to ground your answer in the actual transcript/visual ` +
    `content -- never answer from assumption or general knowledge, and never retrieve or ` +
    `ground on a source outside this set. retrieve.sh takes the set as a comma-separated ` +
    `second argument (e.g. "id1,id2,id3"); digest.sh and reinspect.sh take one id at a time, ` +
    `so scope any call to one of them to an id from this set only. ` +
    `If retrieval fails or returns nothing usable, say so explicitly rather than guessing.\n\n` +
    `Question: ${question}`
  );
}

export interface CapabilityProposal {
  proposalId: string;
  name: string;
  arguments: unknown;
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
}

/** Sends one already-grounded question over a given session and resolves
 *  once the run reaches a terminal event. Shared by askAboutSource and
 *  askAboutCorpus below -- everything about degrade detection (I-NC11) is
 *  identical between the two; only the grounding text and session key
 *  differ, and those are the caller's job to supply. */
function runGroundedChat(
  client: GoclawClient,
  sessionKey: string,
  groundedText: string,
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  return new Promise((resolve, reject) => {
    let text = "";
    let retrievalAttempted = false;
    let retrievalSucceeded = false;
    let lastRetrievalError: string | undefined;
    let proposal: CapabilityProposal | undefined;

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
        case "done": {
          const degraded = retrievalAttempted && !retrievalSucceeded;
          resolve(
            degraded
              ? {
                  text:
                    `I couldn't ground this answer in the source -- retrieval failed` +
                    (lastRetrievalError ? ` (${lastRetrievalError})` : "") +
                    `. This is a stated outage, not a guess; try again once the CKO is reachable.`,
                  degraded: true,
                }
              : { text, degraded: false, proposal },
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

    client.chatSend({ text: groundedText, sessionKey }, onEvent);
  });
}

/** Sends one note-scoped question. `onToken` streams text as it arrives,
 *  same shape as generation/chatAnswer's TokenHandler so Assistant.tsx
 *  needs no new streaming plumbing to switch between the two. */
export function askAboutSource(
  client: GoclawClient,
  sourceId: string,
  noteId: string,
  question: string,
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  return runGroundedChat(client, sessionKeyForNote(noteId), groundedQuestion(sourceId, question), onToken);
}

/** Sends one corpus-scoped question -- not tied to any note, grounded
 *  across the whole library via retrieve.sh with no source_id. */
export function askAboutCorpus(
  client: GoclawClient,
  question: string,
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  return runGroundedChat(client, CORPUS_SESSION_KEY, groundedCorpusQuestion(question), onToken);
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
export function askAboutScope(
  client: GoclawClient,
  sourceIds: string[],
  question: string,
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  if (sourceIds.length === 0) {
    return Promise.resolve({
      text: "Nothing searchable here — none of the notes in this scope have been made searchable yet.",
      degraded: false,
    });
  }
  return runGroundedChat(
    client,
    sessionKeyForScope(sourceIds),
    groundedScopeQuestion(sourceIds, question),
    onToken,
  );
}
