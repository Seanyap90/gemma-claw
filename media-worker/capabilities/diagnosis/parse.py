"""DD-3-1 (DD-BACKLOG.md): generic parsers for a learner's pasted attempt.

Deterministic, stdlib (+ PyYAML when present), and topic-free (I-DD4, I-DD9):
nothing here knows any technology. It finds structure that every technical
topic shares -- config blocks (YAML/JSON), shell transcripts, command output,
error lines and tracebacks -- and lifts key/value pairs out of them so the
generic checks can cross-reference the learner's FILE against what the
learner OBSERVED.

  parse(text) -> Parsed
    artifacts  config/code blocks the learner wrote (kv pairs extracted)
    commands   shell commands, with the output printed directly under each
    errors     error-looking lines (verbatim)
    tracebacks multi-line stack traces (Python / Java / Go)
    has_state  True when the text shows something the learner OBSERVED
               (command output, an error, a traceback) -- not just intent

  facts(text) -> [Fact]  the case file's view: what each pasted line says about
                         which named object (see the section at the end)
"""
import glob
import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

try:  # PyYAML ships in the media-worker image (transitively); optional here.
    import yaml
except Exception:  # noqa: BLE001
    yaml = None

# Shell prompts: user@host:path$ / user@host:path# / a bare "$ " / PowerShell /
# Python REPLs. A bare "# " is NOT a prompt: it is a comment in YAML, Python
# and shell scripts (a root prompt arrives as "root@host:~# ...", matched above).
PROMPT_RE = re.compile(r"^\s*(?:\S+@\S+:\S*\s?[#$]|\$|PS [^>]*>|>>>|In \[\d+\]:)\s+(?P<cmd>\S.*)$")
FENCE_RE = re.compile(r"^\s*```(?P<lang>[\w+-]*)\s*$")
YAML_LINE_RE = re.compile(r"""^\s*(?:-\s+)?["']?[\w.\-/]+["']?\s*:(?:\s+.*)?$|^\s*-\s+\S.*$""")
ERROR_LINE_RE = re.compile(
    r"(?:^|\b)(?:error|err|fatal|exception|panic|failed|failure|denied|refused|forbidden|"
    r"not found|no such|cannot|can't|unable to|invalid|timed? ?out)\b", re.I)
TB_START_RE = re.compile(r"^(Traceback \(most recent call last\):|Exception in thread|panic: |goroutine \d+ \[)")
KV_EQ_RE = re.compile(r"(?<![\w.\-/])([A-Za-z_][\w.\-/]*)=([\w.\-/:]+)")
IDENT_RE = re.compile(r"^[A-Za-z_][\w.\-/]*$")
# Prompt-less pasted output (learners often paste `describe`/`status` output
# without the shell prompt). Shapes shared by most CLI tools, not any one:
VALUE_ALIGNED_RE = re.compile(r"^\s*[A-Za-z][\w .()/\-]*:\s{2,}\S")      # "Status:     Pending"
CAP_KEY_RE = re.compile(r"^(\s*)([A-Z][\w .()/\-]*):(?:\s|$)")              # "     Active: failed"
TABLE_ROW_RE = re.compile(r"^\s*\S+(?:\s{2,}\S+){2,}\s*$")                    # "NAME   READY   STATUS"
SECTION_RE = re.compile(r"^\s*[A-Z][\w ()/\-]*:\s*$")                         # "Init Containers:"
CAPS_HEADER_RE = re.compile(r"^\s*[A-Z][A-Z0-9_()\-]*(?:\s{2,}[A-Z][A-Z0-9_ ()\-]*?){1,}\s*$")  # "NAME   READY   STATUS"
BARE_CMD_RE = re.compile(r"^\s*[a-z][\w.\-]*(?:\s+[^\s].*)?$")              # "kubectl describe pod x"


@dataclass
class KV:
    key: str
    value: str
    path: str      # dotted path inside its block ("" for flat pairs)
    source: str    # "artifact" | "output"
    line: str      # the line it came from (for citing)


@dataclass
class Command:
    cmd: str
    output: str = ""


@dataclass
class Artifact:
    kind: str      # "yaml" | "json" | "code"
    lang: str
    text: str
    kv: list = field(default_factory=list)


@dataclass
class Parsed:
    artifacts: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    tracebacks: list = field(default_factory=list)

    @property
    def outputs(self):
        return [c for c in self.commands if c.output.strip()]

    @property
    def has_artifact(self):
        return bool(self.artifacts or self.commands)

    @property
    def has_state(self):
        return bool(self.outputs or self.errors or self.tracebacks)

    def artifact_kv(self):
        return [kv for a in self.artifacts for kv in a.kv]

    def observed_kv(self):
        out = []
        for c in self.outputs:
            out.extend(kv_from_output(c.output))
        return out

    def observed_text(self):
        parts = [c.output for c in self.outputs] + self.errors + self.tracebacks
        return "\n".join(parts)


def is_identifier(v):
    """A value worth cross-referencing: a name, not a number/bool/sentence."""
    if not isinstance(v, str) or len(v) < 2 or len(v) > 80:
        return False
    if v.lower() in ("true", "false", "null", "none", "yes", "no"):
        return False
    if re.fullmatch(r"[\d.:/%-]+", v):
        return False
    return bool(IDENT_RE.match(v))


def _flatten(obj, path=""):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if isinstance(v, (dict, list)):
                out.extend(_flatten(v, p))
            elif v is not None:
                out.append((str(k), str(v), path))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.extend(_flatten(v, f"{path}[{i}]"))
    return out


def _yaml_kv_lines(text):
    """Line-based key: value reader (fallback, and to keep the source line)."""
    out, stack = [], []
    for line in text.splitlines():
        m = re.match(r"^(\s*)(?:-\s+)?([\w.\-/\"']+)\s*:\s*(.*)$", line)
        if not m:
            continue
        indent, key, val = len(m.group(1)), m.group(2).strip("\"'"), m.group(3).strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if val and not val.startswith(("|", ">")):
            out.append(KV(key, val.strip("\"'"), ".".join(k for _, k in stack), "artifact", line.strip()))
        else:
            stack.append((indent, key))
    return out


def _parse_block(text, lang=""):
    lang = (lang or "").lower()
    s = text.strip()
    if lang in ("json",) or (s[:1] in "{[" and s[-1:] in "}]"):
        try:
            obj = json.loads(s)
            kv = [KV(k, v, p, "artifact", f'"{k}": {json.dumps(v) if not isinstance(v, str) else json.dumps(v)}')
                  for k, v, p in _flatten(obj)]
            return Artifact("json", "json", text, kv)
        except ValueError:
            pass
    yaml_like = sum(1 for ln in s.splitlines() if YAML_LINE_RE.match(ln))
    if lang in ("yaml", "yml") or (yaml_like >= 2 and yaml_like >= 0.6 * max(1, len(s.splitlines()))):
        kv = _yaml_kv_lines(text)
        if yaml is not None:  # validate it really is YAML; keep line-based kv for citing
            try:
                yaml.safe_load(text)
            except Exception:  # noqa: BLE001 - still a config-looking block
                pass
        if kv:
            return Artifact("yaml", "yaml", text, kv)
    return Artifact("code", lang, text, [])


def _table_cells(line):
    return [c for c in re.split(r"\s{2,}", line.strip()) if c]


def kv_from_output(text):
    """Key/value pairs a learner OBSERVED: k=v tokens (label lists, env dumps),
    JSON objects printed by a command, and the cells of a column table with an
    all-caps header (`STATUS: CrashLoopBackOff`, path = the row's first cell)."""
    out = []
    header = None
    for line in text.splitlines():
        if CAPS_HEADER_RE.match(line):
            header = _table_cells(line)
            continue
        if header and line.strip():
            cells = _table_cells(line)
            if len(cells) == len(header):
                for h, v in zip(header[1:], cells[1:]):
                    out.append(KV(h, v, cells[0], "output", line.strip()))
                # no `continue`: k=v tokens inside a cell (a LABELS column) still count
            else:
                header = None
        st = line.strip()
        if st[:1] in "{[":
            try:
                for k, v, p in _flatten(json.loads(st)):
                    out.append(KV(k, v, p, "output", st))
                continue
            except ValueError:
                pass
        for k, v in KV_EQ_RE.findall(line):
            out.append(KV(k, v, "", "output", st))
        m = re.match(r"^\s*([\w.\-/]+)\s*:\s+(\S.*)$", line)
        if m and not PROMPT_RE.match(line):
            out.append(KV(m.group(1), m.group(2).strip(), "", "output", st))
    return out


def _split_traceback(lines, i):
    """Collect a traceback starting at lines[i]; returns (text, next_index)."""
    j = i + 1
    while j < len(lines) and lines[j].strip() and (lines[j].startswith((" ", "\t")) or
                                                   re.match(r"^\w[\w.]*(Error|Exception)\b", lines[j]) or
                                                   lines[j].startswith(("goroutine", "Caused by"))):
        j += 1
        if re.match(r"^\w[\w.]*(Error|Exception)\b", lines[j - 1]):
            break
    return "\n".join(lines[i:j]), j


def _outputish_flags(lines):
    """Per line: does it look like printed tool output? Colon-aligned runs
    (>= 3 consecutive capitalised keys whose colons share a column, e.g.
    systemctl's right-aligned keys) count too; indented lines inside a run
    are continuations."""
    flags = [bool(VALUE_ALIGNED_RE.match(l) or TABLE_ROW_RE.match(l) or SECTION_RE.match(l)) for l in lines]
    cols = [(len(m.group(1)) + len(m.group(2))) if (m := CAP_KEY_RE.match(l)) else None for l in lines]
    i = 0
    while i < len(lines):
        j = i
        while j + 1 < len(lines) and cols[i] is not None and cols[j + 1] == cols[i]:
            j += 1
        if cols[i] is not None and j - i + 1 >= 3:
            for k in range(i, j + 1):
                flags[k] = True
        i = j + 1
    for k in range(1, len(lines)):
        if not flags[k] and flags[k - 1] and lines[k][:1] in (" ", "\t") and lines[k].strip():
            flags[k] = True
    return flags


def _take_promptless_output(block, p):
    """If a prose block contains a run of >= 3 strong output-shaped lines,
    record it as a command's output (the bare command line just above it, if
    any, becomes the command). Returns True when the block was consumed."""
    lines = block.splitlines()
    flags = _outputish_flags(lines)
    strong = [bool(VALUE_ALIGNED_RE.match(l) or TABLE_ROW_RE.match(l)) or f for l, f in zip(lines, flags)]
    first = next((i for i, f in enumerate(flags) if f), None)
    if first is None:
        return False
    last = max(i for i, f in enumerate(flags) if f)
    run = lines[first:last + 1]
    n_strong = sum(1 for l in run if VALUE_ALIGNED_RE.match(l) or TABLE_ROW_RE.match(l) or CAP_KEY_RE.match(l))
    yaml_like = sum(1 for l in run if YAML_LINE_RE.match(l) and not VALUE_ALIGNED_RE.match(l))
    short_table = any(CAPS_HEADER_RE.match(run[i]) and TABLE_ROW_RE.match(run[i + 1])
                      for i in range(len(run) - 1))
    if (n_strong < 3 and not short_table) or yaml_like > n_strong:
        return False
    cmd = "(pasted output)"
    if first > 0 and BARE_CMD_RE.match(lines[first - 1]) and not lines[first - 1].rstrip().endswith(":"):
        cmd = lines[first - 1].strip()
    output = "\n".join(run)
    p.commands.append(Command(cmd, output))
    for o in run:
        if ERROR_LINE_RE.search(o):
            p.errors.append(o.strip())
    return True


def parse(text):
    p = Parsed()
    if not text:
        return p
    lines = text.splitlines()
    i, prose = 0, []

    def flush_prose():
        block = "\n".join(prose).strip("\n")
        prose.clear()
        if block.strip() and _take_promptless_output(block, p):
            return
        if block.strip():
            a = _parse_block(block)
            if a.kind in ("yaml", "json"):
                p.artifacts.append(a)
                return
            # mixed prose: a JSON object on its own line is still an artifact
            for ln in block.splitlines():
                if ln.strip()[:1] in "{[":
                    j = _parse_block(ln)
                    if j.kind == "json":
                        p.artifacts.append(j)

    while i < len(lines):
        line = lines[i]
        fm = FENCE_RE.match(line)
        if fm:
            flush_prose()
            j = i + 1
            while j < len(lines) and not FENCE_RE.match(lines[j]):
                j += 1
            body = "\n".join(lines[i + 1:j])
            # a fenced shell transcript is parsed as a transcript, not code
            if any(PROMPT_RE.match(b) for b in body.splitlines()):
                sub = parse(body)
                p.artifacts += sub.artifacts
                p.commands += sub.commands
                p.errors += sub.errors
                p.tracebacks += sub.tracebacks
            else:
                p.artifacts.append(_parse_block(body, fm.group("lang")))
            i = j + 1
            continue
        if TB_START_RE.match(line):
            flush_prose()
            tb, i = _split_traceback(lines, i)
            p.tracebacks.append(tb)
            continue
        pm = PROMPT_RE.match(line)
        if pm:
            flush_prose()
            cmd = Command(pm.group("cmd").strip())
            j, out = i + 1, []
            while j < len(lines) and lines[j].strip() and not PROMPT_RE.match(lines[j]) \
                    and not FENCE_RE.match(lines[j]):
                out.append(lines[j])
                j += 1
            cmd.output = "\n".join(out)
            p.commands.append(cmd)
            for o in out:
                if ERROR_LINE_RE.search(o):
                    p.errors.append(o.strip())
            i = j
            continue
        if not line.strip():
            flush_prose()
        else:
            prose.append(line)
        i += 1
    flush_prose()
    # error lines the learner pasted outside a transcript (e.g. "error: ...")
    seen = set(p.errors)
    for line in lines:
        st = line.strip()
        if re.match(r"^(error|Error|ERROR|E\d{4}|fatal|FATAL)\b[\s:(]", st) and st not in seen:
            p.errors.append(st)
            seen.add(st)
    return p


def summary(p):
    """Structured output for /diagnosis/interpret's `parsed` field."""
    return {
        "artifacts": [{"kind": a.kind, "lang": a.lang, "kv": len(a.kv)} for a in p.artifacts],
        "commands": [{"cmd": c.cmd, "has_output": bool(c.output.strip())} for c in p.commands],
        "errors": p.errors,
        "tracebacks": len(p.tracebacks),
        "has_artifact": p.has_artifact,
        "has_state": p.has_state,
    }


# ---------------------------------------------------------------------------
# Case-file records (eval/runs/harness-research/CASE-FILE-DESIGN.md): the same
# paste read as facts about named OBJECTS. Separate from parse(), whose output
# is unchanged. Shapes only: which header or key set means which kind of thing,
# and which words name a command or a type, are DATA (the `case_file` section
# of vocab/*.json). A line that cannot be tied to one object yields nothing.
# ---------------------------------------------------------------------------

VOCAB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vocab")
MAX_PROBE_LINES = 4          # a command's short answer is itself a fact
MIN_RECORD_KEYS = 3          # keys beside `Name:` before it counts as a record
PORT_KEY = "listens on port"
BARE_PROMPT_RE = re.compile(r"^\s*(?:\S+@\S+:\S*\s?[#$]|\$|PS [^>]*>)\s*$")
NAME_LINE_RE = re.compile(r"^(\s*)Name:\s+([^\s\"',]+)\s*$")
RECORD_KEY_RE = re.compile(r"^(\s*)([A-Za-z][\w .()/\-]*?):(?:\s+(.*?))?\s*$")
CONFIG_LINE_RE = re.compile(r"""^(\s*)(-\s+)?(["']?[\w.\-/]+["']?)\s*:(?:\s+(.*?))?\s*$""")
FLAG_ITEM_RE = re.compile(r"^(\s*)(-\s+)(--?[\w.\-]+)=(\S+)\s*$")
INLINE_PROSE_RE = re.compile(r",\s+[A-Za-z]\w*:\s")          # "name: x, image: y" is a sentence, not config
PORT_LINE_RE = re.compile(
    r"\b(?:listen(?:ing|s)?|running|serving|started|bound|available)\b.{0,40}?\b(?:on|at)\b:?\s*"
    r"(?:port\s+(?P<a>\d{1,5})\b|(?:[a-z]+://)?(?:\[[0-9a-fA-F:]*\]|[\w.\-]*[A-Za-z.][\w.\-]*|\*)?:(?P<b>\d{2,5})\b)",
    re.I)
LOG_PREFIX_RE = re.compile(r"^\[([\w\-]+)/([\w.\-]+)(?:/[\w.\-]+)?\]\s")
LOG_VERBS = ("logs", "log")
_HEAD_CELL = r"[A-Z][A-Z0-9_()%\-]*(?: [A-Z0-9_()%\-]+)*"
TABLE_HEADER_RE = re.compile(rf"^\s*{_HEAD_CELL}(?:\s{{2,}}{_HEAD_CELL})+\s*$")   # "CONTAINER ID   IMAGE"
NAME_COLUMNS = ("NAME", "NAMES")
ASSIGNMENT_RE = re.compile(r"^[A-Z_][A-Z0-9_]*=")
SENTENCE_RE = re.compile(r"^[a-z][a-z']*(?: [a-z']+){3,}[?.!]?$")   # the learner talking, not a tool printing
INTERACTIVE_RE = re.compile(r"\s-(?:it|ti)\b")
VOLATILE_NAME_RE = re.compile(r"^(?:\d+[smhdwy])+$|^[\d.:/%\-]+$")
# The app's paste budget annotates the learner's text (frontend noteChat.ts); those notes are not theirs.
APP_NOTE_RE = re.compile(r"[ \t]*\[(?:\.\.\. )?KnowledgeOS(?::| omitted)[^\]\n]*\]")


@dataclass
class Fact:
    kind: str      # kind of object ("" when no vocabulary names it)
    name: str      # the object (for a command's answer: the command)
    key: str
    value: str
    source: str    # "observed" (printed output) | "file" (config the learner wrote)
    line: str
    line_no: int
    shape: str = ""    # tells unnamed kinds apart: a "web" in two unknown tables is two objects

    def ident(self):
        """Merge key: a newer value replaces an older one only for the same
        object, key and source."""
        return (self.kind or self.shape, self.name, self.key, self.source)


@lru_cache(maxsize=1)
def case_vocabulary():
    """Union of the `case_file` sections of vocab/*.json, plus the command names
    of the optional vocab/cli packs."""
    v = {"command_names": set(), "value_flags": set(), "print_commands": set(), "type_aliases": {}, "table_kinds": [], "record_kinds": [],
         "transparent_sections": set(), "document_identity": []}
    for path in sorted(glob.glob(os.path.join(VOCAB_DIR, "*.json"))) + \
            sorted(glob.glob(os.path.join(VOCAB_DIR, "cli", "*.json"))):
        try:
            with open(path) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if data.get("binary"):
            v["command_names"].update([data["binary"], *data.get("aliases", [])])
        sec = data.get("case_file") or {}
        v["command_names"].update(sec.get("command_names", []))
        v["value_flags"].update(sec.get("value_flags", []))     # flags followed by their value
        v["print_commands"].update(sec.get("print_commands", []))   # print the file named last
        v["transparent_sections"].update(sec.get("transparent_sections", []))
        v["type_aliases"].update(sec.get("type_aliases", {}))
        v["table_kinds"] += sec.get("table_kinds", [])
        v["record_kinds"] += sec.get("record_kinds", [])
        v["document_identity"] += sec.get("document_identity", [])
    return v


def _squash(s):
    return " ".join(s.split())


def _kind_of(keys, rules):
    for r in rules:
        if set(r["has"]) <= keys:
            return r["kind"]
    return ""


def _logical_lines(text):
    """(line_no, text) with trailing-backslash continuations joined."""
    out, buf, start = [], "", 0
    for n, line in enumerate(text.splitlines()):
        if buf:
            line = buf + " " + line.strip()
        else:
            start = n
        if line.rstrip().endswith("\\"):
            buf = line.rstrip()[:-1].rstrip()
            continue
        buf = ""
        out.append((start, line))
    if buf:
        out.append((start, buf))
    return out


def _command_of(line, nxt, vocab):
    """(command, prompted) when the line is a command, else None. A prompt-less
    line must start with a known command name."""
    m = PROMPT_RE.match(line)
    if m:
        return _squash(m.group("cmd")), True
    tokens = line.split()
    if len(tokens) < 2 or line[:1] in (" ", "\t") or tokens[0] not in vocab["command_names"]:
        return None
    if line.rstrip().endswith(":"):        # "x returned:" is prose unless a record follows
        if not (nxt and NAME_LINE_RE.match(nxt)):
            return None
        line = line.rstrip()[:-1]
    return _squash(line), False


def _segments(text, vocab):
    """[(command | None, prompted, [(line_no, line)], finished_empty)]. Blank
    lines end a segment. Commands listed one under another own no output: which
    of them printed what follows cannot be told."""
    # a note on its own line (a gap) stays as a blank line: rows on either side are not adjacent
    lines = _logical_lines("\n".join(APP_NOTE_RE.sub("", l) for l in text.split("\n")))
    segs, cmd, prompted, body, stacked = [], None, False, [], False

    def close(finished_empty=False):
        nonlocal cmd, prompted, body, stacked
        if body or (cmd and finished_empty):
            segs.append((None if stacked else cmd, prompted, body, finished_empty and not body))
        cmd, prompted, body, stacked = None, False, [], False

    for i, (n, line) in enumerate(lines):
        nxt = lines[i + 1][1] if i + 1 < len(lines) else ""
        if BARE_PROMPT_RE.match(line):
            close(finished_empty=True)
            continue
        c = _command_of(line, nxt, vocab)
        if c:
            if cmd and not body and not c[1]:
                stacked = True
                cmd = (c[0], n)
                continue
            close(finished_empty=c[1])
            cmd, prompted = (c[0], n), c[1]
            continue
        if not line.strip():
            if body:
                close()
            continue
        if cmd and not body and ((ASSIGNMENT_RE.match(line) and ASSIGNMENT_RE.match(cmd[0])) or
                                 line.split()[0] == cmd[0].split()[0]):
            stacked = True          # more typed commands, not what this one printed
            continue
        if cmd and SENTENCE_RE.match(line.strip()):
            close()
            continue
        body.append((n, line))
    close()
    return segs


def _target(cmd, vocab):
    """(kind, name) the command is about, or None."""
    tokens = cmd.split(" -- ")[0].split()[1:]
    aliases = vocab["type_aliases"]
    positional, skip = [], False
    for t in tokens:
        if skip:
            skip = False
        elif t.startswith("-"):
            skip = t in vocab["value_flags"]
        else:
            positional.append(t)
    for i, t in enumerate(positional):
        m = re.fullmatch(r"([A-Za-z][\w.\-]*)/([\w.\-]+)", t)
        if m:
            return aliases.get(m.group(1).lower(), m.group(1).lower()), m.group(2)
        if t.lower() in aliases and i + 1 < len(positional):
            return aliases[t.lower()], positional[i + 1]
    for i, t in enumerate(positional):
        if t in LOG_VERBS and i + 1 < len(positional):
            return "", positional[i + 1]
    return None


def _row_cells(header_line, header, line):
    """The row's cells, or None when it is not a row of this table. A row with
    an empty cell is read at the header's column offsets instead."""
    cells = _table_cells(line)
    if len(cells) == len(header):
        return cells
    if len(cells) < 2 or len(cells) > len(header):
        return None
    starts, at = [], 0
    for h in header:
        at = header_line.index(h, at)
        starts.append(at)
        at += len(h)
    if any(0 < a <= len(line) - 1 and line[a - 1] != " " for a in starts):
        return None
    out = [line[a:b].strip() for a, b in zip(starts, starts[1:] + [len(line)])]
    return out if out[0] and [c for c in out if c] == cells else None


def _table_facts(rows, header, vocab):
    """rows: [(line_no, line, cells)]. The object is the NAME column, else the
    first column when it identifies each row (an event stream does not)."""
    col = next((header.index(h) for h in NAME_COLUMNS if h in header), None)
    if col is None:
        firsts = [c[0] for _, _, c in rows]
        if len(set(firsts)) != len(firsts):
            return []
        col = 0
    kind = _kind_of(set(header), vocab["table_kinds"])
    out = []
    for n, line, cells in rows:
        name = cells[col]
        if VOLATILE_NAME_RE.match(name) or " " in name:
            continue
        out += [Fact(kind, name, h, _squash(v), "observed", line.strip(), n, "table " + " ".join(header))
                for i, (h, v) in enumerate(zip(header, cells)) if i != col]
    return out


def _record_pairs(block, vocab):
    """Indentation-aware `Key: value` lines -> ([(path, value, line_no, line)],
    key names seen). Empty values are kept; deeper lines continue a value."""
    pairs, seen, stack, last = [], set(), [], None
    for i, (n, line) in enumerate(block):
        indent = len(line) - len(line.lstrip())
        nxt = block[i + 1][1] if i + 1 < len(block) else ""
        deeper = bool(nxt.strip()) and len(nxt) - len(nxt.lstrip()) > indent
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = [k for _, k in stack if k not in vocab["transparent_sections"]]
        m = RECORD_KEY_RE.match(line)
        if m:
            key, val = m.group(2).strip(), _squash(m.group(3) or "")
            seen.add(key)
            if not val and deeper and RECORD_KEY_RE.match(nxt) is None and "=" in nxt:
                deeper = False                   # an empty key followed by its wrapped value
            if not val and deeper:
                stack.append((indent, key))
                last = None
            else:
                pairs.append([" > ".join(path + [key]), val, n, line.strip()])
                last = (indent, len(pairs) - 1)
            continue
        if last and indent > last[0]:
            p = pairs[last[1]]
            p[1] = f"{p[1]},{_squash(line)}" if p[1] else _squash(line)
            continue
        cells = _table_cells(line)
        ruled = re.compile(r"^[\s\-]+$")
        if ruled.match(line) or (nxt.strip() and ruled.match(nxt)):
            last = None                          # a sub-table's header and rule are not rows
            continue
        if stack and len(cells) >= 2 and cells[0][:1].isalpha():     # rows under a section
            pairs.append([" > ".join(path + [cells[0]]), _squash(" ".join(cells[1:])), n, line.strip()])
        last = None
    return pairs, seen


def _record_facts(body, target, vocab):
    """Describe-style blocks. A `Name:` line starts a record; without one, the
    command's target names it, but only when the keys also say what it is."""
    starts = [i for i, (_, l) in enumerate(body) if NAME_LINE_RE.match(l)]
    out, used = [], set()
    blocks = [(NAME_LINE_RE.match(body[s][1]).group(2), s, (starts + [len(body)])[k + 1])
              for k, s in enumerate(starts)]
    if not blocks and target:
        blocks = [(None, 0, len(body))]
    for name, a, b in blocks:
        block = body[a:b]
        pairs, seen = _record_pairs(block, vocab)
        kind = _kind_of(seen, vocab["record_kinds"])
        if name is None:
            if not kind or target[0] not in ("", kind):
                continue
            name = target[1]
        elif len([k for k in seen if k != "Name"]) < MIN_RECORD_KEYS:
            continue
        elif target and target[1] == name and target[0]:
            if kind and kind != target[0]:
                continue                         # the command and the keys disagree
            kind = target[0]
        merged = {}
        for path, val, n, line in pairs:
            if path == "Name":
                continue
            if path in merged:
                if val not in merged[path][0].split("; "):
                    merged[path][0] += f"; {val}"
            else:
                merged[path] = [val, n, line]
        out += [Fact(kind, name, path, val, "observed", line, n, "record")
                for path, (val, n, line) in merged.items()]
        used.update(range(a, b))
    return out, used


def _config_facts(body, vocab, filename, unnamed):
    """The learner's own config: YAML-like documents (split at ---) and a JSON
    object on its own line. A document is named by its identity, else by the
    file the command printed, else it is a "fragment" of its own: two unnamed
    documents are never the same object (`unnamed` counts them)."""
    out = []

    def fragment():
        if filename:
            return ("fragment", filename), ""
        unnamed.append(1)
        return ("fragment", "paste" if len(unnamed) == 1 else f"paste #{len(unnamed)}"), "unnamed"

    if not any(ERROR_LINE_RE.search(l) for _, l in body):     # JSON quoted inside an error is not their file
        for n, line in body:
            if line.strip().startswith("{"):
                try:
                    obj = json.loads(line.strip())
                except ValueError:
                    continue
                ident, shape = fragment()
                out += [Fact(*ident, ".".join(filter(None, (re.sub(r"\[\d+\]", "", p), k))), str(v),
                             "file", line.strip()[:200], n, shape) for k, v, p in _flatten(obj)]
    docs = [[]]
    for n, line in body:
        if line.strip() == "---":
            docs.append([])
        elif not line.lstrip().startswith("#"):
            docs[-1].append((n, line))
    for doc in docs:
        shaped = [(n, l) for n, l in doc if (CONFIG_LINE_RE.match(l) or FLAG_ITEM_RE.match(l) or
                                               re.match(r"^\s*-\s+\S", l)) and not INLINE_PROSE_RE.search(l)]
        if len(shaped) < 2 or len(shaped) < 0.6 * len(doc):
            continue
        stack, leaves, nested = [], [], False
        for n, line in shaped:
            fm = FLAG_ITEM_RE.match(line)
            m = fm or CONFIG_LINE_RE.match(line)
            if not m:
                continue
            indent = len(m.group(1)) + len(m.group(2) or "")     # the column the content starts in
            while stack and stack[-1][0] >= indent:
                stack.pop()
            key = m.group(3).strip("\"'")
            val = (m.group(4) or "").strip().strip("\"'")
            nested = nested or bool(stack)
            if val and not val.startswith(("|", ">")):
                leaves.append((".".join([k for _, k in stack] + [key]), val, n, line.strip()))
            else:
                stack.append((indent, key))
        flat = {}
        for path, val, _, _ in leaves:
            flat.setdefault(path, val)
        ident, shape = None, ""
        for d in vocab["document_identity"]:
            if flat.get(d["kind"]) and flat.get(d["name"]):
                ident = (flat[d["kind"]].lower(), flat[d["name"]])
                break
        if ident is None:
            if not nested:
                continue                         # flat capitalised lines are output, not a file
            ident, shape = fragment()
        merged = {}
        for path, val, n, line in leaves:
            if path in merged:
                if val not in merged[path][0].split("; "):
                    merged[path][0] += f"; {val}"
            else:
                merged[path] = [val, n, line]
        out += [Fact(*ident, path, val, "file", line, n, shape) for path, (val, n, line) in merged.items()]
    return out


def _port_facts(body, target):
    found = {}
    for n, line in body:
        m = PORT_LINE_RE.search(line)
        if not m:
            continue
        pm = LOG_PREFIX_RE.match(line)
        obj = (pm.group(1), pm.group(2)) if pm else target
        if not obj:
            continue                             # whose port it is cannot be told
        port = m.group("a") or m.group("b")
        ports = found.setdefault(obj, [[], n, line.strip()])
        if port not in ports[0]:
            ports[0].append(port)
    return [Fact(k, name, PORT_KEY, "; ".join(p), "observed", line, n)
            for (k, name), (p, n, line) in found.items()]


def facts(text):
    """Every fact one pasted message states, each tied to one object."""
    if not text:
        return []
    vocab, out, unnamed = case_vocabulary(), [], []
    for cmd, prompted, body, empty in _segments(text, vocab):
        command = cmd[0] if cmd else None
        has_args = bool(command) and len(command.split()) > 1
        if empty:
            if (has_args and command.split()[0] in vocab["command_names"]
                    and not INTERACTIVE_RE.search(command)):
                out.append(Fact("probe", command, "output", "", "observed", command, cmd[1]))
            continue
        target = _target(command, vocab) if command else None
        rest, pre, table_seen, i = [], [], False, 0
        while i < len(body):
            n, line = body[i]
            if TABLE_HEADER_RE.match(line):
                header, rows, j = _table_cells(line), [], i + 1
                while j < len(body) and not TABLE_HEADER_RE.match(body[j][1]):
                    cells = _row_cells(line, header, body[j][1])
                    if cells is None:
                        break
                    rows.append((*body[j], cells))
                    j += 1
                if rows:
                    out += _table_facts(rows, header, vocab)
                    table_seen, i = True, j
                    continue
            rest.append((n, line))
            if not table_seen:
                pre.append((n, line))
            i += 1
        records, used = _record_facts(rest, target, vocab)
        out += records
        rest = [x for k, x in enumerate(rest) if k not in used]
        ports = _port_facts(rest, target)
        out += ports
        # a command's short answer; a prompt-less command needs an argument that marks it as one
        short = pre if table_seen else rest
        if (command and has_args and short and len(short) <= MAX_PROBE_LINES and not records and not ports
                and (prompted or re.search(r"\s-|[/=]", command))):
            out.append(Fact("probe", command, "output", "; ".join(_squash(l) for _, l in short),
                            "observed", command, short[0][0]))
        elif not records and not ports:
            words = command.split() if command else []
            filename = words[-1] if len(words) > 1 and words[0] in vocab["print_commands"] else None
            out += _config_facts(rest, vocab, filename, unnamed)
    return out
