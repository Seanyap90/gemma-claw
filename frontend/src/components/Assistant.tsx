import { useEffect, useRef, useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { useApp } from "../lib/app";
import { chatAnswer } from "../lib/generation";
import { GoclawClient } from "../lib/chat/goclawClient";
import { askAboutSource, type CapabilityProposal, type CapabilityGap, type RecentTurn } from "../lib/chat/noteChat";
import { uuid, now } from "../lib/ids";
import type { AnnotatedAnswer, ChatTurn, GeneralReference, Note, SynthesizedAnswer } from "../lib/types";
import { Bubble, ChatInput, CapabilityProposalCard, CapabilityGapCard, ClaimVerificationCard, GeneralReferenceCard, SynthesizedAnswerCard, type Attachment } from "./chat/ChatWidgets";
import { chatTurnActions } from "../lib/chatActionRegistry";

const CLEAR_CHAT_CONFIRM =
  "Clear this chat?\n\n" +
  "This clears the chat and its context, so the next question starts with " +
  "no memory of this conversation. Your note and anything you've saved for " +
  "review stay as they are.";

/* Shared chat surface. `hero` = the full-page chat view; `panel` = the editor's
   collapsible side assistant. Streams tokens live and persists both turns. */
export default function Assistant({
  note,
  variant,
}: {
  note: Note;
  variant: "hero" | "panel";
}) {
  const { repo, engine } = useApp();
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [clearing, setClearing] = useState(false);
  // True from the click until `busy` takes over, which only happens after the
  // user turn's write. Clearing in that gap would race the write.
  const turnStarting = useRef(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  // Lazily connected, one connection reused across sends for this note's
  // lifetime -- only CKO-backed notes (note.sourceId set) ever touch this;
  // a non-CKO note keeps using `engine` exactly as before (P6-2,
  // NITRO-CKO-BACKLOG.md: goclaw's tools are CKO-specific, so routing a
  // blank/PDF/DOCX note's chat through the agent loop would have nothing
  // useful to ground on).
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

  /* §7.4 (NITRO-CKO-BACKLOG.md): a media-worker outage failing to load past
     chat history must not read as "no conversation yet" -- the welcome
     screen below is otherwise indistinguishable from a real empty history.
     Sending a new message still works even during an outage (chat
     generation goes through goclaw directly, not artifacts.db); this only
     covers the history *load*. Kept separate from `err` (send failures),
     which clears at the start of every send and would hide an outage
     banner the moment the user tries to use the still-working compose box. */
  const [outage, setOutage] = useState<string | null>(null);

  /* P7-2 (ADR-11): a proposal is transient, session-only state -- ChatTurn
     (artifacts.db's chat_turns table) has no column for it and none is
     added here, so a reload shows the assistant's prose with no confirm
     card, same as before this task. Keyed by the assistant turn's id. */
  const [proposals, setProposals] = useState<Record<string, CapabilityProposal>>({});
  const [proposalResolutions, setProposalResolutions] = useState<
    Record<string, "confirmed" | "denied" | "failed">
  >({});
  /* C-4: same transient, turn-id-keyed, session-only posture as `proposals`
     above -- claim_verify's output has nowhere to live in ChatTurn either. */
  const [claimVerifications, setClaimVerifications] = useState<Record<string, AnnotatedAnswer>>({});
  /* ADR-CR9: same transient, turn-id-keyed, session-only posture as
     claimVerifications -- general_reference's fallback answer has nowhere to
     live in ChatTurn either. */
  const [generalReferences, setGeneralReferences] = useState<Record<string, GeneralReference>>({});
  /* ADR-CR9: same transient, turn-id-keyed, session-only posture -- the
     synthesized blend has nowhere to live in ChatTurn either. */
  const [synthesized, setSynthesized] = useState<Record<string, SynthesizedAnswer>>({});
  const [capabilityGaps, setCapabilityGaps] = useState<Record<string, CapabilityGap>>({});

  useEffect(() => {
    setOutage(null);
    repo
      ?.chatFor(note.id)
      .then(setTurns)
      .catch((e) => setOutage(e instanceof Error ? e.message : "Can't reach the server."));
  }, [repo, note.id]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [turns, streaming]);

  async function send(question: string, attachments: Attachment[] = []) {
    if (!question.trim() || busy || clearing) return;
    setErr(null);
    // A CKO-backed note answers over goclaw's runtime (askAboutSource
    // below), which needs no `engine` at all -- only a non-CKO note falls
    // through to the plain completion call, which does.
    if (!note.sourceId && !engine) {
      setErr("Set up your engine in Settings first (pick Local or add a key).");
      return;
    }
    /* The turn we store/show is what the user typed plus a chip line naming any
       attachments; the model additionally receives the attached text inline. */
    const displayContent = attachments.length
      ? `${question.trim()}\n\n${attachments.map((a) => `📎 ${a.name}`).join("  ")}`
      : question.trim();
    const modelQuestion = attachments.length
      ? `The user attached ${attachments.length} document(s) for you to use as context:\n\n` +
        attachments.map((a) => `--- ${a.name} ---\n${a.text}`).join("\n\n") +
        `\n\n---\n\nTheir question: ${question.trim()}`
      : question.trim();
    const userTurn: ChatTurn = {
      id: uuid(),
      noteId: note.id,
      role: "user",
      content: displayContent,
      at: now(),
    };
    const history = [...turns];
    setTurns([...history, userTurn]);
    const epoch = repo?.chatEpoch(note.id);
    turnStarting.current = true;
    try {
      await repo?.putChat(userTurn);
    } finally {
      turnStarting.current = false;
    }
    setBusy(true);
    setStreaming("");
    const pendingAssistantId = uuid();
    try {
      let full: string;
      if (note.sourceId) {
        // Grounded over the CKO via goclaw's agent loop (P6-2). Not
        // streamed token-by-token: a run classified "degraded" (I-NC11 --
        // every retrieval attempt failed) discards whatever prose the model
        // produced and substitutes a stated-outage message instead, so
        // streaming that prose live would show the user text this contract
        // explicitly promises they'll never see.
        const client = await getGoclawClient();
        const recent: RecentTurn[] = history.map((t) => ({
          role: t.role,
          content: t.content,
        }));
        const result = await askAboutSource(client, note.sourceId, note.id, modelQuestion, recent);
        full = result.text;
        if (result.proposal) {
          const proposal = result.proposal;
          setProposals((p) => ({ ...p, [pendingAssistantId]: proposal }));
        }
        if (result.claimVerification) {
          const cv = result.claimVerification;
          setClaimVerifications((p) => ({ ...p, [pendingAssistantId]: cv }));
        }
        if (result.generalReference) {
          const gr = result.generalReference;
          setGeneralReferences((p) => ({ ...p, [pendingAssistantId]: gr }));
        }
        if (result.synthesized) {
          const sy = result.synthesized;
          setSynthesized((p) => ({ ...p, [pendingAssistantId]: sy }));
        }
        if (result.capabilityGap) {
          const gap = result.capabilityGap;
          setCapabilityGaps((p) => ({ ...p, [pendingAssistantId]: gap }));
        }
      } else {
        // Guaranteed non-null: the guard above returns early for a non-CKO
        // note (note.sourceId absent) when engine is unset.
        if (!engine) throw new Error("Set up your engine in Settings first (pick Local or add a key).");
        let acc = "";
        full = await chatAnswer(engine, note, history, modelQuestion, (d) => {
          acc += d;
          setStreaming(acc);
        });
        full = full || acc;
      }
      // Switching between editor and chat remounts this component, so a turn
      // can outlive the instance that disabled its Clear button. If the chat
      // was cleared meanwhile, this answer must not land in the empty chat.
      if (repo?.chatEpoch(note.id) !== epoch) return;
      const asst: ChatTurn = {
        id: pendingAssistantId,
        noteId: note.id,
        role: "assistant",
        content: full,
        at: now(),
      };
      await repo?.putChat(asst);
      setTurns((t) => [...t, asst]);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setStreaming(null);
      setBusy(false);
    }
  }

  /* Deletes the persisted turns and the server's conversation context in one
     operation, then drops what this component holds: `turns` is what the next
     send's "Recent conversation" is built from, so it has to go too. A turn in
     progress blocks this rather than being cancelled (chat.abort panics live
     goclaw). goclaw's own sessions need nothing: every turn gets a fresh key. */
  async function clearChat() {
    if (!repo || busy || clearing || turnStarting.current) return;
    if (!window.confirm(CLEAR_CHAT_CONFIRM)) return;
    const noteId = note.id;
    setErr(null);
    setClearing(true);
    try {
      await repo.clearChat(noteId);
      setTurns((t) => t.filter((turn) => turn.noteId !== noteId));
      setProposals({});
      setProposalResolutions({});
      setClaimVerifications({});
      setGeneralReferences({});
      setSynthesized({});
      setCapabilityGaps({});
    } catch (e) {
      const detail = e instanceof Error ? e.message : "Something went wrong.";
      setErr(`Couldn't clear this chat: ${detail}`);
      // Show what's really there, however far the failed clear got.
      await repo.chatFor(noteId).then(setTurns).catch(() => {});
    } finally {
      setClearing(false);
    }
  }

  // P7-2 (ADR-11): the ONLY place this component ever calls chatConfirm --
  // mirrors LibraryChat's corpus-scoped counterpart. Resolves in-place by
  // turn id so the card's buttons become "confirmed"/"declined" rather than
  // staying live after use.
  async function resolveProposal(turnId: string, proposal: CapabilityProposal, confirm: boolean) {
    try {
      const client = await getGoclawClient();
      await client.chatConfirm(proposal.proposalId, confirm);
      setProposalResolutions((r) => ({ ...r, [turnId]: confirm ? "confirmed" : "denied" }));
    } catch {
      setProposalResolutions((r) => ({ ...r, [turnId]: "failed" }));
    }
  }

  const hasConversation = turns.length > 0 || streaming !== null;

  return (
    <div className="flex h-full flex-col">
      {variant === "hero" && !hasConversation ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-6 px-4 lg:px-8">
          <div className="text-center">
            <h1 className="font-display text-3xl font-bold sm:text-4xl lg:text-5xl">
              Hey, I'm Nitro
            </h1>
            <p className="mt-3 text-base text-ink-dim lg:text-lg">
              Ask me anything about the source material.
            </p>
          </div>
          {outage && (
            <p className="max-w-md text-center text-xs font-semibold text-danger-ink">
              Can't reach the server — earlier history for this note couldn't be loaded, but you
              can still ask a question.
            </p>
          )}
          <div className="w-full max-w-2xl">
            <ChatInput onSend={send} busy={busy || clearing} />
          </div>
        </div>
      ) : variant === "panel" && !hasConversation ? (
        <>
          <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
            <h2 className="font-display text-2xl font-bold lg:text-3xl">Hey, I'm Nitro</h2>
            <p className="text-ink-dim">
              I can work with you on your doc and answer any questions!
            </p>
            {outage && (
              <p className="text-xs font-semibold text-danger-ink">
                Can't reach the server — earlier history for this note couldn't be loaded, but
                you can still ask a question.
              </p>
            )}
          </div>
          <div className="p-4">
            {err && <p className="mb-2 text-xs font-semibold text-danger-ink">{err}</p>}
            <ChatInput onSend={send} busy={busy || clearing} />
          </div>
        </>
      ) : (
        <>
          {turns.length > 0 && (
            <div
              className={`flex shrink-0 justify-end ${
                variant === "hero" ? "mx-auto w-full max-w-2xl px-4 pt-3 lg:px-8" : "px-4 pt-2"
              }`}
            >
              <button
                type="button"
                data-testid="chat-clear-button"
                onClick={() => void clearChat()}
                disabled={busy || clearing}
                title={busy ? "Wait for the reply to finish" : undefined}
                className="flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-semibold text-ink-dim hover:bg-danger-soft hover:text-danger-ink disabled:opacity-60"
              >
                {clearing ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Trash2 className="h-3.5 w-3.5" />
                )}
                {clearing ? "Clearing…" : "Clear chat"}
              </button>
            </div>
          )}
          <div
            ref={scrollRef}
            className={`min-h-0 flex-1 space-y-4 overflow-y-auto ${
              variant === "hero" ? "px-4 py-4 lg:px-8 lg:py-6" : "p-4"
            }`}
          >
            <div className={variant === "hero" ? "mx-auto max-w-2xl space-y-4" : "space-y-4"}>
              {turns.map((t, i) => (
                <div key={t.id} className="space-y-2">
                  <Bubble turn={t} />
                  {proposals[t.id] && (
                    <CapabilityProposalCard
                      proposal={proposals[t.id]}
                      resolved={proposalResolutions[t.id] !== undefined}
                      resolution={proposalResolutions[t.id]}
                      onConfirm={() => void resolveProposal(t.id, proposals[t.id], true)}
                      onDeny={() => void resolveProposal(t.id, proposals[t.id], false)}
                    />
                  )}
                  {capabilityGaps[t.id] && <CapabilityGapCard gap={capabilityGaps[t.id]} />}
                  {claimVerifications[t.id] && <ClaimVerificationCard result={claimVerifications[t.id]} />}
                  {generalReferences[t.id] && <GeneralReferenceCard result={generalReferences[t.id]} />}
                  {synthesized[t.id] && <SynthesizedAnswerCard result={synthesized[t.id]} />}
                  {/* #1 capture loop: verticals register per-turn actions
                      (e.g. "Save to review"); the substrate names none of them. */}
                  {t.role === "assistant" &&
                    chatTurnActions().map((a) => (
                      <a.Component
                        key={a.name}
                        noteId={note.id}
                        question={i > 0 && turns[i - 1].role === "user" ? turns[i - 1].content : ""}
                        answer={t.content}
                      />
                    ))}
                </div>
              ))}
              {streaming !== null && (
                <Bubble turn={{ role: "assistant", content: streaming || "…" }} />
              )}
            </div>
          </div>
          <div
            className={
              variant === "hero"
                ? "mx-auto w-full max-w-2xl px-4 pb-4 lg:px-8 lg:pb-6"
                : "p-4"
            }
          >
            {err && <p className="mb-2 text-xs font-semibold text-danger-ink">{err}</p>}
            <ChatInput onSend={send} busy={busy || clearing} />
          </div>
        </>
      )}
    </div>
  );
}
