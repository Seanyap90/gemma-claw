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
  /* P3-2b (I-NC20, SPEC §6.6): the source's ETag as it stood at the moment
     this note's body was generated. SPEC §6.6 fixes it as exactly that -- "the
     ETag captured at generation". Absent for non-CKO notes (nothing to be
     stale against) and for every note generated before P3-2b existed; absence
     means "unknown", never "stale" -- fabricating a stamp from today's ETag
     would assert the note is current when nobody checked. */
  sourceStamp?: string;
  sourceStampParts?: SourceStampParts;
}

/* P3-2b: the four inputs media-worker hashes into the ETag, captured alongside
   it. The hash alone answers "did anything change"; it cannot answer "what
   changed", and the difference is expensive. `/reindex_all` bumps `generation`
   for every source, so on the ETag alone a routine corpus rebuild marks the
   entire library stale and offers to regenerate 59 notes at 88-267 s each.
   With the parts, a generation-only delta is recognisable as "frames may have
   moved" and can be answered by re-running frame enrichment instead of the
   model. Kept as a nested object, not four flat fields, because it is always
   read as a unit and is versioned as a unit by I-NC20 (already amended once,
   under F-18). */
export interface SourceStampParts {
  manifestDigest: string;
  correctionsDigest: string;
  sidecarDigest: string;
  generation: number;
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
  /* P3-2b (I-NC18, SPEC §6.6): a hash of this block's content as it was
     GENERATED, written once at generation and never rewritten afterwards --
     including when the user edits the block. That is what makes it useful:
     comparing it to a hash of the block's current content is what separates
     generated-untouched from generated-then-edited (P3-5's three-way
     classification).

     ABSENCE IS LOAD-BEARING AND IRREVERSIBLE IN EFFECT. I-NC18: "a block with
     no generation hash was never generated, and is never replaced, moved or
     deleted by regeneration under any confirmation path." So an absent
     genHash permanently exempts a block from regeneration. It must never be
     fabricated for a block whose provenance is merely unknown, and equally it
     must never be dropped by a code path that rewrites blocks -- a markdown
     round trip that loses it silently converts a generated block into an
     untouchable one. See markdown.ts's companion-map handling. */
  genHash?: string;
  /* P3-2b (I-NC19): the merge key regeneration matches on, independent of
     `id` -- ids are regenerated on every markdown parse. Formula fixed by
     I-NC19: the provenance triple when `verbatim: true`, else heading-path +
     ordinal. Stored rather than recomputed (SPEC §6.6) because the heading
     path it derives from can itself be edited by the user. */
  stableKey?: string;
}

export interface Folder {
  id: ID;
  name: string;
  createdAt: number;
  /* P11-2: nesting. Undefined = root. A folder may not be its own ancestor
     -- callers that move a folder must validate that before writing (raw_json
     storage means the server enforces nothing here, ADR-20). */
  parentId?: ID;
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
  /* P3-2b (I-NC9, SPEC §6.6): the merge key regeneration matches cards on.
     I-NC9 asks for "a stable identity derived from content and provenance",
     and the operative word is *stable*: regeneration re-runs a nondeterministic
     model, so any key derived from the card's wording will not survive a
     rerun, every card would come back unmatched, and the FSRS history of a
     card reviewed five times would retire with it (AC-10 would fail by
     construction rather than by bug). This is therefore the provenance triple
     plus an ordinal disambiguating multiple cards drawn from one chunk.

     Absent when the triple did not resolve -- a non-CKO note, or a card whose
     text matched no chunk verbatim (I-NC6 makes that a valid absent state).
     An absent key never auto-matches, so such a card is retired rather than
     replaced; losing history is recoverable, silently attaching one card's
     history to another card's content is not. */
  stableKey?: string;
  /* P3-2b (I-NC9): "unmatched old cards are retired, not deleted, until the
     user confirms." Epoch ms of retirement; absent means not retired.

     Deliberately NOT a fifth value in `state` above: that enum belongs to
     FSRS, which P3-5's do-not-modify list protects, and overwriting it would
     discard the very scheduling state retirement is meant to preserve. As a
     separate field the row keeps `due`/`stability`/`reps`/`lapses` intact, so
     un-retiring restores a card whole. */
  retiredAt?: number;
  /* #1 capture loop: origin of a card that was NOT generated from a note's
     body. "chat" marks a card captured from a chat answer -- it has no
     provenance triple (so no stableKey) and must never be retired by
     regenerateNote's mergeCards, which would otherwise sweep it as an
     unmatched old card. Absent for ordinary body/CKO-generated cards. */
  origin?: "chat";
}

/* ---- Chat --------------------------------------------------------------- */

export interface ChatTurn {
  id: ID;
  noteId: ID;
  role: "user" | "assistant";
  content: string;
  at: number;
}

/* ---- Capabilities ------------------------------------------------------- */

export interface Capability {
  name: string;
  version: string;
  status: string;
  runnable: boolean;
  input: { scope: string };
  output: { type: string; schema?: string };
}

/* ---- Capability runs ---------------------------------------------------- */

export type CapabilityRunState = "queued" | "running" | "succeeded" | "degraded" | "failed" | "cancelled";

export interface CapabilityRun {
  run_id: string;
  manifest_name: string;
  manifest_version: number;
  // C-2 (CR-SPEC §5.1): null for passage_set/answer-scoped runs with no
  // source_id-bearing passage -- no longer always a source scope.
  source_id: string | null;
  state: CapabilityRunState;
  stages: unknown[];
  output: unknown | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

/* ---- Reasoning capability output shapes (CR-SPEC §5.2) ------------------ */

export interface AnnotatedClaim {
  text: string;
  classification: "grounded" | "inference_marked" | "unsupported";
  evidence: string;
}

export interface AnnotatedAnswer {
  answer: string;
  claims: AnnotatedClaim[];
  warnings: string[];
}

export interface CoverageReport {
  covered: string[];
  partial: string[];
  not_covered: string[];
}

export interface DecomposedAnswer {
  sub_questions: string[];
  sub_answers: string[];
  merged: string;
}

/* ADR-CR9: general_reference's output. An ungrounded, parametric-knowledge
   answer offered ONLY when the corpus returned zero passages for a question.
   Never claim_verify'd and never rendered with the grounded-answer chrome --
   `recollection` is the GenRead verbalization the model committed to before
   answering, surfaced so a wrong answer is catchable rather than silent. */
export interface GeneralReference {
  recollection: string;
  answer: string;
  confidence: "high" | "medium" | "low";
  /* set when the card was kept because it recommends something different from the main answer */
  differs?: boolean;
}

/* ADR-CR9: synthesize_with_knowledge's output. The intelligent-librarian
   blend for troubleshooting/how-to questions that DID retrieve passages:
   from_notes (grounded in the corpus, each point cited) is kept strictly
   separate from from_general_knowledge (gemma's parametric contribution),
   and recommendation fuses them. Rendered with the grounded half visually
   distinct from the fenced general half -- claim_verify's trust boundary,
   preserved by structure rather than by a post-hoc check. */
export interface SynthesizedNote {
  point: string;
  source: string;
}
export interface SynthesizedAnswer {
  from_notes: SynthesizedNote[];
  from_general_knowledge: string;
  recommendation: string;
  confidence: "high" | "medium" | "low";
  /* set when the card was kept because it recommends something different from the main answer */
  differs?: boolean;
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
  /* C-4 (CR-BACKLOG.md; Q-3 sign-off): on-by-default, user-toggleable.
     Gates whether askAboutSource/askAboutCorpus/askAboutScope chain
     claim_verify after every R1-grounded answer. */
  claimVerifyEnabled: boolean;
  /* ADR-CR9: on-by-default kill switch for the general_reference fallback.
     When on, a chat turn whose corpus pre-fetch returned zero passages also
     runs general_reference and attaches an ungrounded, clearly-fenced answer.
     Flip off for an instant runtime disable without a deploy or git revert. */
  generalReferenceFallbackEnabled: boolean;
  /* #1 capture loop: on-by-default toggle for the "Save to review" action
     under each answered chat turn. When on, the learning vertical mounts a
     capture button (via chatActionRegistry) that turns a Q&A into
     spaced-repetition cards. Flip off to hide the affordance without a deploy;
     the substrate render site stays unaware of it either way. */
  chatCaptureEnabled: boolean;
  /* DD-2-4 (DD-BACKLOG.md, ADR-DD9). Operator decision 2026-10-24: the
     decide stage is ON for every browser; grounded chat turns always attach
     structured `grounding` to chat.send, and the system decides per turn
     (intent / sufficiency / pasted material) what, if anything, to change.
     The global switch is server-side (`decide.enabled` in goclaw.json5, hot-
     reloaded). This flag is only a per-browser emergency opt-out; it replaces
     the old opt-in `decideStageEnabled`, whose stored `false` values are
     deliberately ignored. true = chat.send byte-identical to before DD-2. */
  decideStageDisabled: boolean;
  /* DD-2-6 kill switches (I-DD10). Default on; they only matter while the
     decide stage runs (see decideStageDisabled) and the agent enables decide. Both decisions are
     uncalibrated, so each can only ADD a trigger to today's rule (ADR-DD7). */
  troubleshootingDecideEnabled: boolean;
  sufficiencyDecideEnabled: boolean;
  /* DD-2-8: skip claim_verify on chit-chat (intent = other) -- verifying a
     greeting against passages only produces "unsupported" noise. */
  chitChatSkipClaimVerifyEnabled: boolean;
  /* Q-7 (DD-SPEC, decided 2026-10-18 = A''): on turns the intent decision
     calls `diagnose`, claim_verify also checks the answer against the
     learner's own message (their pasted file/output), so a correct diagnosis
     of what they pasted is not flagged "unsupported". */
  verifyAgainstLearnerMessageEnabled: boolean;
  /* Card agreement check (eval/runs/relevance-probe/CARDS-REPORT.md): on a turn that retrieved passages, a decide
     readout labels a knowledge card that recommends different steps from the main answer. Add-only (ADR-DD7): every
     card is still shown. false = no check, no label. */
  cardAgreementCheckEnabled: boolean;
  /* Declared decisions (media-worker/decisions/*.json): act on a decide zone when an imported policy gives one.
     Without an imported policy nothing happens either way. false = never ask (one decide call fewer per turn). */
  declaredDecisionsEnabled: boolean;
  /* ADR-RS2: a note whose whole source fits the budget is sent whole; off = top-8 only. */
  wholeSourceContextEnabled: boolean;
  /* Day 48 sim (eval/runs/sim-day48-gateway): a whole-source note turn that is only pasted output, with no
     request in the learner's words, got a recap of the video. On = such a turn gets an explicit ask appended
     in the whole-source prompt only (retrieval and decide keep the learner's text). Default off until gated. */
  pasteOnlyAskEnabled: boolean;
}
