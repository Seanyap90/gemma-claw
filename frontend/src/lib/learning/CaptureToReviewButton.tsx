/* #1 capture loop (ADR-CR9 follow-on): turns an answered chat exchange into
   spaced-repetition cards, filed under the note the chat is scoped to so they
   join that note's existing FSRS deck alongside its topic. Cards are tagged
   `origin: "chat"` so regenerateNote's mergeCards never retires them (they
   carry no provenance key). Learning-vertical-owned; the chat surface only
   mounts it through chatActionRegistry and hands it text + a noteId -- it never
   imports anything card/FSRS-shaped (ADR-28 boundary intact). */

import { useState } from "react";
import { Check, Loader2, Sparkles } from "lucide-react";
import { useApp } from "../app";
import { getEnginePrefs } from "../prefs";
import type { ChatTurnActionProps } from "../chatActionRegistry";
import { generateFlashcardsFromText } from "./generation";

type State = "idle" | "saving" | "saved" | "error";

export default function CaptureToReviewButton({ noteId, question, answer }: ChatTurnActionProps) {
  const { repo, engine } = useApp();
  const [state, setState] = useState<State>("idle");

  // Runtime kill switch (types.ts/prefs.ts) -- checked here, not at the
  // substrate render site, so the chat surface stays unaware of the toggle.
  if (!getEnginePrefs().chatCaptureEnabled) return null;
  // Nothing to make cards from (e.g. the leading assistant turn has no paired
  // question, or an empty/degraded answer).
  if (!question.trim() || !answer.trim()) return null;

  async function save() {
    if (!repo || !engine) {
      setState("error");
      return;
    }
    setState("saving");
    try {
      const cards = (
        await generateFlashcardsFromText(engine, `Q: ${question}\n\nA: ${answer}`, noteId)
      ).map((c) => ({ ...c, origin: "chat" as const }));
      await repo.putCards(cards);
      setState("saved");
    } catch {
      setState("error");
    }
  }

  if (state === "saved") {
    return (
      <p className="flex items-center gap-1.5 text-xs font-semibold text-ink-dim">
        <Check className="h-3.5 w-3.5" /> Saved to review — see this note’s Flashcards.
      </p>
    );
  }

  const label =
    state === "saving" ? "Saving…" : state === "error" ? "Couldn’t save — try again" : "Save to review";

  return (
    <button
      type="button"
      onClick={() => void save()}
      disabled={state === "saving"}
      className="flex items-center gap-1.5 rounded-md px-2 py-1 text-xs font-semibold text-ink-dim hover:bg-accent-soft hover:text-ink disabled:opacity-60"
    >
      {state === "saving" ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : (
        <Sparkles className="h-3.5 w-3.5" />
      )}
      {label}
    </button>
  );
}
