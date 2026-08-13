/* P6-2, corpus-scoped half (NITRO-CKO-BACKLOG.md; §6.11, I-NC11, §7.4).
   Chat over the WHOLE knowledge base, not one note -- grounded via
   goclaw/lib/chat/noteChat.ts's askAboutCorpus (retrieve.sh with no
   source_id, same mechanism §6.11 names as already-supported "cross-source
   retrieval... plain HTTP on media-worker").

   Deliberately ephemeral (confirmed with the operator): artifacts.db's
   chat_turns table requires a note_id, and there is no note for a
   library-wide conversation to belong to. This conversation lives in
   memory for the tab's lifetime and is gone on reload -- stated in the UI,
   not silently different from note chat. */

import { useEffect, useRef, useState } from "react";
import { Library, Loader2 } from "lucide-react";
import { GoclawClient } from "../lib/chat/goclawClient";
import { askAboutCorpus, type CapabilityProposal } from "../lib/chat/noteChat";
import { uuid, now } from "../lib/ids";
import { Bubble, ChatInput, CapabilityProposalCard, type Attachment } from "../components/chat/ChatWidgets";

interface LocalTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  at: number;
  // P7-2: set only on the assistant turn that proposed a capability.
  proposal?: CapabilityProposal;
  proposalResolution?: "confirmed" | "denied" | "failed";
}

export default function LibraryChat() {
  const [turns, setTurns] = useState<LocalTurn[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const goclawRef = useRef<GoclawClient | null>(null);

  async function getGoclawClient(): Promise<GoclawClient> {
    if (!goclawRef.current) {
      const c = new GoclawClient();
      await c.connect();
      goclawRef.current = c;
    }
    return goclawRef.current;
  }
  useEffect(() => () => goclawRef.current?.close(), []);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [turns, streaming]);

  async function send(question: string, attachments: Attachment[] = []) {
    if (!question.trim() || busy) return;
    setErr(null);
    const displayContent = attachments.length
      ? `${question.trim()}\n\n${attachments.map((a) => `📎 ${a.name}`).join("  ")}`
      : question.trim();
    const modelQuestion = attachments.length
      ? `The user attached ${attachments.length} document(s) for you to use as context:\n\n` +
        attachments.map((a) => `--- ${a.name} ---\n${a.text}`).join("\n\n") +
        `\n\n---\n\nTheir question: ${question.trim()}`
      : question.trim();

    const userTurn: LocalTurn = { id: uuid(), role: "user", content: displayContent, at: now() };
    setTurns((t) => [...t, userTurn]);
    setBusy(true);
    setStreaming("");
    try {
      // Not streamed token-by-token, same reasoning as note-scoped chat: a
      // degraded run (I-NC11) discards whatever prose the model produced,
      // so showing it live first would violate "never" even briefly.
      const client = await getGoclawClient();
      const result = await askAboutCorpus(client, modelQuestion);
      const asst: LocalTurn = {
        id: uuid(),
        role: "assistant",
        content: result.text,
        at: now(),
        proposal: result.proposal,
      };
      setTurns((t) => [...t, asst]);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setStreaming(null);
      setBusy(false);
    }
  }

  // P7-2 (ADR-11): the ONLY place this component ever calls chatConfirm --
  // resolves in-place on the turn that carried the proposal so its buttons
  // become "confirmed"/"declined" rather than staying live after use.
  async function resolveProposal(turnId: string, proposal: CapabilityProposal, confirm: boolean) {
    try {
      const client = await getGoclawClient();
      await client.chatConfirm(proposal.proposalId, confirm);
      setTurns((t) =>
        t.map((x) =>
          x.id === turnId ? { ...x, proposalResolution: confirm ? "confirmed" : "denied" } : x,
        ),
      );
    } catch {
      setTurns((t) => t.map((x) => (x.id === turnId ? { ...x, proposalResolution: "failed" } : x)));
    }
  }

  const hasConversation = turns.length > 0 || streaming !== null;

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 items-center gap-3 border-b border-edge px-4 py-3 lg:px-8 lg:py-4">
        <Library className="size-5 shrink-0 text-accent" />
        <div className="min-w-0">
          <h1 className="truncate font-display text-lg font-bold">Library Chat</h1>
          <p className="truncate text-xs text-ink-faint">
            Ask across everything in your knowledge base. This conversation isn't saved.
          </p>
        </div>
      </div>

      {!hasConversation ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-6 px-4 lg:px-8">
          <div className="text-center">
            <h2 className="font-display text-3xl font-bold sm:text-4xl lg:text-5xl">
              Ask your whole library
            </h2>
            <p className="mt-3 text-base text-ink-dim lg:text-lg">
              Not scoped to one note — I'll search across every source you've ingested.
            </p>
          </div>
          <div className="w-full max-w-2xl">
            <ChatInput onSend={send} busy={busy} placeholder="Ask something about your knowledge base..." />
          </div>
        </div>
      ) : (
        <>
          <div ref={scrollRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4 lg:px-8 lg:py-6">
            <div className="mx-auto max-w-2xl space-y-4">
              {turns.map((t) => (
                <div key={t.id} className="space-y-2">
                  <Bubble turn={t} />
                  {t.proposal && (
                    <CapabilityProposalCard
                      proposal={t.proposal}
                      resolved={t.proposalResolution !== undefined}
                      resolution={t.proposalResolution}
                      onConfirm={() => void resolveProposal(t.id, t.proposal!, true)}
                      onDeny={() => void resolveProposal(t.id, t.proposal!, false)}
                    />
                  )}
                </div>
              ))}
              {streaming !== null && (
                <div className="flex items-center gap-2 text-ink-faint">
                  <Loader2 className="size-4 animate-spin" />
                  <span className="text-sm">Searching your library…</span>
                </div>
              )}
            </div>
          </div>
          <div className="mx-auto w-full max-w-2xl px-4 pb-4 lg:px-8 lg:pb-6">
            {err && <p className="mb-2 text-xs font-semibold text-danger-ink">{err}</p>}
            <ChatInput onSend={send} busy={busy} placeholder="Ask a follow-up..." />
          </div>
        </>
      )}
    </div>
  );
}
