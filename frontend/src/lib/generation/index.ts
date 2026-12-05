/* Generation tasks. Each takes an Engine (cloud or local — identical interface)
   and returns domain objects. Persistence is the caller's job. */

import type { Engine, ChatMessage, TokenHandler } from "../engine/types";
import type { ChatTurn, Note } from "../types";
import { plainText } from "../markdown";
import { capTokens } from "./chunk";
import {
  chatSystem,
  titleSystem,
  titleUser,
} from "../prompts";

/* Token budget for chat grounding. Card-generation grounding lives with the
   vertical in lib/learning/generation.ts. */
const CHAT_TOKENS = 8000;

/* Chat grounds on the *notes* (like Turbo), which are far smaller than a raw
   transcript; fall back to raw source only for a note with no body. */
export function studyContent(note: Note): string {
  const body = plainText(note.blocks);
  const base = body.trim() ? body : note.sourceText;
  return capTokens(base, CHAT_TOKENS);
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

/* Note bodies are written ONLY by media-worker's generate_notes capability
   (pipeline.ts generateNotesMarkdown, regenerateNote.ts, cko/backfill.ts) --
   one generator for every kind of input since 2026-11-23. Its prompts live in
   media-worker/capabilities/prompts/note_*.md. */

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

/* Flashcard generation moved to lib/learning/generation.ts under
   FLASHCARDS-BACKEND-SEPARATION.md Phase 1-3. */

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
