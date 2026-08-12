import { useEffect, useRef, useState } from "react";
import { useApp } from "../lib/app";
import { chatAnswer } from "../lib/generation";
import { GoclawClient } from "../lib/chat/goclawClient";
import { askAboutSource } from "../lib/chat/noteChat";
import { uuid, now } from "../lib/ids";
import type { ChatTurn, Note } from "../lib/types";
import { Bubble, ChatInput, type Attachment } from "./chat/ChatWidgets";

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
    if (!question.trim() || busy) return;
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
    await repo?.putChat(userTurn);
    setBusy(true);
    setStreaming("");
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
        const result = await askAboutSource(client, note.sourceId, note.id, modelQuestion);
        full = result.text;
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
      const asst: ChatTurn = {
        id: uuid(),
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
            <ChatInput onSend={send} busy={busy} />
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
            <ChatInput onSend={send} busy={busy} />
          </div>
        </>
      ) : (
        <>
          <div
            ref={scrollRef}
            className={`min-h-0 flex-1 space-y-4 overflow-y-auto ${
              variant === "hero" ? "px-4 py-4 lg:px-8 lg:py-6" : "p-4"
            }`}
          >
            <div className={variant === "hero" ? "mx-auto max-w-2xl space-y-4" : "space-y-4"}>
              {turns.map((t) => (
                <Bubble key={t.id} turn={t} />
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
            <ChatInput onSend={send} busy={busy} />
          </div>
        </>
      )}
    </div>
  );
}
