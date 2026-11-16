"""DD-6 (proposed, flag DIAGNOSIS_CLI_CHECKS): generic command-line checks.

Topic-free (I-DD4, I-DD9). Nothing here knows any tool. It works from three
things every CLI topic shares:

  1. The ARGUMENT-PARSER error grammars of the common parser families (cobra/
     pflag, GNU getopt, argparse, clap, click, git parse-options). An error
     line names the bad token; we find that token in the learner's command.
  2. FLAG CONVENTIONS shared by those families: `--long` vs `-s`, short flags
     bundle (`-tty` == `-t -t -y`), `--flag=value`.
  3. The COURSE TEXT: a learner command that is a near-copy of a command in
     the passages is diffed against it, and flags the course itself uses for
     that tool count as known flags.

Tool knowledge (which flags exist) is OPTIONAL data: vocab/cli/<tool>.json,
generated offline from the tool's own --help by vocab/cli/gen_pack.py. Delete
every pack and the checks still run on (1) and (3). Tool-specific semantics
that no convention covers live in a pack's "rules" list, as data.

The learner's command is NEVER executed -- only tokenized -- so this is safe
for any tool, including ones with side effects.

  check(question, passages) -> [finding]
    finding = {kind: "computed_fix" | "cli_note", text, refs}
"""
import difflib
import glob
import json
import os
import re
import shlex

PACK_DIR = os.path.join(os.path.dirname(__file__), "vocab", "cli")

# Argument-parser error grammars -> (kind, token) extractors. Ordered; first match wins per line.
ERROR_GRAMMARS = [
    # cobra/pflag (kubectl, docker, helm, gh, hugo ...)
    (re.compile(r"unknown shorthand flag: '(?P<ch>.)' in (?P<tok>-\S+)"), "unknown_shorthand"),
    (re.compile(r"unknown flag: (?P<tok>--[\w-]+)"), "unknown_flag"),
    (re.compile(r"flag needs an argument: '?(?P<tok>-[\w-]+)'?"), "needs_argument"),
    (re.compile(r'unknown command "(?P<tok>[^"]+)"'), "unknown_command"),
    # GNU getopt
    (re.compile(r"unrecognized option '(?P<tok>--?[\w-]+)"), "unknown_flag"),
    (re.compile(r"invalid option -- '(?P<ch>.)'"), "unknown_shorthand"),
    (re.compile(r"option '(?P<tok>--[\w-]+)' requires an argument"), "needs_argument"),
    # argparse
    (re.compile(r"unrecognized arguments: (?P<tok>\S+)"), "unknown_flag"),
    # clap
    (re.compile(r"unexpected argument '(?P<tok>[^']+)' found"), "unknown_flag"),
    # click
    (re.compile(r"No such option: (?P<tok>-\S+)"), "unknown_flag"),
    # git parse-options
    (re.compile(r"did you mean `(?P<fix>--[\w-]+)` \(with two dashes\)"), "two_dashes"),
    (re.compile(r"unknown option `(?P<tok>[\w-]+)'"), "unknown_long_bare"),
    (re.compile(r"unknown switch `(?P<ch>.)'"), "unknown_shorthand"),
]
CONT_RE = re.compile(r"\\\s*(?:\n|(?=\s))")          # shell line continuation, also `\ ` pasted inline
PROMPT_RE = re.compile(r"^\s*(?:\S+@\S+:\S*\s?[#$]|\$|PS [^>]*>)\s+")
PROSE_RE = re.compile(r"(?<=[\"'\w;])\s+(?=[A-Z][a-z]+(?:'[a-z]+)? [a-z]+ [a-z]+)")  # "... done\" If you don't"
SIMILAR = 0.75     # token pair this similar (and not equal) = a typo, not the learner's own name
NEAR_COPY = 0.70   # command-level similarity to count as "the course's command"


# ---------------------------------------------------------------- packs

def load_packs(pack_dir=PACK_DIR):
    packs = {}
    for f in sorted(glob.glob(os.path.join(pack_dir, "*.json"))):
        try:
            p = json.load(open(f))
        except Exception:  # noqa: BLE001 -- a broken pack must not break the core
            continue
        for name in [p.get("binary")] + list(p.get("aliases") or []):
            if name:
                packs[name] = p
    return packs


class Flags:
    """Known flags for one command: pack (global + subcommand) + course text."""

    def __init__(self, pack, sub, course_longs):
        g = (pack or {}).get("global") or {}
        s = ((pack or {}).get("subcommands") or {}).get(sub) or {}
        extra = ((pack or {}).get("extra") or {}).get(sub) or []
        self.long = set(g.get("long", [])) | set(s.get("long", [])) | set(extra) | set(course_longs)
        self.short = {**g.get("short", {}), **s.get("short", {})}
        self.values = {**g.get("values", {}), **s.get("values", {})}
        self.from_pack = bool(pack)

    def short_for(self, long_name):
        return next((k for k, v in self.short.items() if v == long_name), None)


# ---------------------------------------------------------------- command extraction

def _join(text):
    return CONT_RE.sub(" ", text or "")


def _tokens(cmd):
    try:
        return shlex.split(cmd, posix=True)
    except ValueError:
        return cmd.split()


def commands_in(text, binaries):
    """Lines (continuations joined, prompts stripped) whose first word is a known
    binary or alias. `binaries` = pack names + names seen in the course text."""
    out = []
    if not binaries:
        return out
    names = "|".join(re.escape(b) for b in sorted(binaries, key=len, reverse=True))
    start = re.compile(rf"(?:^|(?<=[\s>$#`]))(?:{names})\s+[\w-]")
    for line in _join(text).splitlines():
        line = PROMPT_RE.sub("", line)
        m = start.search(line)
        if not m:
            continue
        cmd = line[m.start():].strip().strip("`").strip()
        cmd = PROSE_RE.split(cmd, 1)[0].rstrip()     # OCR lines run on into prose/output
        cmd = re.sub(r"\s{2,}", " ", cmd)             # joined continuations leave runs of spaces
        if len(cmd.split()) >= 2:
            out.append(cmd)
    return out


def _canon(tokens, packs):
    """Replace an alias (k) by its binary (kubectl) so course and learner compare."""
    if tokens and tokens[0] in packs:
        tokens = [packs[tokens[0]]["binary"]] + tokens[1:]
    return tokens


def subcommand(tokens, pack):
    """Longest leading run of non-flag tokens that the pack lists as a subcommand
    ('create deployment' before 'create'); without a pack, the first word."""
    words = []
    for t in tokens[1:]:
        if t.startswith("-"):
            break
        words.append(t)
        if len(words) == 3:
            break
    subs = (pack or {}).get("subcommands") or {}
    for n in range(len(words), 0, -1):
        if " ".join(words[:n]) in subs:
            return " ".join(words[:n])
    return words[0] if words else ""


def course_long_flags(passages_text, binary, packs):
    found = set()
    for c in commands_in(passages_text, set(packs) | {binary}):
        toks = _canon(_tokens(c), packs)
        if toks and toks[0] == binary:
            found |= {t[2:].split("=")[0] for t in toks if re.match(r"^--[A-Za-z][\w-]*", t)}
    return found


# ---------------------------------------------------------------- generic rules

def _single_dash_long(tok, flags):
    """`-tty` where `tty` is a long flag: the parser reads -t -t -y."""
    m = re.match(r"^-([A-Za-z][\w-]+)(=.*)?$", tok)
    if m and len(m.group(1)) > 1 and m.group(1) in flags.long:
        return "--" + m.group(1) + (m.group(2) or "")
    return None


def _merged_flags(tok, flags):
    """`--rm=image=busybox` where `image` is itself a flag: two flags glued by `=`."""
    m = re.match(r"^--([\w-]+)=([\w-]+)=(.+)$", tok)
    if m and m.group(2) in flags.long:
        return f"--{m.group(1)} --{m.group(2)}={m.group(3)}"
    return None


def _nearest_flag(name, flags):
    if not flags.long:
        return None
    best = difflib.get_close_matches(name, sorted(flags.long), n=1, cutoff=0.75)
    return "--" + best[0] if best else None


def _value_as_flag(name, flags):
    """`--wide` where `wide` is a VALUE of some flag (-o wide)."""
    for f, vals in flags.values.items():
        if name in vals:
            s = flags.short_for(f)
            return f"-{s} {name}" if s else f"--{f}={name}"
    return None


def _apply_pack_rules(cmd, error_lines, pack):
    out = []
    for r in (pack or {}).get("rules") or []:
        if r.get("error_re") and not any(re.search(r["error_re"], e) for e in error_lines):
            continue
        if re.search(r["match_re"], cmd):
            fixed = re.sub(r["match_re"], r["replace"], cmd)
            out.append((re.search(r["match_re"], cmd).group(0).strip() or r["match_re"], fixed, r["explain"]))
    return out


# ---------------------------------------------------------------- the check

def _error_lines(text):
    return [ln.strip() for ln in (text or "").splitlines()
            if any(g.search(ln) for g, _ in ERROR_GRAMMARS) or re.search(r"\berror\b|invalid", ln, re.I)]


def _anchor(error_lines):
    """[(kind, token|None, char|None, fix|None)] from the parser error lines."""
    out = []
    for ln in error_lines:
        for rx, kind in ERROR_GRAMMARS:
            m = rx.search(ln)
            if m:
                d = m.groupdict()
                out.append((kind, d.get("tok"), d.get("ch"), d.get("fix")))
                break
    return out


def check_command(cmd, error_lines, passages_text, packs, _recheck=True):
    """One finding per learner command: typo-sized slips against the course's
    near-identical command, then flag-shape problems, then pack rules; the
    corrected command has all of them applied."""
    toks = _canon(_tokens(cmd), packs)
    if not toks:
        return []
    course, typos = _typo_pairs(toks, passages_text, packs)
    work = cmd
    for a, b in typos:
        work = work.replace(a, b, 1)
    wtoks = _canon(_tokens(work), packs)
    binary = wtoks[0]
    pack = packs.get(binary)
    sub = subcommand(wtoks, pack)
    flags = Flags(pack, sub, course_long_flags(passages_text, binary, packs))
    anchors = _anchor(error_lines)
    fixes = []   # (bad, good, why, corroborated)

    for t in wtoks[1:]:
        if t == "--":
            break   # everything after `--` belongs to the program being run
        good = _single_dash_long(t, flags)
        if good:
            hit = any((k == "unknown_shorthand" and tok and tok in t) or (k == "two_dashes" and fix == good.split("=")[0])
                      or (k == "unknown_shorthand" and ch and ch in t[1:]) for k, tok, ch, fix in anchors)
            fixes.append((t, good, f"one dash reads as the one-letter flags "
                          f"{' '.join('-' + c for c in t[1:].split('=')[0])}", hit))
            continue
        good = _merged_flags(t, flags)
        if good:
            fixes.append((t, good, "two flags glued by `=`", False))
            continue
        m = re.match(r"^--([A-Za-z][\w-]*)", t)
        if m and flags.long and m.group(1) not in flags.long:
            name = m.group(1)
            hit = any(k in ("unknown_flag", "unknown_long_bare") and tok and tok.lstrip("-") == name
                      for k, tok, _c, _f in anchors)
            alt = _value_as_flag(name, flags) or _nearest_flag(name, flags)
            if alt and alt.startswith("--"):
                alt += t[len("--" + name):]          # keep the learner's `=value`
            if alt and (hit or flags.from_pack):
                why = (f"`{name}` is a value, not a flag" if _value_as_flag(name, flags)
                       else f"there is no flag `--{name}`; the closest is `{alt}`")
                fixes.append((t, alt, why, hit))
    fixed = work
    for bad, good_cmd, why in _apply_pack_rules(work, error_lines, pack)[:1]:
        fixes.append((bad, None, why, bool(error_lines)))
        fixed = good_cmd
    for bad, good, _w, _h in fixes:
        if good:
            fixed = fixed.replace(bad, good, 1)
    if not fixes and not typos:
        return []

    def _named(tok):   # the parser error names this token
        base = tok.split("=")[0]
        return any((t and t.lstrip("-") == base.lstrip("-")) or (k == "unknown_shorthand" and t and t in tok)
                   for k, t, _c, _f in anchors)
    corroborated = any(h for *_x, h in fixes) or any(_named(a) for a, _b in typos)
    # Re-check (same contract as DD-6-1 computed fixes): the corrected command
    # must pass the same flag rules. If it does not, the fix is not trusted:
    # demote it to a plain note so it can never be elevated as the cause.
    rechecked = True
    if _recheck and fixes:
        rechecked = not any(f["refs"].get("fixes") for f in
                            check_command(fixed, [], passages_text, packs, _recheck=False))
        corroborated = corroborated and rechecked
    # Most important first (the fix the error names), short reasons, no echo of
    # the learner's own command: the evidence line is capped at ~700 chars.
    ordered = sorted(fixes, key=lambda f: not f[3])
    parts = [f"`{b}` -> `{g}` ({w}{'; this is what the error refers to' if h else ''})" if g
             else f"`{b}` ({w})" for b, g, w, h in ordered]
    if typos:
        parts.append("copying slips vs the course's command: " +
                     ", ".join(f"`{x}` -> `{y}`" for x, y in typos))
    head = " ".join(wtoks[:2] if len(wtoks) > 1 else wtoks)
    lead = (f"The learner's `{head}` command: " if fixes else
            f"The learner's `{head}` command differs from the course's: ")
    text = lead + "; ".join(parts) + f". Corrected command: `{fixed}`"
    return [{
        "kind": "computed_fix" if corroborated else "cli_note",
        "text": text,
        "refs": {"check": "cli_error_token" if corroborated else ("cli_flag_shape" if fixes else "cli_source_diff"),
                 "checks": ["cli"], "command": cmd, "fixed": fixed, "tool": binary, "subcommand": sub,
                 "pack": bool(pack), "fixes": [[b, g] for b, g, _w, _h in fixes], "rechecked": rechecked,
                 "course_command": course, "diffs": [list(t) for t in typos]},
    }]


def _intentional(a, b):
    """Differences a learner makes on purpose, not copying slips: renumbered
    names (worker01 -> worker02) and singular/plural resource words."""
    if re.sub(r"\d", "", a) == re.sub(r"\d", "", b):
        return True
    return a.rstrip("s") == b.rstrip("s")


def _imports_course_error(a, b):
    """Never 'correct' the learner toward a course token that is itself the
    flag-shape error (course `-tty` vs learner `--tty`; course `--rm=image=x`
    vs learner `--rm --image=x` is handled by the token split already)."""
    return a.startswith("--") and re.match(r"^-[A-Za-z]", b) is not None and a[2:].split("=")[0] == b[1:].split("=")[0]


def _typo_pairs(toks, passages_text, packs):
    """(course_command, [(learner_token, course_token)]) for typo-sized
    differences against the course's near-identical command. Wholesale changes
    (the learner's own names) are not typos: only SIMILAR-but-unequal pairs."""
    best, best_r = None, 0.0
    for c in commands_in(passages_text, set(packs) | {toks[0]}):
        ct = _canon(_tokens(c), packs)
        if ct[:2] != toks[:2]:
            continue
        r = difflib.SequenceMatcher(None, toks, ct).ratio()
        if r > best_r:
            best, best_r = (c, ct), r
    if not best or best_r < NEAR_COPY:
        return None, []
    course, ct = best
    typos = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, toks, ct).get_opcodes():
        if op == "replace" and (i2 - i1) == (j2 - j1):
            for a, b in zip(toks[i1:i2], ct[j1:j2]):
                if _imports_course_error(a, b):
                    continue
                if not _intentional(a, b) and difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR:
                    typos.append((a, b))
    return course, typos


def course_command_issues(passages_text, packs):
    """The course text itself can carry a mis-transcribed command (OCR/captions).
    Same shape rules, no error needed; reported so the model does not repeat it."""
    out, seen = [], set()
    for c in commands_in(passages_text, set(packs)):
        if c in seen:
            continue
        seen.add(c)
        for f in check_command(c, [], "", packs):
            if f["refs"].get("fixes"):
                out.append({"kind": "cli_note",
                            "text": (f"The course text shows `{c}`, which looks mis-transcribed: "
                                     + "; ".join(f"`{b}` should be `{g}`" for b, g in f["refs"]["fixes"] if g)
                                     + ". Use the corrected form."),
                            "refs": {"check": "cli_course_transcription", "checks": ["cli"], "command": c,
                                     "fixes": f["refs"]["fixes"]}})
    return out


def check(question, passages, packs=None):
    packs = load_packs() if packs is None else packs
    passages_text = "\n".join((p.get("text") or "") if isinstance(p, dict) else str(p) for p in (passages or []))
    binaries = set(packs)
    # tools the course itself uses also count (pack-free path)
    for line in _join(passages_text).splitlines():
        w = PROMPT_RE.sub("", line).strip().strip("`").split(" ", 1)[0]
        if re.fullmatch(r"[a-z][\w.-]{1,20}", w or "") and re.search(r"\s--?[A-Za-z]", line):
            binaries.add(w)
    errors = _error_lines(question)
    findings = []
    for cmd in commands_in(question, binaries):
        findings += check_command(cmd, errors, passages_text, packs)
    if findings:
        findings += course_command_issues(passages_text, packs)
    return findings
