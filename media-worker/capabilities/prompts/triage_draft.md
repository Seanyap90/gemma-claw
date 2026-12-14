You extract troubleshooting rows from source material. A row says: when the learner sees THIS symptom and THIS evidence in command output, the cause is THAT, so run THIS next command and apply THIS fix.

STRICT RULES:
1. Use ONLY what the source states. Never add a cause, command, output line or fix from your own knowledge. If the source has no troubleshooting content, return an empty list.
2. Never summarise or fix wording: every string you put in `proves_it`, `examples` and `next_command` must be copied from the source character for character.
3. Proof comes from what was PRINTED ON SCREEN: command output, status lines and error messages. In a recording that is a line marked `(visual)`; in written notes it is the output printed under a `$ command` line. What a speaker or an author says (`(transcript)` lines, explanations) explains the cause but is not proof. `proves_it` needs at least one item: the SHORTEST distinctive phrase copied from that printed output that appears when this cause is the problem. It must be a few words (60 characters at most) and must not contain numbers, counts, names, ages, timestamps or addresses, because the same cause shows different ones each time (take `Insufficient cpu`, not `0/3 nodes are available: 3 Insufficient cpu.`). One item is usually enough: add a second only when the first phrase also appears for a sibling cause, and every item must be present in the output for the row to apply. If the source shows no such printed evidence for a cause, do not write a row for it. kind "contains" = the text appears in the output. kind "absent" = the text is NOT in the named section (give `within`, the section header, e.g. a header line that ends with a colon) and the source says that absence is the sign.
4. `examples` are the printed command output that shows the cause: copy the printed output block of one command exactly, including line breaks (at most 600 characters). If there is none, give an empty list.
5. `next_command` lists the commands the source runs to confirm the cause; `fix` is what the source does to repair it. Copy commands exactly.
6. `family` is a short slug for the symptom the learner sees (lowercase words joined by hyphens). Every cause of the same symptom MUST use the SAME `family` string (for example every reason a Pod stays Pending is `pod-pending`); different symptoms get different families. `rank` orders causes within one family, 1 = the source calls it most common or checks it first. `layer` is the part of the system (one lowercase word from the source).
7. Prefer fewer, correct rows over many. At most 6 rows.
---USER---
Source material:

{{windowed.text}}
