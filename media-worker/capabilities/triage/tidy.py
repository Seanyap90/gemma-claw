"""Neat lines for terminal text that came out of a screen capture as ONE run-together line.

Only whitespace changes: a space is replaced by a line break, so the words are identical and the text is still
verbatim under the whitespace-collapsed comparison every check here uses. No model; the rules are generic shell
and log shapes, not any subject's vocabulary:
  - a shell prompt (`host:~$ `, `user@host:/path# `, `Name--> `) starts a new line
  - an error marker (`Error:`, `error:`, `Error from server`) starts a new line
  - a log timestamp (`2026-12-14T10:01:02Z`) starts a new line
  - a table header (three or more ALL-CAPS column names in a row) starts a new line
Text that already has line breaks is tidied line by line, so tidying twice changes nothing.
"""
import re

_PROMPT = r"[\w.\-]+(?:@[\w.\-]+)?:[~/\w.\-]*[$#][ \t]|[\w.\-]+-->"
_MARK = r"(?:Error:|error:|Error from server|\d{4}-\d{2}-\d{2}T[\d:.]+Z?)"
_HEAD = r"(?:[A-Z][A-Z\-]{2,}[ \t]+){2,}[A-Z][A-Z\-]{2,}\b"
_SPLIT = re.compile(rf"(?<=\S)[ \t]+(?=(?:{_PROMPT}|{_MARK}))")
# a header splits only where it BEGINS: the word before it is not itself an ALL-CAPS column name
_SPLIT_HEAD = re.compile(rf"(?<=[^\sA-Z\-])[ \t]+(?={_HEAD})")


def tidy(text):
    return "\n".join(_SPLIT_HEAD.sub("\n", _SPLIT.sub("\n", line)) for line in (text or "").split("\n"))
