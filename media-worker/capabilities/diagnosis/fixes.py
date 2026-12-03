"""DD-6-1 (DD-BACKLOG.md; DD-SPEC ADR-DD5 amendment): generic computed fixes,
each re-checked deterministically before it is stated (I-DD4, no model).

Topic-free: these checks know shapes, not technologies --
  1. key mismatch     (from checks.mismatch_pairs): rename the key in the
                      learner's file, re-check the file's map against the
                      observed output ("now matches 1 item");
  2. dangling reference: a value used in the learner's file that is not a
                      key/name they defined anywhere, nor present in anything
                      they observed, whose nearest defined name is close ->
                      substitute it and re-check it resolves;
  3. error identifier: a name quoted in an error line (`KeyError: 'x'`,
                      `couldn't find key X`, `undefined service "x"`) that the
                      learner's file does not define -> nearest real key.
Evidence lines read "Computed fix (re-checked: ...): ...". The model presents
these; it never computes them.

Behind flags.COMPUTED_FIXES (default off); nothing here runs when it is off.
"""
import difflib
import json
import re
from dataclasses import dataclass, field

from .checks import mismatch_pairs
from .parse import ERROR_LINE_RE, is_identifier

THRESHOLD = 0.6   # minimum name similarity for a "nearest" candidate
MARGIN = 0.05     # the best candidate must beat the runner-up by this much
CODE_DEPTH = 99   # syntactic references in code are always "deep"
MAX_LINE = 160


# --- name similarity ------------------------------------------------------------

def _tokens(name):
    out = []
    for part in re.split(r"[_\-./\s]+", name):
        out += re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", part)
    return out


def _subseq(short, long):
    it = iter(long)
    return all(ch in it for ch in short)


def _tok_match(a, b):
    if a == b:
        return True
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return len(s) >= 2 and len(s) < len(l) and s[0] == l[0] and _subseq(s, l)   # db ~ database


def _token_score(ta, tb):
    if ta and len(ta) == len(tb) and all(_tok_match(x, y) for x, y in zip(ta, tb)):
        return 0.9
    short, long = (ta, tb) if len(ta) < len(tb) else (tb, ta)
    if short and len(short) < len(long):
        it = iter(long)
        if all(t in it for t in short):   # redis ~ redis-cache (exact tokens, in order)
            return 0.8
    return 0.0


def similarity(a, b):
    """Blend of case-insensitive and case-sensitive scores, each the max of a
    character ratio and a token alignment (abbreviations, extra tokens)."""
    lo = max(difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio(),
             _token_score([t.lower() for t in _tokens(a)], [t.lower() for t in _tokens(b)]))
    raw = max(difflib.SequenceMatcher(None, a, b).ratio(), _token_score(_tokens(a), _tokens(b)))
    return (lo + raw) / 2


def nearest(name, candidates):
    """(candidate, score) when one candidate is clearly the closest, else None."""
    scored = sorted(((similarity(name, c), c) for c in set(candidates) if c != name), reverse=True)
    if not scored or scored[0][0] < THRESHOLD:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < MARGIN:
        return None
    return scored[0][1], scored[0][0]


# --- a model of what the learner's files define and reference -----------------------

@dataclass
class Ref:
    value: str
    line: str
    depth: int
    excluded: set = field(default_factory=set)   # own key + enclosing keys
    declares: bool = False                       # `name: x` declares x rather than pointing at it
    group: object = None                         # the list this item sits in (YAML/JSON sequences)


@dataclass
class Model:
    keys: dict = field(default_factory=dict)      # defined name -> line that defines it
    names: dict = field(default_factory=dict)     # value of a `name:` field -> its line
    structural: set = field(default_factory=set)  # a YAML file's top-level keys: its shape, not things to point at
    refs: list = field(default_factory=list)
    literal_lists: set = field(default_factory=set)  # lists holding a non-name item: values, not references

    def define(self, key, line):
        if key and key not in self.keys:
            self.keys[key] = line.strip()

    def declared(self):
        """What a reference may legitimately point at: keys and declared names."""
        return {**self.names, **self.declared_keys()}

    def declared_keys(self):
        return {k: v for k, v in self.keys.items() if k not in self.structural}


NAME_FIELD = "name"
YAML_KEY_RE = re.compile(r"^(\s*)(-\s+)?([\w.\-/\"']+)\s*:(?:\s+(.*))?$")
YAML_ITEM_RE = re.compile(r"""^(\s*)-\s+(["']?)([^\s:#"'{}\[\],]+)\2\s*(?:#.*)?$""")


LIST_ITEM_RE = re.compile(r"^(\s*)-\s+(\S.*)$")


def _yaml(model, text):
    for d, doc in enumerate(re.split(r"(?m)^---\s*$", text)):
        stack = []   # (indent of the key, key)
        for line in doc.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            m = YAML_KEY_RE.match(line)
            if m:
                indent = len(m.group(1)) + len(m.group(2) or "")
                key = m.group(3).strip("\"'")
                val = re.sub(r"\s+#.*$", "", (m.group(4) or "")).strip()
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                model.define(key, line)
                path = [k for _, k in stack]
                if not path:
                    model.structural.add(key)
                if val and not val.startswith(("|", ">", "{", "[", "&", "*")):
                    declares = key == NAME_FIELD
                    if declares:
                        model.names.setdefault(val.strip("\"'"), line.strip())
                    model.refs.append(Ref(val.strip("\"'"), line.strip(), len(path), set(path) | {key}, declares))
                elif not val:
                    stack.append((indent, key))
                continue
            m = YAML_ITEM_RE.match(line)
            if m:
                indent = len(m.group(1)) + 2
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                path = [k for _, k in stack]
                group = (d, tuple(path), indent)
                model.refs.append(Ref(m.group(3), line.strip(), len(path), set(path), group=group))
                if not is_identifier(m.group(3)):
                    model.literal_lists.add(group)
                continue
            m = LIST_ITEM_RE.match(line)
            if m:   # a scalar item the item pattern cannot read (quoted, `::1`, ...): not a name
                indent = len(m.group(1)) + 2
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                model.literal_lists.add((d, tuple(k for _, k in stack), indent))


def _json(model, obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            model.define(str(k), json.dumps({k: v})[:MAX_LINE] if not isinstance(v, (dict, list))
                         else f'"{k}": ...')
            if isinstance(v, (dict, list)):
                _json(model, v, path + (str(k),))
            elif isinstance(v, str):
                model.refs.append(Ref(v, f'"{k}": {json.dumps(v)}', len(path), set(path) | {str(k)}))
    elif isinstance(obj, list):
        group = ("json", id(obj))
        for v in obj:
            if isinstance(v, str):
                model.refs.append(Ref(v, json.dumps(v), len(path), set(path), group=group))
                if not is_identifier(v):
                    model.literal_lists.add(group)
            elif isinstance(v, (int, float, bool)) or v is None:
                model.literal_lists.add(group)
            else:
                _json(model, v, path)


NAME = r"[A-Za-z_][\w.\-]*"
CODE_DEFS = [
    re.compile(r"""["'](""" + NAME + r""")["']\s*:"""),                         # dict/object literal key
    re.compile(r"^\s*([A-Za-z_]\w*)\s*(?::[^=]+)?=(?!=)", re.M),                  # assignment
    re.compile(r"\b(?:def|class|function|func|fn)\s+([A-Za-z_]\w*)"),             # definitions
    re.compile(r"""\[\s*["'](""" + NAME + r""")["']\s*\]\s*=(?!=)"""),           # x["k"] = ...
]
CODE_REFS = [
    re.compile(r"""\[\s*["'](""" + NAME + r""")["']\s*\](?!\s*=(?!=))"""),       # x["k"]
    re.compile(r"""\.get\(\s*["'](""" + NAME + r""")["']"""),                    # x.get("k")
]


def _code(model, text):
    for line in text.splitlines():
        for rx in CODE_DEFS:
            for m in rx.finditer(line):
                model.define(m.group(1), line)
        for rx in CODE_REFS:
            for m in rx.finditer(line):
                model.refs.append(Ref(m.group(1), line.strip(), CODE_DEPTH, set()))


def build_model(artifacts, artifact_kv=()):
    """From artifact objects (kind/lang/text); falls back to bare KV pairs
    (an episode recorded before computed fixes existed has no file text)."""
    model = Model()
    for a in artifacts or []:
        kind, text = getattr(a, "kind", ""), getattr(a, "text", "") or ""
        if kind == "json":
            try:
                _json(model, json.loads(text.strip()))
                continue
            except ValueError:
                pass
        if kind == "yaml":
            _yaml(model, text)
        else:
            _code(model, text)
    if not artifacts:
        for kv in artifact_kv:
            path = [re.sub(r"\[\d+\]$", "", p) for p in kv.path.split(".") if p] if kv.path else []
            for p in path:
                model.define(p, p + ":")
            model.define(kv.key, kv.line)
            model.refs.append(Ref(kv.value, kv.line, len(path), set(path) | {kv.key}))
    return model


# --- helpers ----------------------------------------------------------------------

ERRORISH_RE = re.compile(r"\b\w*(?:Error|Exception)\b")


def state_lines(observed_text):
    """What the learner observed, minus error lines and tracebacks (an error
    naming X is evidence X is missing, not that X exists)."""
    out, in_tb = [], False
    for line in (observed_text or "").splitlines():
        if line.startswith("Traceback"):
            in_tb = True
            continue
        if in_tb and line[:1] in (" ", "\t"):
            continue
        in_tb = False
        if ERROR_LINE_RE.search(line) or ERRORISH_RE.search(line):
            continue
        out.append(line)
    return "\n".join(out)


def _mentioned(name, text):
    return re.search(r"(?<![\w.\-/])" + re.escape(name) + r"(?![\w.\-/])", text or "") is not None


def _short(s):
    s = s.strip()
    return s if len(s) <= MAX_LINE else s[:MAX_LINE - 5] + " [...]"


def _sub(line, old, new):
    return re.sub(r"(?<![\w.\-/])" + re.escape(old) + r"(?![\w.\-/])", new, line, count=1)


def _finding(check, recheck, body, refs):
    return {"kind": "computed_fix", "text": f"Computed fix (re-checked: {recheck}): {body}",
            "refs": dict(refs, check=check, checks=[check])}


# --- 1. key mismatch ----------------------------------------------------------------

def key_mismatch_fixes(artifact_kv, observed_kv):
    items = {}
    for o in observed_kv:
        items.setdefault(o.line, set()).add((o.key, o.value))
    out = []
    for a, other in mismatch_pairs(artifact_kv, observed_kv):
        siblings = [k for k in artifact_kv if k.path == a.path]
        fixed = {(other.key if k is a else k.key, k.value) for k in siblings}
        matches = [line for line, pairs in items.items() if fixed <= pairs]
        if not matches:
            continue   # re-check failed: the substitution alone does not make the file agree
        new_line = re.sub(r"^(\s*(?:-\s+)?[\"']?)" + re.escape(a.key), lambda m: m.group(1) + other.key,
                          a.line, count=1)
        where = f"`{a.path}`" if a.path else "the file's top-level"
        n = len(matches)
        recheck = (f"with `{new_line}`, {where} pairs match {n} item{'s' if n != 1 else ''} in the learner's "
                   f"output: `{_short(matches[0])}`")
        out.append(_finding("key_mismatch", recheck,
                            f"in the learner's file, change `{a.line}` to `{new_line}`.",
                            {"old": a.line, "new": new_line, "matches": n}))
    return out


# --- 2. dangling reference + 3. identifiers in error lines ---------------------------------

QUOTED_RE = re.compile(r"""(?<![\w])['"`](""" + NAME + r""")['"`](?![\w])""")
SNAKE_RE = re.compile(r"(?<![\w.\-/])([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)(?![\w.\-/])")


def error_identifiers(error_lines):
    out = []
    for e in error_lines:
        for rx in (QUOTED_RE, SNAKE_RE):
            for m in rx.finditer(e):
                if is_identifier(m.group(1)) and m.group(1) not in out:
                    out.append(m.group(1))
    return out


def loose_error_lines(text):
    """Error-looking lines that quote a name, wherever they sit in the paste.
    The parser only takes errors from transcripts and line starts, so an event
    line pasted under a table (`... "app-dta" not found`) would be lost."""
    return [ln.strip() for ln in (text or "").splitlines() if ERROR_LINE_RE.search(ln) and QUOTED_RE.search(ln)]


def _resolves(model, subs, value, new):
    """Re-check: rebuild the reference list with the substitution applied and
    confirm no reference to `value` is left dangling and `new` is defined."""
    lowered = {k.lower() for k in model.declared()}
    remaining = [r for r in model.refs if r.value == value and r.line not in {o for o, _ in subs}
                 and r.depth == max(x.depth for x in model.refs if x.value == value)]
    return new.lower() in lowered and not remaining


def reference_fixes(model, state_text, error_lines):
    lowered = {k.lower() for k in model.keys}
    defined = model.declared()
    named_in_errors = error_identifiers(error_lines)
    out, fixed_values = [], {}
    by_value = {}
    for r in model.refs:
        # An item of a list that also holds non-names (`- localhost` next to `- 127.0.0.1`) is a
        # value, not a pointer to something the file defines (kind upgrade lab: certSANs `localhost`
        # was "fixed" to the nearby key `local`).
        if r.group is not None and r.group in model.literal_lists:
            continue
        if is_identifier(r.value) and (r.depth >= 2) and r.value.lower() not in lowered \
                and not _mentioned(r.value, state_text):
            by_value.setdefault(r.value, []).append(r)
    for value, refs in by_value.items():
        if all(r.declares for r in refs):
            continue   # only ever declared, never pointed at: nothing dangles
        if named_in_errors and not any(_mentioned(value, e) for e in error_lines):
            continue   # the error names what is wrong, and it isn't this
        deepest = max(r.depth for r in refs)
        sel = [r for r in refs if r.depth == deepest]   # a shallower repeat is usually the declaration
        excluded = set().union(*(r.excluded for r in sel))
        # Declared names are a wide net (`image: nginx` ~ `name: nginx-new`), so
        # they count only when the learner's error names the reference.
        pool = defined if any(_mentioned(value, e) for e in error_lines) else model.declared_keys()
        hit = nearest(value, [k for k in pool if k not in excluded])
        if not hit:
            continue
        cand = hit[0]
        subs = []
        for r in sel:
            if r.line not in {o for o, _ in subs}:
                subs.append((r.line, _sub(r.line, value, cand)))
        if not _resolves(model, subs, value, cand):
            continue
        named = [e for e in error_lines if _mentioned(value, e)]
        checks = ["dangling_reference"] + (["error_identifier"] if named else [])
        recheck = (f"`{cand}` is defined in the learner's file (`{_short(defined[cand])}`); `{value}` is "
                   f"not defined in anything they showed" + (f", and their error names `{value}`" if named else ""))
        changes = "; ".join(f"`{o}` to `{n}`" for o, n in subs)
        body = (f"`{value}` is referenced but never defined; the nearest defined name is `{cand}`. "
                f"In the learner's file, change {changes}.")
        f = _finding("dangling_reference", recheck, body, {"old": value, "new": cand, "lines": [o for o, _ in subs]})
        if not named:
            # Nothing the learner observed points at this: it is the file's shape alone. State it as
            # a hypothesis to check, not as verified evidence (LAB-GAP-PROGRAM.md 5.2: a file shows
            # what they wrote; whether it is wrong is for checks and docs to decide).
            f["text"] = ("Possible fix (from the file's shape only; nothing the learner showed confirms it -- "
                         f"check before stating it as the cause; {recheck}): {body}")
        f["refs"]["checks"] = checks
        out.append(f)
        fixed_values[value] = cand
    for ident in error_identifiers(error_lines):
        if ident in fixed_values or ident.lower() in {k.lower() for k in defined} or _mentioned(ident, state_text):
            continue
        hit = nearest(ident, list(defined))
        if not hit:
            continue
        cand = hit[0]
        recheck = (f"`{cand}` is a key in the learner's file (`{_short(defined[cand])}`); `{ident}` is not "
                   f"defined in anything they showed")
        out.append(_finding("error_identifier", recheck,
                            f"the learner's error names `{ident}`, which their file does not define; the nearest "
                            f"real name is `{cand}`. Use `{cand}` (or define `{ident}`).",
                            {"old": ident, "new": cand}))
    return out


def corroborated(finding):
    """Backed by what the learner observed (their error names it, or the re-check
    matched their output), not inferred from the file's shape alone."""
    return finding.get("kind") == "computed_fix" and (
        finding["refs"]["check"] in ("key_mismatch", "error_identifier", "cli_error_token")
        or "error_identifier" in finding["refs"]["checks"])


def compute(artifacts, artifact_kv, observed_kv, observed_text, error_lines):
    """All DD-6-1 computed fixes, each already re-checked."""
    out = key_mismatch_fixes(artifact_kv, observed_kv)
    model = build_model(artifacts, artifact_kv)
    if model.keys:
        out += reference_fixes(model, state_lines(observed_text), error_lines)
    return out
