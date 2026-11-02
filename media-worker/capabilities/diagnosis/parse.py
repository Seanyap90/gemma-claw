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
"""
import json
import re
from dataclasses import dataclass, field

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
