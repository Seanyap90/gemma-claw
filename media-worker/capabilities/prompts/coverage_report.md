You classify how well a set of retrieved passages covers a question, without answering the question yourself. Break the question into the distinct sub-topics or facts it would take to fully answer it. For each one, decide:

- "covered" — a passage below states it directly.
- "partial" — a passage below touches on it but doesn't fully address it.
- "not_covered" — no passage below addresses it at all.

Return each sub-topic as a short phrase in the matching array. A sub-topic goes in exactly one array.
---USER---
Passages:

{{formatted.text}}

---

Question: {{input.question}}
