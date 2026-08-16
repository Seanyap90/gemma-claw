import { useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import {
  ArrowUpDown,
  Check,
  ChevronRight,
  FileAudio,
  FilePlus2,
  FileText,
  Folder as FolderIcon,
  FolderPlus,
  Link2,
  Loader2,
  MoreVertical,
  Pencil,
  Play,
  Search,
  Trash2,
} from "lucide-react";
import CreateNoteModal, { type NoteSource } from "../components/CreateNoteModal";
import { useApp } from "../lib/app";
import type { IngestInput } from "../lib/ingest";
import { createNoteFromSources } from "../lib/generation/pipeline";
import { downloadMarkdownWithProvenance } from "../lib/export";
import {
  loadSort,
  saveSort,
  sortNotes,
  titleMarker,
  SORT_OPTIONS,
  type SortKey,
} from "../lib/noteOrder";
import { uuid, now } from "../lib/ids";
import type { Folder, Job, Note, SourceKind } from "../lib/types";

const creationCards: {
  source: NoteSource | "blank";
  title: string;
  subtitle: string;
  icon: typeof FilePlus2;
}[] = [
  { source: "blank", title: "Blank document", subtitle: "Start from scratch", icon: FilePlus2 },
  { source: "audio", title: "Upload audio", subtitle: "Transcribe an audio file", icon: FileAudio },
  { source: "document", title: "Document upload", subtitle: "Any PDF, DOC, PPT, etc", icon: FileText },
  { source: "link", title: "Website link", subtitle: "YouTube or website link", icon: Link2 },
];

/* Sorting lives in lib/noteOrder so Settings' bulk export can write notes in
   the same order this list last showed them in. */

/* Row subtitle reflects the active sort so the ordering is self-explanatory. */
function noteSubtitle(n: Note, sort: SortKey): string {
  switch (sort) {
    case "modified":
      return `Edited ${relTime(n.updatedAt)}`;
    case "created":
      return `Created ${relTime(n.createdAt)}`;
    case "playlist": {
      const idx = n.sourceMeta?.playlistIndex;
      return typeof idx === "number" ? `#${idx} in playlist` : "Not from a playlist";
    }
    case "course": {
      const marker = titleMarker(n.title);
      if (marker) return marker; // "Day 3", "Part 2", "#4"
      const idx = n.sourceMeta?.playlistIndex;
      return typeof idx === "number" ? `#${idx} in playlist` : "No sequence in title";
    }
    case "viewed":
    default:
      return `Last opened ${relTime(n.lastOpenedAt)}`;
  }
}

function sourceIcon(kind: SourceKind) {
  if (kind === "youtube") return { Icon: Play, color: "text-red-500 bg-red-500/10" };
  if (kind === "audio") return { Icon: FileAudio, color: "text-accent bg-accent-softer" };
  if (kind === "pdf" || kind === "docx") return { Icon: FileText, color: "text-accent bg-accent-softer" };
  if (kind === "url") return { Icon: Link2, color: "text-accent bg-accent-softer" };
  return { Icon: FileText, color: "text-accent bg-accent-softer" };
}

/* P11-2: a folder may not be moved into its own descendant (ADR-20). Folders
   carry no If-Match, so this client-side check is the only guard -- walk
   `newParentId`'s ancestor chain and refuse if `id` appears in it. */
function wouldCreateCycle(folders: Folder[], id: string, newParentId: string | null): boolean {
  if (newParentId === id) return true;
  const byId = new Map(folders.map((f) => [f.id, f]));
  let cur = newParentId ?? undefined;
  const seen = new Set<string>();
  while (cur !== undefined) {
    if (cur === id || seen.has(cur)) return true;
    seen.add(cur);
    cur = byId.get(cur)?.parentId;
  }
  return false;
}

function folderPath(folders: Folder[], id: string | null): Folder[] {
  const byId = new Map(folders.map((f) => [f.id, f]));
  const path: Folder[] = [];
  let cur = id ?? undefined;
  const seen = new Set<string>();
  while (cur !== undefined && !seen.has(cur)) {
    const f = byId.get(cur);
    if (!f) break;
    path.unshift(f);
    seen.add(cur);
    cur = f.parentId;
  }
  return path;
}

function relTime(ms: number): string {
  const s = Math.floor((Date.now() - ms) / 1000);
  if (s < 60) return "just now";
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} minute${m > 1 ? "s" : ""} ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} hour${h > 1 ? "s" : ""} ago`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d} day${d > 1 ? "s" : ""} ago`;
  const mo = Math.floor(d / 30);
  if (mo < 12) return `${mo} month${mo > 1 ? "s" : ""} ago`;
  return `${Math.floor(mo / 12)} year${mo >= 24 ? "s" : ""} ago`;
}

export default function Dashboard() {
  const navigate = useNavigate();
  const { repo, engine, prefs, version, bump } = useApp();
  const [tab, setTab] = useState<"mine" | "shared">("mine");
  const [modal, setModal] = useState<NoteSource | null>(null);
  const [notes, setNotes] = useState<Note[]>([]);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<SortKey>(loadSort);
  const [job, setJob] = useState<Job | null>(null);
  const [err, setErr] = useState<string | null>(null);
  /* §7.4 (NITRO-CKO-BACKLOG.md): a media-worker outage must read as a stated
     outage, never as an empty library -- listNotes() used to have no
     .catch() at all, so a rejected fetch left `notes` at its initial `[]`
     and rendered "No notes yet / Create your first note", which is exactly
     the "my data is gone" misreading §7.4 exists to prevent. Kept separate
     from `err` (generation failures) since that state is cleared at the
     start of every generate attempt and would make an outage banner
     disappear on an unrelated action. */
  const [outage, setOutage] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!repo) return;
    let alive = true;
    repo
      .listNotes()
      .then((ns) => {
        if (!alive) return;
        setNotes(ns);
        setOutage(null);
      })
      .catch((e) => {
        if (!alive) return;
        setOutage(e instanceof Error ? e.message : "Can't reach the server.");
      });
    return () => {
      alive = false;
    };
  }, [repo, version]);

  useEffect(() => {
    if (!repo) return;
    let alive = true;
    repo
      .listFolders()
      .then((fs) => {
        if (!alive) return;
        setFolders(fs);
      })
      .catch(() => {
        /* Folder-list failure isn't the §7.4 outage case notes already cover
           — leaving `folders` at its last-known value is enough; the note
           grid itself still reflects the real outage state via `outage`. */
      });
    return () => {
      alive = false;
    };
  }, [repo, version]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  async function createBlank() {
    if (!repo) return;
    const note: Note = {
      id: uuid(),
      title: "Untitled Document",
      sourceKind: "blank",
      sourceText: "",
      blocks: [],
      createdAt: now(),
      updatedAt: now(),
      lastOpenedAt: now(),
    };
    await repo.putNote(note);
    bump();
    navigate(`/notes/${note.id}/editor`);
  }

  async function handleGenerate(inputs: IngestInput[]) {
    if (!repo) return;
    if (!engine) {
      setModal(null);
      setErr("Set up your engine in Settings first (pick Local or add a key).");
      return;
    }
    setErr(null);
    try {
      const id = await createNoteFromSources({
        repo,
        engine,
        inputs,
        language: prefs.language,
        onProgress: setJob,
      });
      setModal(null);
      setJob(null);
      bump();
      navigate(`/notes/${id}/editor`);
    } catch (e) {
      setJob(null);
      setModal(null);
      setErr(e instanceof Error ? e.message : "Generation failed.");
    }
  }

  useEffect(() => {
    saveSort(sort);
  }, [sort]);

  async function createFolder(name: string, parentId?: string) {
    if (!repo) return;
    await repo.putFolder({ id: uuid(), name, createdAt: now(), parentId });
    bump();
  }

  async function renameFolder(id: string, name: string) {
    if (!repo) return;
    const f = folders.find((x) => x.id === id);
    if (!f) return;
    await repo.putFolder({ ...f, name });
    bump();
  }

  async function deleteFolder(id: string) {
    if (!repo) return;
    /* Reparents children to this folder's own parent (ADR-20, P11-2) --
       repo.deleteFolder never orphans, so nothing is lost and no
       non-empty-folder guard is needed here. */
    await repo.deleteFolder(id);
    if (selectedFolderId === id) {
      const deleted = folders.find((f) => f.id === id);
      setSelectedFolderId(deleted?.parentId ?? null);
    }
    bump();
  }

  async function moveFolder(id: string, newParentId: string | null) {
    if (!repo) return;
    if (wouldCreateCycle(folders, id, newParentId)) return;
    const f = folders.find((x) => x.id === id);
    if (!f) return;
    await repo.putFolder({ ...f, parentId: newParentId ?? undefined });
    bump();
  }

  async function moveNoteToFolder(note: Note, folderId: string | null) {
    if (!repo) return;
    await repo.putNote({ ...note, folderId: folderId ?? undefined });
    bump();
  }

  const folderFiltered = notes.filter(
    (n) => selectedFolderId === null || n.folderId === selectedFolderId,
  );
  const filtered = sortNotes(
    folderFiltered.filter((n) => n.title.toLowerCase().includes(query.toLowerCase())),
    sort,
  );
  /* The Today / Earlier split is meaningful only when ordering by recency of
     viewing; other sorts show one flat list labelled with the active order. */
  const grouped = sort === "viewed";
  const today = grouped ? filtered.filter((n) => Date.now() - n.lastOpenedAt < 86400000) : [];
  const earlier = grouped ? filtered.filter((n) => Date.now() - n.lastOpenedAt >= 86400000) : [];

  return (
    <div className="px-4 py-6 sm:px-6 lg:px-10 lg:py-8">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight sm:text-3xl lg:text-4xl">Dashboard</h1>
          <p className="mt-1 text-base text-ink-faint lg:text-lg">Create new notes</p>
        </div>
        <label className="flex w-full shrink-0 items-center gap-2 rounded-xl border border-edge bg-card px-3 py-2 text-ink-faint shadow-soft sm:w-72">
          <Search className="size-4" />
          <input
            ref={searchRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search (⌘K)"
            className="w-full bg-transparent text-sm outline-none placeholder:text-ink-faint"
          />
        </label>
      </div>

      <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2 sm:gap-4 xl:grid-cols-4">
        {creationCards.map(({ source, title, subtitle, icon: Icon }) => (
          <button
            key={title}
            data-testid={`dashboard-new-note-${source}`}
            onClick={() => (source === "blank" ? createBlank() : setModal(source))}
            className="group flex items-center gap-4 rounded-card border border-edge bg-card p-4 text-left shadow-soft transition hover:bg-card-hover"
          >
            <span className="flex size-11 shrink-0 items-center justify-center rounded-xl bg-accent-softer">
              <Icon className="size-5 text-accent" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate font-display font-bold">{title}</span>
              <span className="block truncate text-sm text-ink-faint">{subtitle}</span>
            </span>
            <ChevronRight className="size-5 shrink-0 text-ink-faint transition group-hover:translate-x-0.5" />
          </button>
        ))}
      </div>

      {err && (
        <div className="mt-4 rounded-xl border border-danger-ink/30 bg-danger-soft px-4 py-3 text-sm font-semibold text-danger-ink">
          {err}
        </div>
      )}

      <div className="mt-8 flex flex-wrap items-center justify-between gap-3">
        <div className="flex rounded-full border border-edge bg-panel p-1">
          {(
            [
              ["mine", "My Notes"],
              ["shared", "Shared with Me"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={`rounded-full px-3 py-1.5 text-sm font-semibold whitespace-nowrap sm:px-4 ${
                tab === key ? "bg-card text-ink shadow-soft" : "text-ink-faint hover:text-ink"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <SortMenu sort={sort} onChange={setSort} />
          <NewFolderButton onCreate={createFolder} />
        </div>
      </div>

      <div className="mt-6 flex flex-col gap-6 lg:flex-row">
        <FolderRail
          folders={folders}
          notes={notes}
          selected={selectedFolderId}
          onSelect={setSelectedFolderId}
          onCreate={createFolder}
          onRename={renameFolder}
          onDelete={deleteFolder}
          onMove={moveFolder}
        />
        <div className="min-w-0 flex-1">
          {selectedFolderId && (
            <Breadcrumbs
              path={folderPath(folders, selectedFolderId)}
              onNavigate={setSelectedFolderId}
            />
          )}
          {tab === "shared" ? (
            <Empty
              title="Nothing shared with you yet"
              sub="Notes classmates share with you will appear here."
            />
          ) : outage ? (
            <Empty
              title="Can't reach the server"
              sub="Your notes are still there — this is a connection problem, not an empty library. Try again once the connection is back."
            />
          ) : filtered.length === 0 ? (
            <Empty
              title={query ? "No matching notes" : selectedFolderId ? "No notes in this folder" : "No notes yet"}
              sub={
                query
                  ? "Try a different search."
                  : selectedFolderId
                    ? "Move a note here from its menu, or create one above."
                    : "Create your first note from a recording, document, or link above."
              }
            />
          ) : (
            <div className="space-y-6">
              {grouped ? (
                <>
                  {today.length > 0 && (
                    <Group
                      label="Today"
                      notes={today}
                      sort={sort}
                      repo={repo}
                      bump={bump}
                      navigate={navigate}
                      folders={folders}
                      onMove={moveNoteToFolder}
                    />
                  )}
                  {earlier.length > 0 && (
                    <Group
                      label="Earlier"
                      notes={earlier}
                      sort={sort}
                      repo={repo}
                      bump={bump}
                      navigate={navigate}
                      folders={folders}
                      onMove={moveNoteToFolder}
                    />
                  )}
                </>
              ) : (
                <Group
                  label={SORT_OPTIONS.find((o) => o.key === sort)!.label}
                  notes={filtered}
                  sort={sort}
                  repo={repo}
                  bump={bump}
                  navigate={navigate}
                  folders={folders}
                  onMove={moveNoteToFolder}
                />
              )}
            </div>
          )}
        </div>
      </div>

      {modal && (
        <CreateNoteModal
          source={modal}
          busy={!!job}
          onGenerate={handleGenerate}
          onClose={() => setModal(null)}
        />
      )}
      {job && <JobOverlay job={job} />}
    </div>
  );
}

function Group({
  label,
  notes,
  sort,
  repo,
  bump,
  navigate,
  folders,
  onMove,
}: {
  label: string;
  notes: Note[];
  sort: SortKey;
  repo: ReturnType<typeof useApp>["repo"];
  bump: () => void;
  navigate: ReturnType<typeof useNavigate>;
  folders: Folder[];
  onMove: (note: Note, folderId: string | null) => void;
}) {
  return (
    <div>
      <p className="mb-2 text-sm font-semibold text-ink-faint">{label}</p>
      <div className="space-y-3">
        {notes.map((n) => {
          const { Icon, color } = sourceIcon(n.sourceKind);
          return (
            <div
              key={n.id}
              onClick={() => navigate(`/notes/${n.id}/editor`)}
              className="group flex cursor-pointer items-center gap-3 rounded-card border border-edge bg-card p-3 shadow-soft transition hover:bg-card-hover sm:gap-4 sm:p-4"
            >
              <span className={`flex size-10 shrink-0 items-center justify-center rounded-xl ${color}`}>
                <Icon className="size-5" />
              </span>
              <div className="min-w-0 flex-1">
                <p className="truncate font-display font-bold">{n.title}</p>
                <p className="truncate text-sm text-ink-faint">{noteSubtitle(n, sort)}</p>
              </div>
              <RowMenu
                folders={folders}
                currentFolderId={n.folderId ?? null}
                onExport={() => downloadMarkdownWithProvenance(n)}
                onMove={(folderId) => onMove(n, folderId)}
                onDelete={async () => {
                  await repo?.deleteNote(n.id);
                  bump();
                }}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}

function RowMenu({
  folders,
  currentFolderId,
  onExport,
  onMove,
  onDelete,
}: {
  folders: Folder[];
  currentFolderId: string | null;
  onExport: () => void;
  onMove: (folderId: string | null) => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [moveOpen, setMoveOpen] = useState(false);
  /* Hover-to-reveal has no touch equivalent, so the kebab stays visible below
     `lg`; desktop keeps the reference behaviour of revealing it on row hover. */
  return (
    <div className="relative" onClick={(e) => e.stopPropagation()}>
      <button
        onClick={() => setOpen((o) => !o)}
        className="rounded-lg p-2 text-ink-faint transition hover:bg-card-hover hover:text-ink lg:opacity-0 lg:group-hover:opacity-100"
        aria-label="More"
      >
        <MoreVertical className="size-4.5" />
      </button>
      {open && (
        <>
          <div
            className="fixed inset-0 z-10"
            onClick={() => {
              setOpen(false);
              setMoveOpen(false);
            }}
          />
          <div className="absolute right-0 z-20 mt-1 w-48 rounded-xl border border-edge bg-card p-1 shadow-modal">
            <button
              onClick={() => {
                onExport();
                setOpen(false);
              }}
              className="w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
            >
              Export Markdown
            </button>
            <button
              onClick={() => setMoveOpen((o) => !o)}
              className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
            >
              Move to folder
              <ChevronRight className="size-4 text-ink-faint" />
            </button>
            {moveOpen && (
              <div className="max-h-48 overflow-y-auto border-t border-edge py-1">
                <button
                  onClick={() => {
                    onMove(null);
                    setOpen(false);
                    setMoveOpen(false);
                  }}
                  className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
                >
                  No folder
                  {currentFolderId === null && <Check className="size-4 text-accent" />}
                </button>
                {folders.map((f) => (
                  <button
                    key={f.id}
                    onClick={() => {
                      onMove(f.id);
                      setOpen(false);
                      setMoveOpen(false);
                    }}
                    className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
                  >
                    <span className="truncate">{f.name}</span>
                    {currentFolderId === f.id && <Check className="size-4 shrink-0 text-accent" />}
                  </button>
                ))}
              </div>
            )}
            <button
              onClick={() => {
                onDelete();
                setOpen(false);
              }}
              className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-danger-ink hover:bg-danger-soft"
            >
              <Trash2 className="size-3.5" /> Delete
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function NewFolderButton({ onCreate }: { onCreate: (name: string) => void }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  function submit() {
    const trimmed = name.trim();
    if (trimmed) onCreate(trimmed);
    setName("");
    setOpen(false);
  }
  return (
    <div className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-xl border border-edge bg-card px-3 py-2 text-sm font-semibold whitespace-nowrap shadow-soft hover:bg-card-hover sm:px-4"
      >
        <FolderPlus className="size-4 shrink-0" />
        New Folder
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-20 mt-1 w-64 rounded-xl border border-edge bg-card p-3 shadow-modal">
            <input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") submit();
                if (e.key === "Escape") setOpen(false);
              }}
              placeholder="Folder name"
              className="w-full rounded-lg border border-edge bg-panel px-3 py-2 text-sm outline-none placeholder:text-ink-faint"
            />
            <button
              onClick={submit}
              disabled={!name.trim()}
              className="mt-2 w-full rounded-lg bg-accent px-3 py-2 text-sm font-semibold text-white disabled:opacity-50"
            >
              Create
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function Breadcrumbs({
  path,
  onNavigate,
}: {
  path: Folder[];
  onNavigate: (id: string | null) => void;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-center gap-1 text-sm text-ink-faint">
      <button onClick={() => onNavigate(null)} className="hover:text-ink hover:underline">
        All Notes
      </button>
      {path.map((f) => (
        <span key={f.id} className="flex items-center gap-1">
          <ChevronRight className="size-3.5" />
          <button onClick={() => onNavigate(f.id)} className="hover:text-ink hover:underline">
            {f.name}
          </button>
        </span>
      ))}
    </div>
  );
}

function FolderRail({
  folders,
  notes,
  selected,
  onSelect,
  onCreate,
  onRename,
  onDelete,
  onMove,
}: {
  folders: Folder[];
  notes: Note[];
  selected: string | null;
  onSelect: (id: string | null) => void;
  onCreate: (name: string, parentId?: string) => void;
  onRename: (id: string, name: string) => void;
  onDelete: (id: string) => void;
  onMove: (id: string, newParentId: string | null) => void;
}) {
  if (folders.length === 0) return null;
  const countFor = (id: string | null) =>
    id === null ? notes.length : notes.filter((n) => n.folderId === id).length;
  const children = (parentId: string | undefined) => folders.filter((f) => f.parentId === parentId);

  function renderLevel(parentId: string | undefined, depth: number) {
    return children(parentId).map((f) => (
      <FolderNode
        key={f.id}
        folder={f}
        depth={depth}
        count={countFor(f.id)}
        active={selected === f.id}
        allFolders={folders}
        onSelect={() => onSelect(f.id)}
        onCreateChild={(name) => onCreate(name, f.id)}
        onRename={(name) => onRename(f.id, name)}
        onDelete={() => onDelete(f.id)}
        onMove={(newParentId) => onMove(f.id, newParentId)}
      >
        {renderLevel(f.id, depth + 1)}
      </FolderNode>
    ));
  }

  return (
    <aside className="shrink-0 lg:w-64">
      <div className="space-y-0.5">
        <button
          onClick={() => onSelect(null)}
          className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm font-semibold transition ${
            selected === null ? "bg-card-hover text-ink" : "text-ink-dim hover:bg-card-hover hover:text-ink"
          }`}
        >
          <span>All Notes</span>
          <span className="text-xs text-ink-faint">{countFor(null)}</span>
        </button>
        {renderLevel(undefined, 0)}
      </div>
    </aside>
  );
}

function FolderNode({
  folder,
  depth,
  count,
  active,
  allFolders,
  onSelect,
  onCreateChild,
  onRename,
  onDelete,
  onMove,
  children,
}: {
  folder: Folder;
  depth: number;
  count: number;
  active: boolean;
  allFolders: Folder[];
  onSelect: () => void;
  onCreateChild: (name: string) => void;
  onRename: (name: string) => void;
  onDelete: () => void;
  onMove: (newParentId: string | null) => void;
  children: ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(folder.name);
  const [addingChild, setAddingChild] = useState(false);
  const [childName, setChildName] = useState("");
  const [menuOpen, setMenuOpen] = useState(false);
  const [moveOpen, setMoveOpen] = useState(false);

  function submitRename() {
    const trimmed = name.trim();
    if (trimmed && trimmed !== folder.name) onRename(trimmed);
    setEditing(false);
  }

  function submitChild() {
    const trimmed = childName.trim();
    if (trimmed) onCreateChild(trimmed);
    setChildName("");
    setAddingChild(false);
  }

  /* Valid move targets: root, plus any folder that isn't this one and isn't
     its descendant (ADR-20 cycle prevention). */
  const moveTargets = allFolders.filter((f) => !wouldCreateCycle(allFolders, folder.id, f.id));

  return (
    <div>
      {editing ? (
        <div className="flex items-center gap-1 px-1 py-1" style={{ paddingLeft: depth * 16 }}>
          <input
            autoFocus
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submitRename();
              if (e.key === "Escape") {
                setName(folder.name);
                setEditing(false);
              }
            }}
            onBlur={submitRename}
            className="w-full rounded-lg border border-edge bg-panel px-2 py-1.5 text-sm outline-none"
          />
        </div>
      ) : (
        <div
          onClick={onSelect}
          style={{ paddingLeft: depth * 16 }}
          className={`group flex w-full cursor-pointer items-center gap-2 rounded-lg py-2 pr-2 text-sm transition ${
            active ? "bg-card-hover text-ink font-semibold" : "text-ink-dim hover:bg-card-hover hover:text-ink"
          }`}
        >
          <FolderIcon className="size-4 shrink-0" />
          <span className="min-w-0 flex-1 truncate">{folder.name}</span>
          <span className="text-xs text-ink-faint">{count}</span>
          {/* Hover-to-reveal has no touch equivalent (RowMenu's own kebab
              hit this first) -- stays visible below `lg`, desktop keeps the
              reveal-on-row-hover behaviour. */}
          <div className="relative flex shrink-0 items-center gap-0.5 lg:opacity-0 lg:group-hover:opacity-100">
            <button
              onClick={(e) => {
                e.stopPropagation();
                setAddingChild(true);
              }}
              className="rounded p-1 text-ink-faint hover:bg-card hover:text-ink"
              aria-label="New subfolder"
            >
              <FolderPlus className="size-3.5" />
            </button>
            <button
              onClick={(e) => {
                e.stopPropagation();
                setEditing(true);
              }}
              className="rounded p-1 text-ink-faint hover:bg-card hover:text-ink"
              aria-label="Rename folder"
            >
              <Pencil className="size-3.5" />
            </button>
            <button
              onClick={(e) => {
                e.stopPropagation();
                setMenuOpen((o) => !o);
              }}
              className="rounded p-1 text-ink-faint hover:bg-card hover:text-ink"
              aria-label="More"
            >
              <MoreVertical className="size-3.5" />
            </button>
            {menuOpen && (
              <>
                <div
                  className="fixed inset-0 z-10"
                  onClick={(e) => {
                    e.stopPropagation();
                    setMenuOpen(false);
                    setMoveOpen(false);
                  }}
                />
                <div
                  className="absolute right-0 top-full z-20 mt-1 w-44 rounded-xl border border-edge bg-card p-1 shadow-modal"
                  onClick={(e) => e.stopPropagation()}
                >
                  <button
                    onClick={() => setMoveOpen((o) => !o)}
                    className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
                  >
                    Move to
                    <ChevronRight className="size-4 text-ink-faint" />
                  </button>
                  {moveOpen && (
                    <div className="max-h-48 overflow-y-auto border-t border-edge py-1">
                      <button
                        onClick={() => {
                          onMove(null);
                          setMenuOpen(false);
                          setMoveOpen(false);
                        }}
                        className="w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
                      >
                        Root
                      </button>
                      {moveTargets.map((t) => (
                        <button
                          key={t.id}
                          onClick={() => {
                            onMove(t.id);
                            setMenuOpen(false);
                            setMoveOpen(false);
                          }}
                          className="w-full truncate rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
                        >
                          {t.name}
                        </button>
                      ))}
                    </div>
                  )}
                  <button
                    onClick={() => {
                      onDelete();
                      setMenuOpen(false);
                    }}
                    className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-danger-ink hover:bg-danger-soft"
                  >
                    <Trash2 className="size-3.5" /> Delete
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
      {addingChild && (
        <div className="flex items-center gap-1 px-1 py-1" style={{ paddingLeft: (depth + 1) * 16 }}>
          <input
            autoFocus
            value={childName}
            onChange={(e) => setChildName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submitChild();
              if (e.key === "Escape") setAddingChild(false);
            }}
            onBlur={submitChild}
            placeholder="Subfolder name"
            className="w-full rounded-lg border border-edge bg-panel px-2 py-1.5 text-sm outline-none placeholder:text-ink-faint"
          />
        </div>
      )}
      {children}
    </div>
  );
}

function SortMenu({ sort, onChange }: { sort: SortKey; onChange: (s: SortKey) => void }) {
  const [open, setOpen] = useState(false);
  const active = SORT_OPTIONS.find((o) => o.key === sort)!;
  return (
    <div className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-xl border border-edge bg-card px-3 py-2 text-sm font-semibold whitespace-nowrap shadow-soft hover:bg-card-hover sm:px-4"
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <ArrowUpDown className="size-4 shrink-0" />
        <span className="hidden text-ink-faint sm:inline">Sort:</span>
        {active.label}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-20 mt-1 w-48 rounded-xl border border-edge bg-card p-1 shadow-modal" role="listbox">
            {SORT_OPTIONS.map((o) => (
              <button
                key={o.key}
                role="option"
                aria-selected={o.key === sort}
                onClick={() => {
                  onChange(o.key);
                  setOpen(false);
                }}
                className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm hover:bg-card-hover"
              >
                {o.label}
                {o.key === sort && <Check className="size-4 text-accent" />}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function Empty({ title, sub }: { title: string; sub: string }) {
  return (
    <div className="mt-10 flex flex-col items-center gap-1 py-16 text-center">
      <p className="font-display text-lg font-semibold text-ink-dim">{title}</p>
      <p className="text-sm text-ink-faint">{sub}</p>
    </div>
  );
}

function JobOverlay({ job }: { job: Job }) {
  return (
    <div data-testid="dashboard-job-overlay" className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/40">
      <div className="max-h-[85dvh] w-[440px] max-w-full overflow-y-auto rounded-modal bg-card p-6 shadow-modal sm:p-8">
        {/* A spinner only, deliberately: long steps (YouTube pulls, big PDFs)
            can't report granular progress, and a stalled bar reads as frozen. */}
        <div className="flex items-center gap-3">
          <Loader2 className="size-6 animate-spin text-accent" />
          <h2 data-testid="dashboard-job-overlay-message" className="font-display text-xl font-bold">{job.message}</h2>
        </div>
        {job.files && job.files.length > 1 && (
          <ul className="mt-4 space-y-1.5">
            {job.files.map((f, i) => (
              <li key={i} className="flex items-center justify-between text-sm">
                <span className="truncate text-ink-dim">{f.name}</span>
                <span
                  title={f.degraded ? f.degradedReason : undefined}
                  className={
                    f.status === "done"
                      ? f.degraded
                        ? "text-amber-600"
                        : "text-green-600"
                      : f.status === "error"
                        ? "text-danger-ink"
                        : "text-ink-faint"
                  }
                >
                  {f.status === "done"
                    ? f.degraded
                      ? "⚠ limited"
                      : "✓"
                    : f.status === "error"
                      ? f.error || "failed"
                      : f.status === "running"
                        ? "…"
                        : "queued"}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
