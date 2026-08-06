/* Note-creation pipeline: ingest -> (transcribe) -> notes -> title -> persist.
   Emits Job progress and records per-file success/fail (Turbo silently drops
   files 3-5 of a multi-upload; we show every file's status explicitly). Jobs are
   persisted so a crash mid-generation is recoverable on relaunch. */

import type { Engine } from "../engine/types";
import { EngineError } from "../engine/types";
import type { Repo } from "../db";
import type { Job, JobFile, Note, SourceKind } from "../types";
import { uuid, now } from "../ids";
import { ingest, type IngestInput } from "../ingest";
import { generateNoteBody, generateTitle } from "./index";
import { ingestCkoSource } from "../cko/ingest";
import { ckoDigestContent } from "../cko/content";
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

  const job: Job = {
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

  const emit = async (patch: Partial<Job>) => {
    Object.assign(job, patch, { updatedAt: now() });
    await repo.putJob(job);
    onProgress?.(job);
  };
  await emit({});

  // A "youtube" input is a CKO source (P2-2, NITRO-CKO-BACKLOG.md): it goes
  // through media-worker's real ingest job, not the client-side scrape
  // ingest/ paths use. Every other kind is a non-CKO upload path (ADR-8) and
  // keeps its exact existing behavior below, untouched.
  const ckoIndices = inputs.reduce<number[]>((acc, inp, i) => {
    if (inp.kind === "youtube") acc.push(i);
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
          const result = await ingestCkoSource(
            inputs[i].url ?? "",
            (ckoJob) => {
              // Only reflect in-flight states here — the terminal state is
              // set below, after the Note this job produced actually exists.
              const st = ckoStateToJobStatus(ckoJob.state);
              if (st === "queued" || st === "running") {
                file.status = st;
                void emit({ stage: ckoStageToJobStage(ckoJob.stage) });
              }
            },
            opts.signal,
          );

          // P2-3: the note body is grounded fresh on the digest, not on any
          // cached text (I-NC7). A failure here (source gone, no windowed
          // digest) is an explicit error, same as an ingest failure — no
          // Note is persisted, no silent fallback (I-NC8).
          await emit({ stage: "notes", message: "Writing your notes…" });
          const content = await ckoDigestContent(result.sourceId);
          let blocks = await generateNoteBody(engine, content, language);
          // P2-5: frames + provenance are enrichment layered on top of an
          // already-valid note body -- unlike the grounding step above, a
          // failure here (e.g. the digest becomes unavailable between the
          // two calls) degrades to "no frames" rather than failing the note.
          try {
            blocks = await embedFramesAndProvenance(result.sourceId, blocks);
          } catch {
            /* keep the plain generated blocks */
          }

          const note: Note = {
            id: uuid(),
            title: result.title,
            sourceKind: "youtube",
            sourceText: "", // I-NC7: no cached source text for a CKO-backed note
            sourceId: result.sourceId,
            sourceMeta: { url: inputs[i].url, visualStatus: result.visualStatus },
            blocks,
            createdAt: now(),
            updatedAt: now(),
            lastOpenedAt: now(),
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
