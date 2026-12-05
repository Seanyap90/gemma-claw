/* Token budgeting for grounding text sent to a model (chat, study tools).
   Estimation is a conservative chars/4 heuristic. Note-body chunking moved to
   media-worker (server.py chunk_by_tokens) with the one note generator,
   2026-11-23. */

/* Trim text to at most `maxTokens` (keeps the head, where the important context
   usually is). Used for study-tool grounding where a distilled slice is fine. */
export function capTokens(text: string, maxTokens: number): string {
  const maxChars = maxTokens * 4;
  return text.length <= maxChars ? text : text.slice(0, maxChars);
}
