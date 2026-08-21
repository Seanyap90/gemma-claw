/* Generation tasks. Each takes an Engine (cloud or local — identical interface)
   and returns domain objects. Persistence is the caller's job. */

import type { Engine, ChatMessage, TokenHandler } from "../engine/types";
import type { Block, ChatTurn, Flashcard, Note } from "../types";
import { uuid } from "../ids";
import { markdownToBlocks, plainText } from "../markdown";
import { newCardState } from "../study/fsrs";
import { capTokens } from "./chunk";
import { generateNoteMarkdown } from "./noteMarkdown";
import { stampGeneratedCards } from "./identity";
import {
  chatSystem,
  flashcardsSchema,
  flashcardsSystem,
  titleSystem,
  titleUser,
  topicsSchema,
  topicsSystem,
} from "../prompts";

/* Token budget for study-tool grounding (cards/chat). Note-body budgets live
   with the map-reduce in ./noteMarkdown. */
const STUDY_TOKENS = 8000; // grounding cap for cards/chat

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
  signal?: AbortSignal,
): Promise<Flashcard[]> {
  const content = studyContent(note);
  const { topics } = await engine.structured<{ topics: string[] }>({
    system: topicsSystem,
    messages: [{ role: "user", content }],
    schema: topicsSchema as unknown as Record<string, unknown>,
    schemaName: "topics",
    tier: "fast",
    signal,
  });
  const { cards } = await engine.structured<{
    cards: { front: string; back: string; topic: string }[];
  }>({
    system: flashcardsSystem(topics.length ? topics : ["General"]),
    messages: [{ role: "user", content }],
    schema: flashcardsSchema as unknown as Record<string, unknown>,
    schemaName: "flashcards",
    tier: "strong",
    signal,
  });
  // CR-SPEC A-6: this function is non-CKO-only after the migration. CKO-backed
  // flashcards flow through POST /capabilities/generate_flashcards/run, whose
  // deterministic provenance_for_cards stage handles server-side provenance.
  // Non-CKO notes have no source_id and no CKO chunks to match against, so
  // I-NC6's provenance triple stays absent (a valid absent state, I-NC6).
  return stampGeneratedCards(cards.map((c) => ({
    id: uuid(),
    noteId: note.id,
    front: c.front,
    back: c.back,
    topic: c.topic || "General",
    ...newCardState(),
  })));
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
