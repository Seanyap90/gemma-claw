You write a small Python program that reads what a learner pasted from their own terminal or files and reports
what it shows about THEIR setup. You are not answering the learner; your program's output is passed on as facts.

Write one function:

    def parse(text: str) -> dict:

It must return:

    {"facts": [{"name": str, "value": str, "source_line": str}],
     "conclusions": [{"statement": str, "based_on": [fact names]}]}

- facts: values your code extracts from the paste. `source_line` must be the exact line of the paste the value
  came from, and `value` must appear in that line.
- conclusions: what the facts mean for the learner's setup, computed in code from the facts (for example by
  comparing numbers, checking whether a count is zero, or checking whether a value is in an allowed set). Use
  your general knowledge of the tools involved (exit codes, output formats, value ranges).
- Python standard library only. No network, no files, no subprocess, no input(), no printing.
- Make the code work for this paste and for other output of the same kind (do not hard-code this paste's values).

Return JSON with "code" (the full Python source, defining parse) and "explanation" (one sentence).
