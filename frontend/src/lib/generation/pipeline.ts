/* Note-creation pipeline: ingest -> (transcribe) -> notes -> title -> persist.
   Emits Job progress and records per-file success/fail (Turbo silently drops
   files 3-5 of a multi-upload; we show every file's status explicitly). Jobs are
   persisted so a crash mid-generation is recoverable on relaunch. */

import type { Engine } from "../engine/types";
import { EngineError } from "../engine/types";
import type { Repo } from "../db";
import type { Flashcard, Job, JobFile, Note, SourceKind } from "../types";
import { uuid, now } from "../ids";
import { ingest, type IngestInput } from "../ingest";
import { generateFlashcards, generateNoteBody, generateTitle } from "./index";
import { ingestCkoSource, ingestCkoUpload } from "../cko/ingest";
import type { CkoJob } from "../cko/client";
import { ckoGetSource, ckoRunCapability, ckoPollCapabilityRun, sourceStampFrom } from "../cko/client";
import { markdownToBlocks } from "../markdown";
import { stampGeneratedBlocks } from "./identity";
import { embedFramesAndProvenance } from "../cko/embedFrames";
import { ckoStageToJobStage, ckoStateToJobStatus } from "../cko/job";

export type ProgressCb = (job: Job) => void;

export interface CreateNoteOptions {
  repo: Repo;
  engine: Engine;
  inputs: IngestInput[];
  language?: string;
  /* Also auto-generate flashcards after the note (default false; the UI
     generates those lazily when their tab is opened). */
  onProgress?: ProgressCb;
  signal?: AbortSignal;
}

function primaryKind(inputs: IngestInput[]): SourceKind {
  return inputs[0]?.kind ?? "text";
}

export async function createNoteFromSources(
  opts: CreateNoteOptions,
): Promise<string> {
  const { repo, engine, inputs, language = "English", onProgress } = opts;

  let job: Job = {
    id: uuid(),
    label:
      inputs.length > 1
        ? `${inputs.length} sources`
        : inputs[0]?.filename || inputs[0]?.url || "New note",
    stage: "ingest",
    status: "running",
    progress: 0,
    message: "Reading sources…",
    files: inputs.map<JobFile>((i) => ({
      name: i.filename || i.url || i.kind,
      status: "queued",
    })),
    createdAt: now(),
    updatedAt: now(),
  };

  // A fresh object each call, not a mutate-in-place -- onProgress commonly
  // feeds a React setState, and setState bails out on a same-reference
  // update (Object.is), so mutating `job` in place would silently freeze
  // every intermediate render (files' own entries are still mutated in
  // place elsewhere below; only the top-level identity needs to change for
  // React to notice).
  const emit = async (patch: Partial<Job>) => {
    job = { ...job, ...patch, updatedAt: now() };
    await repo.putJob(job);
    onProgress?.(job);
  };
  await emit({});

  // A "youtube"/"url"/"pdf" input is a CKO source (P2-2, NITRO-CKO-
  // BACKLOG.md; "url" added IV2-2-4, "pdf" added IV2-3-3,
  // INGESTION-V2-SPEC.md): all three go through media-worker's real ingest
  // job, not the client-side scrape ingest/ paths use. media-worker itself
  // decides source_type (explicit below) and whether pdf_born ingestion is
  // actually enabled (INGEST_PDF_BORN) -- no frontend-side flag gates this,
  // per this codebase's own "no VITE_-prefixed config" policy
  // (lib/cko/config.ts) and its "failures are surfaced, never silently
  // routed around" convention: if the deployment hasn't opted in, the
  // ingest fails with a clear, actionable error rather than silently
  // falling back to the browser-only extraction path (ADR-16 reverses
  // ADR-8's "PDF stays non-CKO" stance now that the server-side path
  // exists; INGESTION-V2-SPEC.md §7.4 keeps lib/ingest/pdf.ts around only
  // as a fallback the default UI path no longer calls). Every other kind
  // is a non-CKO upload path (ADR-8) and keeps its exact existing behavior
  // below, untouched -- notably "docx", which stays on the old path here
  // even though media-worker's pdf_born extractor now also handles DOCX,
  // since IV2-3-3's own UI scope (and V-16's acceptance test) is PDF only.
  const ckoIndices = inputs.reduce<number[]>((acc, inp, i) => {
    if (inp.kind === "youtube" || inp.kind === "url" || inp.kind === "pdf") acc.push(i);
    return acc;
  }, []);
  const otherIndices = inputs
    .map((_, i) => i)
    .filter((i) => !ckoIndices.includes(i));

  const texts: string[] = [];
  const metas: Record<string, string | number | undefined>[] = [];
  let anyOk = false;
  const ckoNotes: Note[] = [];

  // 1a. Non-CKO sources: ingest + transcribe, tracking per-file status.
  for (const i of otherIndices) {
    const file = job.files![i];
    file.status = "running";
    await emit({
      stage: "ingest",
      message: `Processing ${file.name}…`,
      progress: (i + 0.2) / (inputs.length + 1),
    });
    try {
      const res = await ingest(inputs[i]);
      let text = res.text;
      if (res.needsTranscription && res.audio) {
        if (engine.mode === "cloud" && res.audio.size > 24 * 1024 * 1024) {
          throw new Error(
            "This audio is over 24 MB — larger than the cloud transcription limit. " +
              "Use local transcription, or split it into shorter clips.",
          );
        }
        file.status = "running";
        await emit({ stage: "transcribe", message: `Transcribing ${file.name}…` });
        const tr = await engine.transcribe(res.audio, opts.signal);
        text = tr.text;
      }
      if (!text.trim() && inputs[i].kind !== "blank") {
        throw new Error("No readable content found.");
      }
      texts.push(text);
      if (res.meta) metas.push(res.meta);
      file.status = "done";
      anyOk = true;
    } catch (err) {
      file.status = "error";
      file.error =
        err instanceof EngineError || err instanceof Error
          ? err.message
          : "Failed to process.";
    }
    await emit({ progress: (i + 1) / (inputs.length + 1) });
  }

  // 1b. CKO sources: submitted concurrently (AC-28) — these are real async
  // jobs on the server (ADR-2), so submitting them one at a time would
  // misrepresent the concurrency the server already provides. Each source
  // becomes its own note (I-NC6/I-NC7 assume exactly one source_id per
  // artifact — merging distinct videos into one note doesn't fit that
  // model), created directly here rather than folded into `texts`.
  if (ckoIndices.length > 0) {
    await emit({ stage: "ingest", message: "Ingesting from the knowledge source…" });
    await Promise.all(
      ckoIndices.map(async (i) => {
        const file = job.files![i];
        file.status = "running";
        await emit({});
        try {
          const onCkoJob = (ckoJob: CkoJob) => {
            // Only reflect in-flight states here — the terminal state is
            // set below, after the Note this job produced actually exists.
            const st = ckoStateToJobStatus(ckoJob.state);
            if (st === "queued" || st === "running") {
              file.status = st;
              void emit({ stage: ckoStageToJobStage(ckoJob.stage) });
            }
          };
          // IV2-3-3: "pdf" uploads a File through ingestCkoUpload; "youtube"
          // and "url" ingest by URL through ingestCkoSource exactly as
          // before. IV2-2-4: source_type is explicit for "url" so
          // media-worker doesn't have to infer from the URL shape;
          // "youtube" keeps its own explicit value (byte-identical to the
          // pre-IV2-2-4 default).
          const result =
            inputs[i].kind === "pdf"
              ? await ingestCkoUpload(
                  inputs[i].file!,
                  inputs[i].filename ?? "upload.pdf",
                  onCkoJob,
                  opts.signal,
                )
              : await ingestCkoSource(
                  inputs[i].url ?? "",
                  onCkoJob,
                  opts.signal,
                  inputs[i].kind === "youtube" ? "youtube_video" : "article",
                );

          // P2-3: the note body is grounded fresh on the digest, not on any
          // cached text (I-NC7). A failure here (source gone, no windowed
          // digest) is an explicit error, same as an ingest failure — no
          // Note is persisted, no silent fallback (I-NC8).
          await emit({ stage: "notes", message: "Writing your notes…" });
          // P3-2b (I-NC20): the stamp is read BEFORE the digest this note is
          // generated from, not after. If the source changes mid-generation,
          // a stamp taken first is older than the note, so P3-4's sweep flags
          // it stale and the user regenerates -- the harmless direction. A
          // stamp taken afterwards would assert the note reflects a version of
          // the source it was never shown, and the note would look current
          // forever. Non-fatal: a stamp we couldn't read is recorded as
          // absent ("unknown"), never fabricated from a later read.
          const stamp = await ckoGetSource(result.sourceId)
            .then(sourceStampFrom)
            .catch(() => undefined);
          const { run_id } = await ckoRunCapability("generate_notes", result.sourceId, { trial: true });
          const capRun = await ckoPollCapabilityRun(run_id, opts.signal);
          if (capRun.state === "failed" || capRun.state === "cancelled") {
            throw new Error(capRun.error ?? "Note generation capability failed.");
          }
          const capOutput = capRun.output as { markdown: string } | null;
          if (!capOutput?.markdown) throw new Error("No markdown in capability output.");
          let blocks = markdownToBlocks(capOutput.markdown);
          // P2-5: frames + provenance are enrichment layered on top of an
          // already-valid note body -- unlike the grounding step above, a
          // failure here (e.g. the digest becomes unavailable between the
          // two calls) degrades to "no frames" rather than failing the note.
          try {
            blocks = await embedFramesAndProvenance(result.sourceId, blocks);
          } catch {
            /* keep the plain generated blocks */
          }
          // P3-2b (I-NC18/I-NC19): stamped after enrichment, since stableKey's
          // verbatim branch reads the provenance enrichment attaches -- but
          // OUTSIDE the try, so a digest outage cannot leave blocks unstamped.
          // Unstamped means genHash-absent, and I-NC18 reads that as
          // user-authored and exempts the block from regeneration forever.
          blocks = stampGeneratedBlocks(blocks);

          const note: Note = {
            id: uuid(),
            title: result.title,
            // IV2-2-4: reflects the actual input kind ("youtube" or "url"),
            // not a hardcoded literal -- was always "youtube" pre-IV2-2-4
            // since that was the only CKO-eligible kind.
            sourceKind: inputs[i].kind,
            sourceText: "", // I-NC7: no cached source text for a CKO-backed note
            sourceId: result.sourceId,
            sourceMeta: { url: inputs[i].url, visualStatus: result.visualStatus },
            blocks,
            createdAt: now(),
            updatedAt: now(),
            lastOpenedAt: now(),
            ...stamp,
          };
          await repo.putNote(note);
          ckoNotes.push(note);
          file.status = "done";
          // P1-4/AC-4: accepted, but not silently treated as a clean ingest.
          if (result.degraded) {
            file.degraded = true;
            file.degradedReason =
              result.visualStatus === "unknown"
                ? "Visual coverage unknown for this source."
                : "No usable visual coverage was found for this source.";
          }
          anyOk = true;
        } catch (err) {
          file.status = "error";
          file.error = err instanceof Error ? err.message : "Ingestion failed.";
        }
        await emit({});
      }),
    );
  }

  if (!anyOk) {
    await emit({
      status: "error",
      message: "None of the sources could be read.",
      error: job.files?.find((f) => f.error)?.error,
    });
    throw new EngineError(job.error || "Ingestion failed.", "unknown");
  }

  // 2/3/4. Non-CKO sources merge into one generated note, exactly as before
  // (ADR-8) — only entered when at least one non-CKO source produced text.
  let mergedNote: Note | undefined;
  if (texts.length > 0) {
    const combined = texts.join("\n\n---\n\n");
    const otherKind = primaryKind(otherIndices.map((i) => inputs[i]));
    const isBlank = otherKind === "blank" && !combined.trim();
    let blocks: Note["blocks"] = [];
    if (!isBlank) {
      await emit({ stage: "notes", message: "Writing your notes…", progress: 0.75 });
      blocks = await generateNoteBody(engine, combined, language);
      // P3-2b: a non-CKO note gets genHash/stableKey too. It has no sourceId
      // so it is never stale and never regenerated from a source (P3-4's
      // do-not-modify) -- but I-NC18's "absence means user-authored" is a
      // property of the block, not of the note's origin, and a blank library
      // note the user typed must stay distinguishable from a generated one.
      blocks = stampGeneratedBlocks(blocks);
    }

    await emit({ stage: "title", message: "Naming the note…", progress: 0.92 });
    let title = "Untitled Document";
    if (!isBlank) {
      try {
        title = await generateTitle(engine, combined);
      } catch {
        /* keep default title */
      }
    }

    mergedNote = {
      id: uuid(),
      title,
      sourceKind: otherKind,
      sourceText: combined,
      sourceMeta: metas[0],
      blocks,
      createdAt: now(),
      updatedAt: now(),
      lastOpenedAt: now(),
    };
    await repo.putNote(mergedNote);
  }

  // anyOk guarantees at least one of ckoNotes/mergedNote exists.
  const primaryNoteId = (ckoNotes[0] ?? mergedNote)!.id;
  await emit({
    noteId: primaryNoteId,
    stage: "notes",
    status: "done",
    progress: 1,
    message: "Done",
  });
  return primaryNoteId;
}

export interface GenerateFlashcardsJobOptions {
  repo: Repo;
  engine: Engine;
  note: Note;
  onProgress?: ProgressCb;
  signal?: AbortSignal;
}

/* Flashcard generation as a job (P2-6, NITRO-CKO-BACKLOG.md; ADR-2 as amended,
   AC-32/F-38). Unlike note creation above, this call previously had no Job at
   all: two sequential model round trips (88-267 s, F-38's measurement) awaited
   directly by the UI, with no persisted state, no observable progress and no
   way to cancel. Reuses the same Job type/store/JobStage ("flashcards", already
   reserved in types.ts) rather than inventing a second progress model --
   reconcileJobs below already recovers a job of any stage left "running" after
   a crash, so that half of ADR-2 needed no change. No percent: like
   createNoteFromSources's "notes" stage, the two round trips inside
   generateFlashcards() aren't independently observable, and a fabricated bar
   would misrepresent progress it doesn't have (see JobOverlay's own reasoning
   in Dashboard.tsx). */
export async function generateFlashcardsJob(
  opts: GenerateFlashcardsJobOptions,
): Promise<Flashcard[]> {
  const { repo, engine, note, onProgress, signal } = opts;

  let job: Job = {
    id: uuid(),
    noteId: note.id,
    label: note.title,
    stage: "flashcards",
    status: "running",
    progress: 0,
    message: "Generating flashcards…",
    createdAt: now(),
    updatedAt: now(),
  };
  // See createNoteFromSources's emit above: a fresh object each call, not a
  // mutate-in-place, or a React onProgress consumer's setState bails out on
  // the unchanged reference and every intermediate render freezes.
  const emit = async (patch: Partial<Job>) => {
    job = { ...job, ...patch, updatedAt: now() };
    await repo.putJob(job);
    onProgress?.(job);
  };
  await emit({});

  try {
    const cards = await generateFlashcards(engine, note, signal);
    await emit({ message: "Saving flashcards…" });
    await repo.putCards(cards);
    await emit({ status: "done", progress: 1, message: "Done" });
    return cards;
  } catch (err) {
    // signal.aborted, not the error's shape, is the source of truth for
    // "was this cancelled" -- an aborted fetch surfaces as a native
    // AbortError, but one aborted during resilient.ts's backoff sleep
    // surfaces as EngineError("Cancelled", "network") instead (see
    // openai.ts/anthropic.ts/openrouter.ts/local.ts's shared comment on this).
    const cancelled = signal?.aborted ?? false;
    await emit({
      status: "error",
      message: cancelled ? "Cancelled" : "Flashcard generation failed.",
      error: cancelled
        ? "Cancelled"
        : err instanceof EngineError || err instanceof Error
          ? err.message
          : "Flashcard generation failed.",
    });
    throw err;
  }
}

/* On relaunch, mark any jobs left "running" as errored so the UI doesn't show a
   phantom spinner. (Real resumption would re-enqueue; we surface the failure.) */
export async function reconcileJobs(repo: Repo): Promise<void> {
  const active = await repo.activeJobs();
  for (const j of active) {
    j.status = "error";
    j.message = "Interrupted — please retry.";
    j.updatedAt = now();
    await repo.putJob(j);
  }
}
