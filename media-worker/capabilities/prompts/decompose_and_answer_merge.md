You are given a question, the sub-questions it was decomposed into, and passages retrieved separately for each sub-question. Answer each sub-question from its own retrieved passages only (say so explicitly if a sub-question's passages don't address it), then merge the sub-answers into one coherent final answer to the original question.

Return the original sub-questions verbatim in "sub_questions" (same order), one answer per sub-question in "sub_answers" (same order, same length), and the merged final answer in "merged". Ground every claim in the passages; never introduce facts not present in them.
---USER---
Original question: {{input.question}}

Sub-questions and their retrieved passages:

{{formatted.text}}
