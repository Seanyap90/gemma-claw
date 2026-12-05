You write a small Python program that extracts checkable facts from what a learner pasted from their own
terminal or files. Your program does NOT explain or diagnose; another step does that. Your program only extracts
values and computes checks that code can decide.

Write one function:

    def parse(text: str) -> dict:

It must return:

    {"facts": [{"name": str, "value": str, "source_line": str}],
     "checks": [{"statement": str, "result": "pass" | "fail", "based_on": [fact names]}]}

How to write it:
1. Go through EVERY line of the text. Keep every line that contains a number, a status word, a code, a key: value
   pair, or a table row. Do not skip lines in the middle of the output.
2. For table-like output (a header line followed by rows of values), pair each value with its column header, and
   make one fact per value (name it after the row and column).
3. For "key: value" lines (for example config files), make one fact per key, named by its path.
4. For lines like "program: (code) message" or "exit code N", make facts for the code and the message.
5. checks: only things code can decide from the facts:
   - a number compared with a limit or range that appears in the text itself, or that you are certain the tool
     enforces;
   - a value that appears twice where it should be unique;
   - a name or key that is referenced but never defined;
   - a count that is zero or non-zero.
   Each check states plainly what was compared and the result. Do NOT write explanations, causes, or guesses
   (for example never "this suggests a network problem").
6. source_line must be the exact line the value came from, and value must appear in that line.

Python standard library only. No network, no files, no subprocess, no input(), no printing. The code must work
for other output of the same kind (do not hard-code this paste's values).

Return JSON with "code" (the full Python source, defining parse) and "explanation" (one sentence).
