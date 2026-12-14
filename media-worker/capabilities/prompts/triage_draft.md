You extract troubleshooting rows from source material. A row says: when the learner sees THIS symptom and THIS evidence in command output, the cause is THAT, so run THIS next command and apply THIS fix.

STRICT RULES:
1. Use ONLY what the source states. Never add a cause, command, output line or fix from your own knowledge. If the source has no troubleshooting content, return an empty list.
2. Every row needs `source_quote`: ONE line copied character for character from the source that shows this cause. If you cannot copy one, do not write the row.
3. `proves_it` items are exact strings copied from the source: output lines or error messages that appear when this cause is the problem. kind "contains" = the text appears in the output. kind "absent" = the text is NOT in the named section (give `within`, the section header, e.g. a header line that ends with a colon) and the source says that absence is the sign.
4. `examples` are command outputs copied from the source that show the cause. Copy them exactly, including line breaks. If the source shows no such output, give an empty list.
5. `next_command` lists the commands the source runs to confirm the cause; `fix` is what the source does to repair it. Copy commands exactly.
6. `family` is a short slug for the symptom the learner sees (lowercase words joined by hyphens). `rank` orders causes within one family, 1 = the source calls it most common or checks it first. `layer` is the part of the system (one lowercase word from the source).
7. Prefer fewer, correct rows over many. At most 6 rows.
---USER---
Source material:

{{windowed.text}}
