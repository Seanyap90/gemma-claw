import { useEffect, useRef, useState } from "react";
import { NavLink, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Download,
  FileText,
  History,
  Loader2,
  Menu,
  MessageCircle,
  MoreVertical,
  Palette,
  X,
} from "lucide-react";
import { toggleTheme } from "../lib/theme";
import { useApp } from "../lib/app";
import { useIsDesktop } from "../lib/useMediaQuery";
import BlockEditor from "../components/BlockEditor";
import Assistant from "../components/Assistant";
import NoteCapabilities from "../components/NoteCapabilities";
import { noteView, noteViews, registerNoteView } from "../lib/noteViewRegistry";
import {
  downloadMarkdownWithProvenance,
  downloadText,
  exportDocxHtml,
  printPdf,
} from "../lib/export";
import { now } from "../lib/ids";
import { queueNoteSave, subscribeQueueStatus } from "../lib/db/offlineQueue";
import type { Block, Note } from "../lib/types";

/* P1-4/AC-4: a CKO source that landed "absent" or "unknown" visual coverage
   is accepted, not rejected — but must stay visibly flagged, not silently
   treated as complete. */
function isDegraded(note: Note): boolean {
  const status = note.sourceMeta?.visualStatus;
  return note.sourceId != null && (status === "absent" || status === "unknown");
}

/* Editor is the substrate default and stays inline because its render
   signature is unique (needs onNote to persist edits back into the note-
   loader state above). Every other view comes from the registry, so a
   vertical adding a view is one register() call and no NoteView edit. */
const EDITOR_RAIL = { view: "editor", icon: FileText, label: "Editor" } as const;
function useRailViews() {
  return [EDITOR_RAIL, ...noteViews().map((v) => ({ view: v.view, icon: v.icon, label: v.label }))];
}

/* Substrate registers the chat view (`Assistant`); the learning vertical
   registers the flashcards view via lib/learning/index.ts's bootstrap. */
registerNoteView({
  view: "chat",
  icon: MessageCircle,
  label: "Chat",
  render: ({ note }) => <Assistant note={note} variant="hero" />,
});

export default function NoteView() {
  const { id, view = "editor" } = useParams();
  const navigate = useNavigate();
  const { repo } = useApp();
  const rail = useRailViews();
  const [note, setNote] = useState<Note | null>(null);
  const [missing, setMissing] = useState(false);
  /* §7.4 (NITRO-CKO-BACKLOG.md): a media-worker outage must read as a stated
     outage, never as an infinite "Loading…" (which looks identical to a slow
     network) or, worse, as "note not found". httpStore.get rejects on a
     network/5xx failure rather than resolving undefined, so that failure
     mode is distinguishable from "this note really doesn't exist" -- caught
     here rather than left to become an unhandled rejection. */
  const [outage, setOutage] = useState<string | null>(null);

  useEffect(() => {
    if (!repo || !id) return;
    let alive = true;
    setOutage(null);
    repo
      .getNote(id)
      .then((n) => {
        if (!alive) return;
        if (!n) {
          setMissing(true);
          return;
        }
        n.lastOpenedAt = now();
        // Best-effort touch -- a failed lastOpenedAt bump must not block
        // opening a note that was just read successfully.
        repo.putNote(n).catch(() => {});
        setNote(n);
      })
      .catch((e) => {
        if (!alive) return;
        setOutage(e instanceof Error ? e.message : "Can't reach the server.");
      });
    return () => {
      alive = false;
    };
  }, [repo, id]);

  useEffect(() => {
    if (missing) navigate("/", { replace: true });
  }, [missing, navigate]);

  /* Desktop keeps the UI-SPEC 64px icon rail on the left. Below `lg` that rail
     becomes a top bar (back + theme) plus a labelled bottom tab bar, so the
     three views stay one tap apart without stealing horizontal room. */
  return (
    <div className="flex h-full flex-col bg-bg lg:flex-row">
      <aside className="hidden w-16 shrink-0 flex-col items-center border-r border-edge bg-panel py-4 lg:flex">
        <button
          onClick={() => navigate("/")}
          className="rounded-lg p-2 text-ink-dim hover:bg-card-hover hover:text-ink"
          aria-label="Back to dashboard"
        >
          <Menu className="size-5" />
        </button>
        <nav className="mt-6 flex flex-col gap-2">
          {rail.map(({ view: v, icon: Icon, label }) => (
            <NavLink
              key={v}
              to={`/notes/${id}/${v}`}
              title={label}
              className={({ isActive }) =>
                `rounded-xl p-2.5 ${
                  isActive
                    ? "bg-card text-ink shadow-soft"
                    : "text-ink-dim hover:bg-card-hover hover:text-ink"
                }`
              }
            >
              <Icon className="size-5" />
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto flex flex-col items-center gap-3">
          <button
            onClick={() => toggleTheme()}
            className="rounded-xl p-2.5 text-ink-dim hover:bg-card-hover hover:text-ink"
            aria-label="Toggle theme"
          >
            <Palette className="size-5" />
          </button>
          <div className="flex size-8 items-center justify-center rounded-full bg-accent-soft font-display text-xs font-bold text-accent">
            N
          </div>
        </div>
      </aside>

      <header className="flex shrink-0 items-center gap-2 border-b border-edge bg-panel px-3 py-2.5 lg:hidden">
        <button
          onClick={() => navigate("/")}
          className="rounded-lg p-2 text-ink-dim hover:bg-card-hover hover:text-ink"
          aria-label="Back to dashboard"
        >
          <ArrowLeft className="size-5" />
        </button>
        {/* The editor renders its own editable title row, so showing it here
            too would spend a second line of a phone screen on the same text. */}
        <span className="min-w-0 flex-1 truncate font-display text-sm font-bold text-ink-dim">
          {view === "editor" ? "" : (note?.title ?? "Loading…")}
        </span>
        <button
          onClick={() => toggleTheme()}
          className="rounded-lg p-2 text-ink-dim hover:bg-card-hover hover:text-ink"
          aria-label="Toggle theme"
        >
          <Palette className="size-5" />
        </button>
      </header>

      <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">
        {!note ? (
          outage ? (
            <div data-testid="note-view-outage" className="flex h-full flex-col items-center justify-center gap-1 px-6 text-center">
              <p className="font-display text-lg font-semibold text-ink-dim">
                Can't reach the server
              </p>
              <p className="max-w-sm text-sm text-ink-faint">
                This note is stored on the server and can't be read while it's
                unreachable. Your note has not been lost — try again once the
                connection is back.
              </p>
            </div>
          ) : (
            <div data-testid="note-view-loading" className="flex h-full items-center justify-center gap-2.5 text-ink-faint">
              <Loader2 className="size-5 animate-spin text-accent" />
              <span>Loading…</span>
            </div>
          )
        ) : view === "editor" ? (
          <EditorView note={note} onNote={setNote} />
        ) : (() => {
          const registered = noteView(view);
          if (!registered) return null;
          const Render = registered.render;
          return <Render note={note} />;
        })()}
      </main>

      <nav className="pb-safe flex shrink-0 border-t border-edge bg-panel lg:hidden">
        {rail.map(({ view: v, icon: Icon, label }) => (
          <NavLink
            key={v}
            to={`/notes/${id}/${v}`}
            className={({ isActive }) =>
              `flex flex-1 flex-col items-center gap-1 py-2 text-[11px] font-semibold ${
                isActive ? "text-accent" : "text-ink-dim"
              }`
            }
          >
            <Icon className="size-5" />
            {label}
          </NavLink>
        ))}
      </nav>
    </div>
  );
}

function EditorView({
  note,
  onNote,
}: {
  note: Note;
  onNote: (n: Note) => void;
}) {
  const { repo } = useApp();
  const isDesktop = useIsDesktop();
  /* The assistant is docked open beside the editor on desktop; on a phone it
     is a full-screen sheet, so it starts closed and the header's "Assistant"
     button summons it. Crossing the breakpoint re-applies that default. */
  const [panelOpen, setPanelOpen] = useState(isDesktop);
  const [title, setTitle] = useState(note.title);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /* The debounced save below had no error handling at all until P3-3b's
     If-Match landed -- harmless while every PUT always succeeded
     unconditionally, but a 412 (two devices editing the same note) or a
     plain outage now rejects, and the edit is only ever applied to local
     React state (`onNote(next)` above), never actually persisted.
     P3-3c's queueNoteSave (lib/db/offlineQueue.ts) buffers a failed save
     and retries with backoff instead of just failing once; this state
     mirrors its reported status so the failure is visible rather than
     silently indistinguishable from "saved". "queued" means it will keep
     retrying automatically; "conflict" means it won't (someone else wrote
     to this note while offline -- no generic merge exists, see the queue's
     own comment). */
  const [saveStatus, setSaveStatus] = useState<{
    kind: "queued" | "conflict";
    detail?: string;
  } | null>(null);

  useEffect(() => setPanelOpen(isDesktop), [isDesktop]);

  useEffect(() => {
    if (!repo) return;
    return subscribeQueueStatus(note.id, (status, detail) => {
      if (status === "saved") setSaveStatus(null);
      else setSaveStatus({ kind: status, detail });
    });
  }, [repo, note.id]);

  function persist(patch: Partial<Note>) {
    const next = { ...note, ...patch, updatedAt: now() };
    onNote(next);
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      if (repo) queueNoteSave(repo, next);
    }, 400);
  }

  function onBlocks(blocks: Block[]) {
    persist({ blocks });
  }

  return (
    <div className="flex h-full min-h-0">
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-2 px-3 py-3 lg:px-6 lg:py-4">
          <input
            data-testid="note-view-title-input"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={() => persist({ title: title.trim() || "Untitled Document" })}
            className="min-w-0 flex-1 bg-transparent font-display text-lg font-bold outline-none lg:text-xl"
          />
          <div className="flex shrink-0 items-center gap-1 lg:gap-2">
            <button
              className="hidden rounded-lg p-2 text-ink-dim hover:bg-card-hover hover:text-ink sm:block"
              aria-label="Version history"
            >
              <History className="size-4.5" />
            </button>
            <ExportMenu note={{ ...note, title }} />
            {!panelOpen && (
              <button
                onClick={() => setPanelOpen(true)}
                className="rounded-xl bg-accent-soft px-3 py-1.5 font-display text-sm font-bold whitespace-nowrap text-ink hover:opacity-90 lg:px-4"
              >
                Assistant
              </button>
            )}
          </div>
        </div>
        {isDegraded(note) && (
          <div className="mx-3 mb-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-sm font-semibold text-amber-700 lg:mx-6 lg:mb-4">
            Limited visual coverage for this source ({note.sourceMeta?.visualStatus}) — ingested
            anyway rather than silently treated as complete.
          </div>
        )}
        {saveStatus?.kind === "queued" && (
          <div className="mx-3 mb-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-sm font-semibold text-amber-700 lg:mx-6 lg:mb-4">
            Unsaved — reconnecting… Your latest edit is safe in this browser tab and will save
            automatically once the connection is back.
          </div>
        )}
        {saveStatus?.kind === "conflict" && (
          <div className="mx-3 mb-3 rounded-xl border border-danger-ink/30 bg-danger-soft px-4 py-2.5 text-sm font-semibold text-danger-ink lg:mx-6 lg:mb-4">
            {saveStatus.detail}
          </div>
        )}
        {note.sourceId && (
          <div className="mx-3 mb-3 lg:mx-6">
            <NoteCapabilities note={note} />
          </div>
        )}
        <div className="mx-3 mb-3 min-h-0 flex-1 overflow-y-auto rounded-card border border-edge bg-card p-4 shadow-soft lg:mx-6 lg:mb-6 lg:p-8">
          <BlockEditor key={note.id} blocks={note.blocks} onChange={onBlocks} />
        </div>
      </div>

      {panelOpen ? (
        <div className="fixed inset-0 z-40 flex flex-col bg-card lg:static lg:z-auto lg:my-6 lg:mr-6 lg:w-[420px] lg:shrink-0 lg:rounded-card lg:border lg:border-edge lg:shadow-soft">
          <div className="flex items-center justify-between border-b border-edge p-3 lg:border-b-0">
            <span className="pl-1 font-display text-sm font-bold text-ink-dim">Assistant</span>
            <div className="flex items-center gap-2">
              <button
                onClick={() => setPanelOpen(false)}
                className="rounded-xl bg-accent-soft p-2 text-ink hover:opacity-90"
                aria-label="Collapse assistant"
              >
                <ChevronRight className="hidden size-4 lg:block" />
                <X className="size-4 lg:hidden" />
              </button>
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <Assistant note={note} variant="panel" />
          </div>
        </div>
      ) : (
        <button
          onClick={() => setPanelOpen(true)}
          className="m-6 hidden h-fit rounded-xl bg-accent-soft p-2 text-ink hover:opacity-90 lg:block"
          aria-label="Open assistant"
        >
          <ChevronLeft className="size-4" />
        </button>
      )}
    </div>
  );
}

function ExportMenu({ note }: { note: Note }) {
  const [open, setOpen] = useState(false);
  const items: [string, () => void][] = [
    ["Export Markdown", () => downloadMarkdownWithProvenance(note)],
    ["Export PDF", () => printPdf(note)],
    ["Export Word", () => downloadText(`${note.title}.doc`, exportDocxHtml(note), "application/msword")],
  ];
  return (
    <div className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        className="rounded-lg p-2 text-ink-dim hover:bg-card-hover hover:text-ink"
        aria-label="More"
      >
        <MoreVertical className="size-4.5" />
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-20 mt-1 w-44 rounded-xl border border-edge bg-card p-1 shadow-modal">
            {items.map(([label, fn]) => (
              <button
                key={label}
                onClick={() => {
                  fn();
                  setOpen(false);
                }}
                className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
              >
                <Download className="size-3.5 text-ink-dim" />
                {label}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
