/* KnowledgeOS domain model — shared contract for db, engine, generation, and UI.
   Everything persisted lives here. IDs are uuid strings. Timestamps are epoch ms. */

export type ID = string;

export type SourceKind =
  | "blank"
  | "text"
  | "pdf"
  | "docx"
  | "audio"
  | "youtube"
  | "url";

export type EngineMode = "local" | "cloud";
export type Provider = "openai" | "anthropic" | "openrouter";

/* ---- Notes & content ---------------------------------------------------- */

/* A note is one study document. Its body is an ordered list of blocks
   (our editor model, serializable to/from Markdown). */
export interface Note {
  id: ID;
  title: string;
  sourceKind: SourceKind;
  /* Raw normalized source text (transcript / extracted document text). Used as
     grounding context for chat and flashcards generation. Empty for a
     CKO-backed note (sourceId set) — I-NC7: no cached source text, generation
     reads the CKO on demand. */
  sourceText: string;
  /* Optional origin metadata (url, filename, duration). */
  sourceMeta?: Record<string, string | number | undefined>;
  /* CKO source_id (P2-2, NITRO-CKO-BACKLOG.md). Presence marks this note as
     CKO-backed: its body is grounded live from /digest, never cached, and it
     can go stale when the CKO changes underneath it. Absent for every other
     source kind (ADR-8's non-CKO uploads, blank/text notes). */
  sourceId?: string;
  blocks: Block[];
  folderId?: ID;
  createdAt: number;
  updatedAt: number;
  lastOpenedAt: number;
}

export type BlockType =
  | "heading1"
  | "heading2"
  | "heading3"
  | "paragraph"
  | "bullet"
  | "numbered"
  | "todo"
  | "quote"
  | "callout"
  | "code"
  | "math"
  | "divider"
  | "table"
  | "frame"; // P2-5, NITRO-CKO-BACKLOG.md: an embedded CKO frame image

export interface Block {
  id: ID;
  type: BlockType;
  /* Inline markdown text for text blocks; language for code; latex for math;
     locator caption (e.g. "[03:45]") for frame. */
  text: string;
  checked?: boolean; // todo
  emoji?: string; // callout / heading marker
  language?: string; // code
  rows?: string[][]; // table
  /* Manifest-relative path, e.g. "abc123/frame_0007.jpg" (frame only) --
     owned by media-worker, never rewritten (P0-4/I-NC23). */
  framePath?: string;
  /* P2-4/P2-5 provenance (I-NC6): the (source_id, content_type, chunk_index)
     triple + verbatim, computed by literal-occurrence check against the
     CKO's raw digest chunks -- never asserted by the model. Only resolvable
     for CKO-backed notes; absent otherwise, and absent on every block
     generated before provenance existed (both valid absent states, never
     retroactively fabricated). Carried across a markdown export/import
     round trip via a companion map keyed by position, not embedded inline
     in the markdown itself (Q-5, NITRO-CKO-BACKLOG.md: markdown has no
     native carrier for these). */
  sourceId?: string;
  contentType?: string;
  chunkIndex?: number;
  verbatim?: boolean;
}

export interface Folder {
  id: ID;
  name: string;
  createdAt: number;
}

/* ---- Study tools -------------------------------------------------------- */

export interface Flashcard {
  id: ID;
  noteId: ID;
  front: string;
  back: string;
  topic: string;
  /* FSRS scheduling state. */
  due: number; // epoch ms when next due
  stability: number;
  difficulty: number;
  reps: number;
  lapses: number;
  lastReview?: number;
  state: "new" | "learning" | "review" | "relearning";
  /* P2-4 provenance (I-NC6): the (source_id, content_type, chunk_index)
     triple + frame_path, computed by literal-occurrence check against the
     CKO's raw digest chunks -- never asserted by the model. Only resolvable
     for CKO-backed notes; absent for non-CKO cards and for cards generated
     before provenance existed (both are valid absent states, not fabricated
     retroactively). Synthesized (non-matching) text is `verbatim: false`
     and carries no chunk key. */
  sourceId?: string;
  contentType?: string;
  chunkIndex?: number;
  framePath?: string | null;
  verbatim?: boolean;
}

/* ---- Chat --------------------------------------------------------------- */

export interface ChatTurn {
  id: ID;
  noteId: ID;
  role: "user" | "assistant";
  content: string;
  at: number;
}

/* ---- Job pipeline ------------------------------------------------------- */

export type JobStage =
  | "ingest"
  | "transcribe"
  | "notes"
  | "title"
  | "flashcards";

export type JobStatus = "queued" | "running" | "done" | "error";

export interface JobFile {
  name: string;
  status: JobStatus;
  error?: string;
  /* CKO ingest only (P2-2): the source landed visual_status "absent" or
     "unknown" — accepted, not silently treated as a clean ingest. */
  degraded?: boolean;
  degradedReason?: string;
}

export interface Job {
  id: ID;
  noteId?: ID;
  label: string;
  stage: JobStage;
  status: JobStatus;
  progress: number; // 0..1
  message: string;
  files?: JobFile[]; // per-file status for multi-upload
  error?: string;
  createdAt: number;
  updatedAt: number;
}

/* ---- Engine preferences ------------------------------------------------- */

export interface EnginePrefs {
  mode: EngineMode | null;
  onboarded: boolean;
  /* Per-mode model selection; empty string = provider/engine default. */
  cloudModel?: string;
  localModel?: string;
  /* llama-server base URL override — only needed when llama-server runs on a
     different host than the one serving this app; empty = LocalEngine's
     same-origin /llm proxy default. */
  localBaseUrl?: string;
  language: string;
}
