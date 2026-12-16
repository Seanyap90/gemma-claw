/* Shared chat UI, extracted from Assistant.tsx (P6-2's note-scoped chat)
   when LibraryChat.tsx (corpus-scoped chat) needed the identical bubble/
   input widgets rather than a second copy. Purely presentational -- neither
   component knows about goclaw, Repo, or persistence. */

import { useRef, useState } from "react";
import { ArrowUp, ChevronDown, ChevronRight, Lightbulb, Paperclip, ShieldCheck, ShieldAlert, X } from "lucide-react";
import { renderMarkdown } from "../../lib/markdown";
import CitedMarkdown from "./CitedMarkdown";
import CitedSource from "./CitedSource";
import { ingest } from "../../lib/ingest";
import type { CapabilityProposal, CapabilityGap } from "../../lib/chat/noteChat";
import type { AnnotatedAnswer, GeneralReference, SynthesizedAnswer } from "../../lib/types";

export interface Attachment {
  name: string;
  text: string;
}

/* Route a picked file to the right ingest extractor. Chat context is
   text-only, so audio/images aren't accepted here. */
export async function fileToAttachment(file: File): Promise<Attachment> {
  const ext = file.name.toLowerCase().split(".").pop() ?? "";
  if (ext === "pdf") {
    return { name: file.name, text: (await ingest({ kind: "pdf", file, filename: file.name })).text };
  }
  if (ext === "docx") {
    return { name: file.name, text: (await ingest({ kind: "docx", file, filename: file.name })).text };
  }
  if (["txt", "md", "markdown", "text"].includes(ext) || file.type.startsWith("text/")) {
    return { name: file.name, text: await file.text() };
  }
  throw new Error(`Can't read "${file.name}". Attach a PDF, DOCX, TXT, or Markdown file.`);
}

export function Bubble({ turn }: { turn: { role: "user" | "assistant"; content: string } }) {
  if (turn.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-2xl bg-accent px-4 py-2.5 text-sm break-words whitespace-pre-wrap text-white">
          {turn.content}
        </div>
      </div>
    );
  }
  return (
    <CitedMarkdown md={turn.content} className="prose-nitro max-w-none text-sm leading-relaxed break-words text-ink" />
  );
}

/* P7-2 (NITRO-CKO-BACKLOG.md; ADR-11): renders a pending capability
   proposal with explicit confirm/deny actions. Nothing about this component
   can execute the capability itself -- it only calls the `onConfirm`/
   `onDeny` callbacks the caller supplies, which are expected to go through
   GoclawClient.chatConfirm (the only code path that can, per that method's
   own doc comment). `resolved` disables both buttons once a decision has
   been sent, so a slow response can't be double-clicked into two calls
   against a proposal the server already treats as single-use. */
export function CapabilityProposalCard({
  proposal,
  onConfirm,
  onDeny,
  resolved,
  resolution,
}: {
  proposal: CapabilityProposal;
  onConfirm: () => void;
  onDeny: () => void;
  resolved: boolean;
  resolution?: "confirmed" | "denied" | "failed";
}) {
  return (
    <div className="max-w-[85%] rounded-2xl border border-edge bg-accent-softer px-4 py-3 text-sm">
      <p className="font-semibold text-ink">Proposed action: {proposal.name}</p>
      <p className="mt-1 break-words text-xs text-ink-dim">
        {JSON.stringify(proposal.arguments)}
      </p>
      {resolved ? (
        <p className="mt-2 text-xs font-semibold text-ink-dim">
          {resolution === "confirmed" && "Confirmed — running."}
          {resolution === "denied" && "Declined — this did not run."}
          {resolution === "failed" && "Couldn't reach the capability service."}
        </p>
      ) : (
        <div className="mt-2 flex gap-2">
          <button
            onClick={onConfirm}
            className="rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white hover:opacity-90"
          >
            Confirm
          </button>
          <button
            onClick={onDeny}
            className="rounded-lg border border-edge px-3 py-1.5 text-xs font-semibold text-ink-dim hover:text-ink"
          >
            Deny
          </button>
        </div>
      )}
    </div>
  );
}

/* C-4 (AC-9/AC-10, CR-BACKLOG.md): claim_verify's output, rendered below the
 *  answer it verified. All claims grounded/inference_marked -> a subtle
 *  "Claims verified" line. Any unsupported claim -> a collapsible section
 *  naming them, defaulting to collapsed so a normal answer isn't buried
 *  under warnings. Absent entirely (degraded/toggle off/no passages) means
 *  the caller never renders this component at all -- there is no "checking…"
 *  state, since claim_verify has already resolved by the time NoteChatResult
 *  reaches the caller. */
export function ClaimVerificationCard({ result }: { result: AnnotatedAnswer }) {
  const [expanded, setExpanded] = useState(false);
  const unsupported = result.claims.filter((c) => c.classification === "unsupported");

  if (unsupported.length === 0) {
    return (
      <div className="flex items-center gap-1.5 px-1 text-xs font-semibold text-emerald-600">
        <ShieldCheck className="size-3.5" />
        Claims verified
      </div>
    );
  }

  return (
    <div className="max-w-[85%] rounded-xl border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs">
      <button
        onClick={() => setExpanded((e) => !e)}
        className="flex w-full items-center gap-1.5 text-left font-semibold text-amber-700"
      >
        <ShieldAlert className="size-3.5 shrink-0" />
        Claim verification — {unsupported.length} unsupported
        {expanded ? (
          <ChevronDown className="ml-auto size-3.5 shrink-0" />
        ) : (
          <ChevronRight className="ml-auto size-3.5 shrink-0" />
        )}
      </button>
      {expanded && (
        <ul className="mt-2 space-y-1.5 text-ink-dim">
          {(result.warnings.length > 0 ? result.warnings : unsupported.map((c) => c.text)).map(
            (w, i) => (
              <li key={i} className="break-words">
                • {w}
              </li>
            ),
          )}
        </ul>
      )}
    </div>
  );
}

/* ADR-CR9: general_reference's ungrounded fallback answer, rendered ONLY when
 *  the corpus returned nothing for the question. Deliberately distinct chrome
 *  from a grounded answer -- an amber-fenced card that can never be mistaken
 *  for the "Claims verified" grounded-answer UI. The recollection (the GenRead
 *  verbalization) is shown collapsed so a wrong answer is auditable, and a
 *  low-confidence run is called out explicitly rather than read as fact. */
export function GeneralReferenceCard({ result }: { result: GeneralReference }) {
  const [showRecall, setShowRecall] = useState(false);
  const lowConfidence = result.confidence === "low";
  return (
    <div className="max-w-[85%] rounded-xl border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-sm">
      {result.differs && (
        <p className="mb-1.5 text-xs font-semibold text-amber-700">
          A second answer that differs from the one above — check which fits before using either.
        </p>
      )}
      <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-700">
        <Lightbulb className="size-3.5 shrink-0" />
        General knowledge — not from your notes
      </div>
      <div
        className="prose-nitro mt-1.5 max-w-none text-sm leading-relaxed text-ink"
        dangerouslySetInnerHTML={{ __html: renderMarkdown(result.answer ?? "") }}
      />
      {lowConfidence && (
        <p className="mt-1.5 text-xs font-medium text-amber-700">
          Low confidence — verify this independently before relying on it.
        </p>
      )}
      <button
        onClick={() => setShowRecall((s) => !s)}
        className="mt-1.5 flex items-center gap-1 text-xs text-ink-faint hover:text-ink-dim"
      >
        {showRecall ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        What this is based on
      </button>
      {showRecall && (
        <p className="mt-1 break-words text-xs text-ink-dim">{result.recollection}</p>
      )}
      <p className="mt-1.5 text-[11px] text-ink-faint">
        This may be outdated or wrong. It is not grounded in your ingested sources.
      </p>
    </div>
  );
}

/* ADR-CR9: synthesize_with_knowledge's blended answer for a troubleshooting/
 *  how-to turn. The grounded half (from_notes, cited) and the fenced general
 *  half (from_general_knowledge) are rendered as visually distinct regions so
 *  the trust boundary is obvious at a glance -- structure carries what the
 *  "Claims verified" badge carries for a plain grounded answer. */
export function SynthesizedAnswerCard({ result }: { result: SynthesizedAnswer }) {
  const lowConfidence = result.confidence === "low";
  const notes = result.from_notes ?? [];
  return (
    <div className="max-w-[85%] space-y-2.5 rounded-xl border border-edge bg-card/40 px-3 py-2.5 text-sm">
      {result.differs && (
        <p className="mb-1.5 text-xs font-semibold text-amber-700">
          A second answer that differs from the one above — check which fits before using either.
        </p>
      )}
      {notes.length > 0 && (
        <div>
          <div className="flex items-center gap-1.5 text-xs font-semibold text-emerald-600">
            <ShieldCheck className="size-3.5 shrink-0" />
            From your notes
          </div>
          <ul className="mt-1 space-y-1 text-ink-dim">
            {notes.map((n, i) => (
              <li key={i} className="break-words">
                • {n.point} {n.source && <CitedSource source={n.source} />}
              </li>
            ))}
          </ul>
        </div>
      )}
      {result.from_general_knowledge && (
        <div>
          <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-700">
            <Lightbulb className="size-3.5 shrink-0" />
            General knowledge — not from your notes
          </div>
          <p className="mt-1 break-words text-ink-dim">{result.from_general_knowledge}</p>
        </div>
      )}
      <div>
        <div className="text-xs font-semibold text-ink">Recommendation</div>
        <div
          className="prose-nitro mt-1 max-w-none leading-relaxed text-ink"
          dangerouslySetInnerHTML={{ __html: renderMarkdown(result.recommendation ?? "") }}
        />
      </div>
      {lowConfidence && (
        <p className="text-xs font-medium text-amber-700">
          Low confidence — verify the general-knowledge parts independently.
        </p>
      )}
    </div>
  );
}

/* F-1/F-3 (CR-SPEC §11, ADR-CR8, I-CR12): rendered when the model detected
 *  a capability-shaped request that has no matching registered capability.
 *  Marks the accompanying answer as a preview, not a saved capability. */
export function CapabilityGapCard({ gap }: { gap: CapabilityGap }) {
  return (
    <div className="max-w-[85%] rounded-xl border border-sky-500/30 bg-sky-500/5 px-3 py-2 text-xs">
      <div className="flex items-center gap-1.5 font-semibold text-sky-700">
        <Lightbulb className="size-3.5 shrink-0" />
        Preview — not a saved capability
      </div>
      {gap.description && (
        <p className="mt-1 break-words text-ink-dim">
          Requested: {gap.description}
        </p>
      )}
      <p className="mt-1 text-ink-dim">
        This request has been captured. It may become a repeatable capability through the development process.
      </p>
    </div>
  );
}

export function ChatInput({
  onSend,
  busy,
  placeholder = "Type a question here or type '@' to reference documents...",
}: {
  onSend: (q: string, attachments: Attachment[]) => void;
  busy: boolean;
  placeholder?: string;
}) {
  const [value, setValue] = useState("");
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [attachError, setAttachError] = useState<string | null>(null);
  const [attaching, setAttaching] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  function submit() {
    if ((!value.trim() && attachments.length === 0) || busy) return;
    if (!value.trim()) return; // need a question alongside any attachments
    onSend(value, attachments);
    setValue("");
    setAttachments([]);
    setAttachError(null);
  }

  async function onPickFiles(files: FileList | null) {
    if (!files?.length) return;
    setAttachError(null);
    setAttaching(true);
    try {
      const added: Attachment[] = [];
      for (const file of Array.from(files)) {
        try {
          added.push(await fileToAttachment(file));
        } catch (e) {
          setAttachError(e instanceof Error ? e.message : `Couldn't read ${file.name}.`);
        }
      }
      if (added.length) setAttachments((a) => [...a, ...added]);
    } finally {
      setAttaching(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  return (
    <div className="rounded-2xl border border-edge bg-card p-3 shadow-soft">
      {(attachments.length > 0 || attachError) && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {attachments.map((a, i) => (
            <span
              key={i}
              className="flex items-center gap-1 rounded-lg bg-accent-softer px-2 py-1 text-xs text-ink-dim"
            >
              <Paperclip className="size-3" />
              <span className="max-w-[160px] truncate">{a.name}</span>
              <button
                onClick={() => setAttachments((list) => list.filter((_, j) => j !== i))}
                className="hover:text-ink"
                aria-label={`Remove ${a.name}`}
              >
                <X className="size-3" />
              </button>
            </span>
          ))}
          {attachError && <span className="text-xs text-danger-ink">{attachError}</span>}
        </div>
      )}
      <textarea
        data-testid="chat-input-textbox"
        rows={1}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submit();
          }
        }}
        placeholder={placeholder}
        className="w-full resize-none bg-transparent px-1 py-1 text-sm outline-none placeholder:text-ink-faint"
      />
      <input
        ref={fileRef}
        type="file"
        accept=".pdf,.docx,.txt,.md,.markdown,text/*"
        multiple
        hidden
        onChange={(e) => void onPickFiles(e.target.files)}
      />
      <div className="mt-2 flex items-center justify-between">
        <button
          onClick={() => fileRef.current?.click()}
          disabled={attaching}
          className="p-1.5 text-accent hover:opacity-80 disabled:opacity-50"
          aria-label="Attach a document"
          title="Attach a PDF, DOCX, TXT, or Markdown file"
        >
          <Paperclip className="size-4.5" />
        </button>
        <div className="flex items-center gap-2">
          <button
            onClick={submit}
            disabled={busy}
            className="rounded-xl bg-accent-softer p-2 text-ink-dim hover:text-ink disabled:opacity-50"
            aria-label="Send"
          >
            <ArrowUp className="size-4" />
          </button>
        </div>
      </div>
    </div>
  );
}
