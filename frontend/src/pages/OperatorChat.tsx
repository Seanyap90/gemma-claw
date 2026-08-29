/* Operator Chat (ADR-29, ADR-30, OPERATOR-CHAT-SPEC.md Phase 2).
   Talks to the goclaw `operator` agent — the capability lifecycle profile,
   not the library retriever. Reuses ChatWidgets (Bubble, ChatInput,
   CapabilityProposalCard) verbatim; the streaming/tool/confirm plumbing is
   the same JSON-RPC contract the library chat already uses, only with
   `agentId: "operator"` on every session and every chat.send.

   Deliberately narrow scope: no folder picker (retrieval is not this
   agent's tool surface), no persisted turns (operator chat is
   installation-management, not corpus knowledge; ephemeral matches the
   library-chat posture and needs no artifacts.db shape for it). */

import { useEffect, useRef, useState } from "react";
import { Loader2, Wrench } from "lucide-react";
import { GoclawClient } from "../lib/chat/goclawClient";
import type { ChatEvent } from "../lib/chat/goclawClient";
import { uuid, now } from "../lib/ids";
import { Bubble, CapabilityProposalCard, ChatInput } from "../components/chat/ChatWidgets";

const OPERATOR_AGENT_ID = "operator";

interface OperatorToolCall {
  id: string;
  tool: string;
  input: unknown;
  output?: unknown;
  error?: string;
}

interface OperatorTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  at: number;
  toolCalls?: OperatorToolCall[];
  proposal?: { proposalId: string; name: string; arguments: unknown };
  proposalResolution?: "confirmed" | "denied" | "failed";
}

export default function OperatorChat() {
  const [turns, setTurns] = useState<OperatorTurn[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [streamingTools, setStreamingTools] = useState<OperatorToolCall[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [sessionKey] = useState(() => `operator-${uuid()}`);
  const scrollRef = useRef<HTMLDivElement>(null);
  const clientRef = useRef<GoclawClient | null>(null);

  useEffect(() => () => clientRef.current?.close(), []);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [turns, streaming, streamingTools]);

  async function getClient(): Promise<GoclawClient> {
    if (!clientRef.current) {
      const c = new GoclawClient();
      await c.connect();
      clientRef.current = c;
    }
    return clientRef.current;
  }

  function send(question: string) {
    if (!question.trim() || busy) return;
    setErr(null);
    const q = question.trim();
    setTurns((t) => [...t, { id: uuid(), role: "user", content: q, at: now() }]);
    setBusy(true);
    setStreaming("");
    setStreamingTools([]);

    void (async () => {
      let text = "";
      const tools: OperatorToolCall[] = [];
      let proposal: OperatorTurn["proposal"];

      const onEvent = (ev: ChatEvent) => {
        switch (ev.type) {
          case "text_delta":
            text += ev.text;
            setStreaming(text);
            break;
          case "tool_call_start":
            tools.push({ id: ev.id, tool: ev.tool, input: ev.input });
            setStreamingTools([...tools]);
            break;
          case "tool_result": {
            const idx = tools.findIndex((t) => t.id === ev.id);
            if (idx >= 0) {
              tools[idx] = { ...tools[idx], output: ev.output, error: ev.error };
              setStreamingTools([...tools]);
            }
            break;
          }
          case "capability_proposal":
            proposal = { proposalId: ev.proposalId, name: ev.name, arguments: ev.arguments };
            break;
          case "done": {
            const asstId = uuid();
            setTurns((t) => [
              ...t,
              {
                id: asstId,
                role: "assistant",
                content: text,
                at: now(),
                toolCalls: tools.length ? tools : undefined,
                proposal,
              },
            ]);
            setStreaming(null);
            setStreamingTools([]);
            setBusy(false);
            break;
          }
          case "error":
            setErr(ev.message || "Something went wrong.");
            setStreaming(null);
            setStreamingTools([]);
            setBusy(false);
            break;
          case "aborted":
            setErr("Cancelled.");
            setStreaming(null);
            setStreamingTools([]);
            setBusy(false);
            break;
        }
      };

      try {
        const client = await getClient();
        client.chatSend({ text: q, agentId: OPERATOR_AGENT_ID, sessionKey }, onEvent);
      } catch (e) {
        setErr(e instanceof Error ? e.message : "Couldn't reach the operator agent.");
        setStreaming(null);
        setStreamingTools([]);
        setBusy(false);
      }
    })();
  }

  async function resolveProposal(turnId: string, proposalId: string, confirm: boolean) {
    try {
      const client = await getClient();
      await client.chatConfirm(proposalId, confirm);
      setTurns((t) =>
        t.map((x) => (x.id === turnId ? { ...x, proposalResolution: confirm ? "confirmed" : "denied" } : x)),
      );
    } catch {
      setTurns((t) => t.map((x) => (x.id === turnId ? { ...x, proposalResolution: "failed" } : x)));
    }
  }

  const hasConversation = turns.length > 0 || streaming !== null;

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-edge px-4 py-3 lg:px-8 lg:py-4">
        <Wrench className="size-5 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <h1 className="truncate font-display text-lg font-bold">Operator Chat</h1>
          <p className="truncate text-xs text-ink-faint">
            Drive the capability lifecycle — surface gaps, draft manifests, promote
            with your confirmation. Not for asking about the corpus. This conversation isn't saved.
          </p>
        </div>
      </div>

      {!hasConversation ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-6 px-4 lg:px-8">
          <div className="text-center">
            <h2 className="font-display text-3xl font-bold sm:text-4xl lg:text-5xl">
              Manage capabilities
            </h2>
            <p className="mt-3 max-w-xl text-base text-ink-dim lg:text-lg">
              List unmet gaps, draft data-manifest capabilities against them, and
              promote them to <code>active</code>. Promotion always asks you to confirm.
            </p>
          </div>
          <div className="w-full max-w-2xl">
            <ChatInput
              onSend={(q) => send(q)}
              busy={busy}
              placeholder="e.g. list current capability gaps"
            />
          </div>
        </div>
      ) : (
        <>
          <div ref={scrollRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4 lg:px-8 lg:py-6">
            <div className="mx-auto max-w-2xl space-y-4">
              {turns.map((t) => (
                <div key={t.id} className="space-y-2">
                  <Bubble turn={t} />
                  {t.toolCalls && t.toolCalls.length > 0 && <ToolCallList calls={t.toolCalls} />}
                  {t.proposal && (
                    <CapabilityProposalCard
                      proposal={t.proposal}
                      resolved={t.proposalResolution !== undefined}
                      resolution={t.proposalResolution}
                      onConfirm={() => void resolveProposal(t.id, t.proposal!.proposalId, true)}
                      onDeny={() => void resolveProposal(t.id, t.proposal!.proposalId, false)}
                    />
                  )}
                </div>
              ))}
              {streaming !== null && (
                <>
                  {streamingTools.length > 0 && <ToolCallList calls={streamingTools} />}
                  {streaming ? (
                    <Bubble turn={{ role: "assistant", content: streaming }} />
                  ) : (
                    <div className="flex items-center gap-2 text-ink-faint">
                      <Loader2 className="size-4 animate-spin" />
                      <span className="text-sm">Working…</span>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
          <div className="mx-auto w-full max-w-2xl px-4 pb-4 lg:px-8 lg:pb-6">
            {err && <p className="mb-2 text-xs font-semibold text-danger-ink">{err}</p>}
            <ChatInput onSend={(q) => send(q)} busy={busy} placeholder="Ask a follow-up..." />
          </div>
        </>
      )}
    </div>
  );
}

function ToolCallList({ calls }: { calls: OperatorToolCall[] }) {
  return (
    <div className="space-y-1.5">
      {calls.map((c) => (
        <div
          key={c.id}
          className="rounded-lg border border-edge bg-card/50 px-3 py-2 text-xs"
        >
          <div className="flex items-center gap-2 font-mono font-semibold text-ink-dim">
            <Wrench className="size-3 shrink-0 text-accent" />
            <span className="truncate">{c.tool}</span>
            {c.output === undefined && c.error === undefined && (
              <Loader2 className="ml-auto size-3 shrink-0 animate-spin" />
            )}
          </div>
          {c.error ? (
            <p className="mt-1 text-danger-ink">{c.error}</p>
          ) : c.output !== undefined ? (
            <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap text-ink-faint">
              {typeof c.output === "string"
                ? c.output
                : JSON.stringify(c.output, null, 2)}
            </pre>
          ) : null}
        </div>
      ))}
    </div>
  );
}
