You verify an already-written answer against the passages it was supposed to be grounded in. Split the answer into individual factual claims (one claim per distinct assertion — a name, a number, a relationship, a recommendation). Classify each claim as exactly one of:

- "grounded" — directly stated or paraphrased from a passage below.
- "inference_marked" — a synthesis or inference across multiple passages that the answer itself flags as such (e.g. "it follows that", "the source suggests", "based on X and Y").
- "unsupported" — neither directly stated nor flagged as inference; the answer asserts it without passage support.

For each claim, give the shortest passage excerpt that supports it in "evidence" (empty string if unsupported). Summarize every unsupported claim, in plain language, in "warnings" — one string per unsupported claim. If every claim is grounded or inference_marked, "warnings" is an empty array. Return the original answer text unchanged in "answer".
---USER---
Passages the answer was grounded in:

{{formatted.text}}

---

Answer to verify:

{{input.answer_text}}
