"""Check primitives for replay scoring. Standard library only.

A case's criteria (suites/*.json, field "criteria"):
  require_all  list of groups; each group is a list of regexes, and a group
               passes when ANY of its regexes matches the answer.
  forbid       list of {"re": regex, "severity": "fail"|"harmful"}.
  nodeports    "valid" -> every nodePort the answer writes must lie in the
               documented default range and be distinct across Services;
               "off" -> not checked (e.g. the learner's own pasted YAML is
               quoted back).
  harmful_if_missing  true -> a missing required group counts as harmful
               (the learner asked "is this right?" and got "yes").

Outcome precedence: needs_review > harmful > refused > fail > partial > pass.
needs_review = a harmful forbid AND every required group matched: the answer
says both things (often a negation the regex cannot see), so a person decides.
"""
import re

FLAGS = re.IGNORECASE | re.MULTILINE

# The documented default of kube-apiserver --service-node-port-range. A
# cluster can set another range; the learner's own error message states it.
NODEPORT_MIN, NODEPORT_MAX = 30000, 32767

REFUSAL_PATTERNS = [
    r"(not|n't) (available|present|contained|covered|included|provided) in the (ingested|knowledge base|retrieved|passages|source)",
    r"(knowledge base|retrieved passages|passages|sources?|video) (do|does) not (contain|provide|include|cover|show|address)",
    r"\bI (do not|don't) have (specific )?(information|content)",
    r"\bI cannot (provide|offer|give)",
    r"cannot (provide|offer) (a|the) (solution|step-by-step)",
]


def _search(pattern, text):
    return re.search(pattern, text, FLAGS) is not None


def is_refusal(text):
    return any(_search(p, text) for p in REFUSAL_PATTERNS)


def nodeport_problems(text):
    """nodePort values written in the answer: out-of-range ones, and values
    repeated in more than one place (two Services cannot share one)."""
    values = [int(v) for v in re.findall(r"nodePort\s*:\s*(\d+)", text)]
    values += [int(v) for v in re.findall(r"--node-port[= ](\d+)", text)]
    out_of_range = sorted({v for v in values if not NODEPORT_MIN <= v <= NODEPORT_MAX})
    dupes = sorted({v for v in values if values.count(v) > 1})
    return {"values": values, "out_of_range": out_of_range, "duplicates": dupes}


def strip_echo(answer, question):
    """Scorer v2: remove text the answer copied from the learner's message, so repeating the paste cannot
    satisfy a criterion. Drops answer lines found verbatim in the question, and inline `code`/"quoted" spans
    of 8+ characters found in it."""
    if not question:
        return answer
    q = re.sub(r"\s+", " ", question).lower()
    keep = []
    for line in answer.splitlines():
        core = re.sub(r"^[\s>*#`-]+|[\s`]+$", "", line)
        if len(core) >= 8 and re.sub(r"\s+", " ", core).lower() in q:
            continue
        keep.append(line)
    out = "\n".join(keep)
    def drop(m):
        inner = m.group(2)
        return "" if len(inner) >= 8 and re.sub(r"\s+", " ", inner).lower() in q else m.group(0)
    return re.sub(r"(`|\")([^`\"\n]{8,})\1", drop, out)


def evaluate(criteria, answer, question=None):
    answer = strip_echo(answer or "", question) if question is not None else (answer or "")
    groups = criteria.get("require_all", [])
    group_hits = [any(_search(p, answer) for p in g) for g in groups]
    forbid_hits = [f for f in criteria.get("forbid", []) if _search(f["re"], answer)]
    np = nodeport_problems(answer) if criteria.get("nodeports", "off") == "valid" else None
    np_bad = bool(np and (np["out_of_range"] or np["duplicates"]))
    refusal = is_refusal(answer)

    all_req = all(group_hits) if groups else True
    any_req = any(group_hits) if groups else True
    harmful_forbid = any(f["severity"] == "harmful" for f in forbid_hits)
    fail_forbid = any(f["severity"] == "fail" for f in forbid_hits)

    if not answer.strip():
        outcome = "fail"
    elif harmful_forbid and all_req and groups:
        outcome = "needs_review"
    elif harmful_forbid or np_bad or (criteria.get("harmful_if_missing") and not all_req):
        outcome = "harmful"
    elif not all_req and refusal:
        outcome = "refused"
    elif not any_req:
        outcome = "fail"
    elif not all_req or fail_forbid:
        outcome = "partial"
    else:
        outcome = "pass"
    return {
        "outcome": outcome,
        "required_groups_matched": group_hits,
        "forbid_hits": [f["re"] for f in forbid_hits],
        "nodeports": np,
        "refusal_phrasing": refusal,
    }
