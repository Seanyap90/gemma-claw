/* Note-scoped chat over goclaw's runtime (P6-2, NITRO-CKO-BACKLOG.md;
   I-NC11, §7.4). Ties GoclawClient's raw JSON-RPC stream to a specific
   CKO-backed note: a stable per-note session (so history round-trips across
   turns) and a grounding instruction naming the note's source_id.

   The agent has exactly one tool, "bash" (goclaw.json5's allowlist gates it
   to retrieve.sh/digest.sh/etc by SCRIPT name, not by exposing them as
   separate tools -- see goclaw/vendor/goclaw/internal/tools/bash.go). So
   "did this turn ground itself in the CKO" is read from the bash command
   STRING a tool call ran, not from a tool name. */

import type { ChatEvent, GoclawClient } from "./goclawClient";

const RETRIEVAL_SCRIPTS = ["retrieve.sh", "digest.sh"];

function isRetrievalCommand(input: unknown): boolean {
  const command = (input as { command?: unknown } | null)?.command;
  return typeof command === "string" && RETRIEVAL_SCRIPTS.some((s) => command.includes(s));
}

export function sessionKeyForNote(noteId: string): string {
  return `note-${noteId}`;
}

function groundedQuestion(sourceId: string, question: string): string {
  return (
    `This conversation is about a specific ingested source (source_id: "${sourceId}"). ` +
    `Use retrieve.sh or digest.sh, scoped to that source_id, to ground your answer in the ` +
    `actual transcript/visual content -- never answer from assumption or general knowledge. ` +
    `If retrieval fails or returns nothing usable, say so explicitly rather than guessing.\n\n` +
    `Question: ${question}`
  );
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
}

/** Sends one note-scoped question and resolves once the run reaches a
 *  terminal event. `onToken` streams text as it arrives, same shape as
 *  generation/chatAnswer's TokenHandler so Assistant.tsx needs no new
 *  streaming plumbing to switch between the two. */
export function askAboutSource(
  client: GoclawClient,
  sourceId: string,
  noteId: string,
  question: string,
  onToken?: (delta: string) => void,
): Promise<NoteChatResult> {
  return new Promise((resolve, reject) => {
    let text = "";
    let retrievalAttempted = false;
    let retrievalSucceeded = false;
    let lastRetrievalError: string | undefined;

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
              : { text, degraded: false },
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

    client.chatSend({ text: groundedQuestion(sourceId, question), sessionKey: sessionKeyForNote(noteId) }, onEvent);
  });
}
