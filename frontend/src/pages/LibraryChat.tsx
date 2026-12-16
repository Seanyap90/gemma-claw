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

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Folder as FolderIcon, Library, Loader2 } from "lucide-react";
import { useApp } from "../lib/app";
import { GoclawClient } from "../lib/chat/goclawClient";
import { askAboutCorpus, askAboutScope, type CapabilityProposal, type CapabilityGap, type RecentTurn } from "../lib/chat/noteChat";
import { resolveFolderScope } from "../lib/chat/scope";
import { chatTurnActions } from "../lib/chatActionRegistry";
import { uuid, now } from "../lib/ids";
import type { AnnotatedAnswer, Folder, GeneralReference, Note, SynthesizedAnswer } from "../lib/types";
import {
  Bubble,
  ChatInput,
  CapabilityProposalCard,
  CapabilityGapCard,
  ClaimVerificationCard,
  GeneralReferenceCard,
  SynthesizedAnswerCard,
  type Attachment,
} from "../components/chat/ChatWidgets";

interface LocalTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  at: number;
  // P7-2: set only on the assistant turn that proposed a capability.
  proposal?: CapabilityProposal;
  proposalResolution?: "confirmed" | "denied" | "failed";
  // C-4: set only on the assistant turn claim_verify ran against.
  claimVerification?: AnnotatedAnswer;
  // ADR-CR9: set only when the corpus returned no passages and the ungrounded
  // general_reference fallback answered instead.
  generalReference?: GeneralReference;
  // ADR-CR9: set on a troubleshooting/how-to turn that retrieved passages.
  synthesized?: SynthesizedAnswer;
  // F-1: set when the model detected a capability-shaped request with no match.
  capabilityGap?: CapabilityGap;
  // #1 capture loop: source_id of the top passage that grounded this answer,
  // resolved to a note so captured cards get a topical home (a note-less
  // library conversation has none of its own). Absent on ungrounded turns.
  groundingSourceId?: string;
  // Declared decision notice for this turn (text from the declaration), e.g. "your library may not cover this".
  decisionNotice?: string;
}

export default function LibraryChat() {
  const { repo, version } = useApp();
  const [turns, setTurns] = useState<LocalTurn[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [notes, setNotes] = useState<Note[]>([]);
  /* P11-4: null = whole library (today's unchanged behavior). A folder
     scope resolves its whole subtree to a source_id set at send time --
     re-resolved per message rather than cached, so a note moved into or out
     of the folder mid-conversation is reflected on the next turn. */
  const [scopeFolderId, setScopeFolderId] = useState<string | null>(null);
  const [sessionKey, setSessionKey] = useState(() => `corpus-${uuid()}`);
  const scrollRef = useRef<HTMLDivElement>(null);
  const goclawRef = useRef<GoclawClient | null>(null);

  useEffect(() => {
    if (!repo) return;
    let alive = true;
    repo.listFolders().then((fs) => {
      if (alive) setFolders(fs);
    });
    repo.listNotes().then((ns) => {
      if (alive) setNotes(ns);
    });
    return () => {
      alive = false;
    };
  }, [repo, version]);

  /* P11-5 (ADR-22): "N of M searchable" -- recomputed from the same
     folders/notes state the picker already loads, so the count in the
     header always matches what a send would actually resolve to. */
  const scopeCount = useMemo(
    () => (scopeFolderId ? resolveFolderScope(folders, notes, scopeFolderId) : null),
    [folders, notes, scopeFolderId],
  );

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
    if (!question.trim() || busy || !repo) return;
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
      const recent: RecentTurn[] = turns.map((t) => ({
        role: t.role,
        content: t.content,
      }));
      const result = scopeFolderId
        ? await askAboutScope(
            client,
            resolveFolderScope(folders, await repo.listNotes(), scopeFolderId).sourceIds,
            modelQuestion,
            sessionKey,
            recent,
          )
        : await askAboutCorpus(client, modelQuestion, sessionKey, recent, undefined,
            // Source anchor: a message naming a lesson ("Day 35", its URL) pins retrieval to it.
            notes.filter((n) => n.sourceId).map((n) => ({ sourceId: n.sourceId!, title: n.title })));
      const asst: LocalTurn = {
        id: uuid(),
        role: "assistant",
        content: result.text,
        at: now(),
        proposal: result.proposal,
        claimVerification: result.claimVerification,
        generalReference: result.generalReference,
        synthesized: result.synthesized,
        capabilityGap: result.capabilityGap,
        groundingSourceId: result.groundingSourceId,
        decisionNotice: result.decisionNotice,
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
      // Task 3: folder scope's resolved source-id set, so handleChatConfirm
      // scopes passage_set retrieval to it instead of trusting whatever the
      // model's proposal arguments carried -- undefined for whole-library
      // chat, where there is deliberately no scope to enforce.
      const sourceIds = scopeFolderId
        ? resolveFolderScope(folders, notes, scopeFolderId).sourceIds
        : undefined;
      await client.chatConfirm(proposal.proposalId, confirm, sourceIds);
      setTurns((t) =>
        t.map((x) =>
          x.id === turnId ? { ...x, proposalResolution: confirm ? "confirmed" : "denied" } : x,
        ),
      );
    } catch {
      setTurns((t) => t.map((x) => (x.id === turnId ? { ...x, proposalResolution: "failed" } : x)));
    }
  }

  /* Switching scope starts a fresh conversation -- each scope has its own
     goclaw session key (sessionKeyForScope / CORPUS_SESSION_KEY), so
     continuing to show the old turns against a different backend session
     would misrepresent what the model can actually see. */
  function selectScope(folderId: string | null) {
    if (folderId === scopeFolderId) return;
    setScopeFolderId(folderId);
    setSessionKey(`${folderId ? "scope" : "corpus"}-${uuid()}`);
    setTurns([]);
    setStreaming(null);
    setErr(null);
  }

  const scopeFolder = scopeFolderId ? folders.find((f) => f.id === scopeFolderId) : null;
  const hasConversation = turns.length > 0 || streaming !== null;

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-edge px-4 py-3 lg:px-8 lg:py-4">
        <Library className="size-5 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <h1 className="truncate font-display text-lg font-bold">Library Chat</h1>
          <p data-testid="library-chat-scope-summary" className="truncate text-xs text-ink-faint">
            {scopeFolder
              ? `Scoped to "${scopeFolder.name}" and its subfolders (searching ${scopeCount?.sourceIds.length ?? 0} of ${scopeCount?.totalNotes ?? 0} notes). This conversation isn't saved.`
              : "Ask across everything in your knowledge base. This conversation isn't saved."}
          </p>
        </div>
        {folders.length > 0 && (
          <ScopePicker folders={folders} selected={scopeFolderId} onSelect={selectScope} />
        )}
      </div>

      {!hasConversation ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-6 px-4 lg:px-8">
          <div className="text-center">
            <h2 className="font-display text-3xl font-bold sm:text-4xl lg:text-5xl">
              {scopeFolder ? `Ask "${scopeFolder.name}"` : "Ask your whole library"}
            </h2>
            <p className="mt-3 text-base text-ink-dim lg:text-lg">
              {scopeFolder
                ? "Scoped to this folder and its subfolders. This is advisory scope, not a hard boundary."
                : "Not scoped to one note — I'll search across every source you've ingested."}
            </p>
            {scopeFolder && scopeCount && (
              <p data-testid="library-chat-scope-count" className="mt-1 text-sm text-ink-faint">
                Searching {scopeCount.sourceIds.length} of {scopeCount.totalNotes} notes
                {scopeCount.sourceIds.length < scopeCount.totalNotes
                  ? " — the rest aren't ingested, so I can't see them."
                  : ""}
              </p>
            )}
          </div>
          <div className="w-full max-w-2xl">
            <ChatInput onSend={send} busy={busy} placeholder="Ask something about your knowledge base..." />
          </div>
        </div>
      ) : (
        <>
          <div ref={scrollRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4 lg:px-8 lg:py-6">
            <div className="mx-auto max-w-2xl space-y-4">
              {turns.map((t, i) => (
                <div key={t.id} className="space-y-2">
                  {t.decisionNotice && (
                    <p className="text-xs font-medium text-amber-700">{t.decisionNotice}</p>
                  )}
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
                  {t.capabilityGap && <CapabilityGapCard gap={t.capabilityGap} />}
                  {t.claimVerification && <ClaimVerificationCard result={t.claimVerification} />}
                  {t.generalReference && <GeneralReferenceCard result={t.generalReference} />}
                  {t.synthesized && <SynthesizedAnswerCard result={t.synthesized} />}
                  {/* #1 capture loop: a note-less library turn files captured
                      cards under the note that grounded it. Only when the
                      grounding source resolves to a note in the library --
                      ungrounded turns (no source) show no capture action. */}
                  {t.role === "assistant" &&
                    (() => {
                      const noteId = t.groundingSourceId
                        ? notes.find((n) => n.sourceId === t.groundingSourceId)?.id
                        : undefined;
                      if (!noteId) return null;
                      const question =
                        i > 0 && turns[i - 1].role === "user" ? turns[i - 1].content : "";
                      return chatTurnActions().map((a) => (
                        <a.Component
                          key={a.name}
                          noteId={noteId}
                          question={question}
                          answer={t.content}
                        />
                      ));
                    })()}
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

function ScopePicker({
  folders,
  selected,
  onSelect,
}: {
  folders: Folder[];
  selected: string | null;
  onSelect: (folderId: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const active = selected ? folders.find((f) => f.id === selected) : null;
  return (
    <div className="relative">
      <button
        data-testid="scope-picker-trigger"
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-xl border border-edge bg-card px-3 py-2 text-sm font-semibold whitespace-nowrap shadow-soft hover:bg-card-hover"
      >
        {active ? <FolderIcon className="size-4 shrink-0" /> : <Library className="size-4 shrink-0" />}
        {active ? active.name : "Whole Library"}
        <ChevronDown className="size-3.5 shrink-0 text-ink-faint" />
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-20 mt-1 max-h-72 w-56 overflow-y-auto rounded-xl border border-edge bg-card p-1 shadow-modal">
            <button
              data-testid="scope-picker-option-all"
              onClick={() => {
                onSelect(null);
                setOpen(false);
              }}
              className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
            >
              <Library className="size-4 shrink-0 text-ink-faint" />
              Whole Library
            </button>
            {folders.map((f) => (
              <button
                key={f.id}
                data-testid={`scope-picker-option-${f.id}`}
                onClick={() => {
                  onSelect(f.id);
                  setOpen(false);
                }}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
              >
                <FolderIcon className="size-4 shrink-0 text-ink-faint" />
                <span className="truncate">{f.name}</span>
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
