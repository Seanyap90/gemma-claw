/* Generation tasks. Each takes an Engine (cloud or local — identical interface)
   and returns domain objects. Persistence is the caller's job. */

import type { Engine, ChatMessage, TokenHandler } from "../engine/types";
import type {
  Block,
  ChatTurn,
  Flashcard,
  Note,
  Podcast,
  QuizQuestion,
  QuizType,
} from "../types";
import { uuid, now } from "../ids";
import { markdownToBlocks, plainText } from "../markdown";
import { newCardState } from "../study/fsrs";
import { capTokens } from "./chunk";
import { generateNoteMarkdown } from "./noteMarkdown";
import {
  chatSystem,
  flashcardsSchema,
  flashcardsSystem,
  podcastSchema,
  podcastSystem,
  quizSchema,
  quizSystem,
  titleSystem,
  titleUser,
  topicsSchema,
  topicsSystem,
} from "../prompts";

/* Token budget for study-tool grounding (cards/quiz/chat/podcast). Note-body
   budgets live with the map-reduce in ./noteMarkdown. */
const STUDY_TOKENS = 8000; // grounding cap for cards/quiz/chat/podcast

/* Study tools are generated from the *notes* (like Turbo), which are far smaller
   than a raw transcript; fall back to raw source only for a note with no body. */
export function studyContent(note: Note): string {
  const body = plainText(note.blocks);
  const base = body.trim() ? body : note.sourceText;
  return capTokens(base, STUDY_TOKENS);
}

/* The text used to ground generation: prefer the raw source; fall back to the
   note body (e.g. a blank note the user wrote by hand). */
export function contentFor(note: Note): string {
  return note.sourceText?.trim() ? note.sourceText : plainText(note.blocks);
}

function cleanTitle(raw: string): string {
  const line = raw.replace(/["""]/g, "").split("\n")[0].trim();
  const words = line.split(/\s+/).slice(0, 8).join(" ");
  return words.replace(/[.,:;]+$/, "") || "Untitled Document";
}

/* ---- Notes -------------------------------------------------------------- */

export async function generateNoteBody(
  engine: Engine,
  sourceText: string,
  language = "English",
  onToken?: TokenHandler,
): Promise<Block[]> {
  const md = await generateNoteMarkdown(engine, sourceText, language, onToken);
  return markdownToBlocks(md);
}

export async function generateTitle(
  engine: Engine,
  text: string,
): Promise<string> {
  const t = await engine.complete({
    system: titleSystem,
    messages: [{ role: "user", content: titleUser(text) }],
    tier: "fast",
    temperature: 0.3,
    maxTokens: 30,
  });
  return cleanTitle(t);
}

/* ---- Flashcards (two-phase: topics, then cards) ------------------------- */

export async function generateFlashcards(
  engine: Engine,
  note: Note,
): Promise<Flashcard[]> {
  const content = studyContent(note);
  const { topics } = await engine.structured<{ topics: string[] }>({
    system: topicsSystem,
    messages: [{ role: "user", content }],
    schema: topicsSchema as unknown as Record<string, unknown>,
    schemaName: "topics",
    tier: "fast",
  });
  const { cards } = await engine.structured<{
    cards: { front: string; back: string; topic: string }[];
  }>({
    system: flashcardsSystem(topics.length ? topics : ["General"]),
    messages: [{ role: "user", content }],
    schema: flashcardsSchema as unknown as Record<string, unknown>,
    schemaName: "flashcards",
    tier: "strong",
  });
  return cards.map((c) => ({
    id: uuid(),
    noteId: note.id,
    front: c.front,
    back: c.back,
    topic: c.topic || "General",
    ...newCardState(),
  }));
}

/* ---- Quiz --------------------------------------------------------------- */

export interface QuizOptions {
  count?: number;
  difficulty?: "basic" | "intermediate" | "exam";
  types?: QuizType[];
}

export async function generateQuiz(
  engine: Engine,
  note: Note,
  opts: QuizOptions = {},
): Promise<QuizQuestion[]> {
  const count = opts.count ?? 8;
  const difficulty = opts.difficulty ?? "intermediate";
  const types = opts.types ?? ["mcq", "true_false", "fill_blank"];
  const content = studyContent(note);
  const { questions } = await engine.structured<{
    questions: Omit<QuizQuestion, "id" | "noteId">[];
  }>({
    system: quizSystem({ count, difficulty, types }),
    messages: [{ role: "user", content }],
    schema: quizSchema as unknown as Record<string, unknown>,
    schemaName: "quiz",
    tier: "strong",
  });
  return questions.map((q) => ({ ...q, id: uuid(), noteId: note.id }));
}

/* ---- Chat --------------------------------------------------------------- */

export async function chatAnswer(
  engine: Engine,
  note: Note,
  history: ChatTurn[],
  question: string,
  onToken?: TokenHandler,
): Promise<string> {
  const messages: ChatMessage[] = [
    ...history.map((h) => ({ role: h.role, content: h.content })),
    { role: "user" as const, content: question },
  ];
  return engine.complete(
    {
      system: chatSystem(note.title, studyContent(note)),
      messages,
      tier: "strong",
      temperature: 0.3,
    },
    onToken,
  );
}

/* ---- Podcast ------------------------------------------------------------ */

export async function generatePodcastScript(
  engine: Engine,
  note: Note,
  length: "short" | "medium" | "long" = "short",
): Promise<Podcast> {
  const content = studyContent(note);
  const { lines } = await engine.structured<{
    lines: { speaker: "host" | "guest"; text: string; spoken: string }[];
  }>({
    system: podcastSystem(length),
    messages: [{ role: "user", content }],
    schema: podcastSchema as unknown as Record<string, unknown>,
    schemaName: "podcast",
    tier: "strong",
  });
  return { id: uuid(), noteId: note.id, length, script: lines, createdAt: now() };
}

export const DEFAULT_VOICES = { host: "alloy", guest: "nova" } as const;

/* Synthesize each line with its speaker's voice and concatenate to one clip.
   Throws EngineError (kind "unsupported"/"model_missing") if the active engine
   has no TTS — the UI surfaces that cleanly. */
export async function synthesizePodcastAudio(
  engine: Engine,
  podcast: Podcast,
  voices: { host: string; guest: string } = DEFAULT_VOICES,
  signal?: AbortSignal,
): Promise<Blob> {
  const parts: Blob[] = [];
  for (const line of podcast.script) {
    const blob = await engine.tts(line.spoken || line.text, {
      voice: voices[line.speaker],
      format: "mp3",
      signal,
    });
    parts.push(blob);
  }
  return new Blob(parts, { type: "audio/mpeg" });
}
