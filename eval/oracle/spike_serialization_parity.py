#!/usr/bin/env python3
"""P1-0 spike (NITRO-CKO-BACKLOG.md): does json.dumps(ensure_ascii=False,
separators=(',', ':')) reproduce jq's exact bytes for the frontmatter fields
goclaw/tools/_write_memory_entries.sh writes today?

Measurement only -- no production code, no writer is ported here. Runs the
incumbent's own jq invocations (`jq -nc --arg v "$X" '$v'` for title/channel/
summary; `jq -c '.tags // []'` for the tag array) inside the running goclaw
container -- the same binary and container the real writer uses -- and diffs
the bytes against Python's json.dumps under the pinned settings.

Per I-NC42/AC-38: a failure here is a specification finding about the port,
never grounds for loosening the differential AC-23 governs. Writes
eval/smoke/serialization-parity-spike-<date>.md.
"""
import json
import subprocess
from datetime import date, datetime, timezone

CONTAINER = "goclaw"

# Pinned per I-NC42.
DUMPS_KWARGS = {"ensure_ascii": False, "separators": (",", ":")}


def jq_scalar(value: str) -> str:
    """Reproduces: jq -nc --arg v "$X" '$v'  (title/channel/summary)."""
    out = subprocess.run(
        ["docker", "exec", CONTAINER, "jq", "-nc", "--arg", "v", value, "$v"],
        capture_output=True, check=True,
    )
    return out.stdout.decode("utf-8").rstrip("\n")


def jq_tags(tags: list) -> str:
    """Reproduces: printf '%s' "$GEN" | jq -c '.tags // []'."""
    gen = json.dumps({"tags": tags})
    out = subprocess.run(
        ["docker", "exec", "-i", CONTAINER, "jq", "-c", ".tags // []"],
        input=gen.encode("utf-8"), capture_output=True, check=True,
    )
    return out.stdout.decode("utf-8").rstrip("\n")


def py_scalar(value: str) -> str:
    return json.dumps(value, **DUMPS_KWARGS)


def py_tags(tags: list) -> str:
    return json.dumps(tags, **DUMPS_KWARGS)


SCALAR_CASES = [
    ("non-ASCII title", "日本語のタイトル — café résumé"),
    ("embedded quotes and backslashes",
     'He said "hello\\world" and a literal \\backslash\\ too'),
    ("summary with a newline",
     "First line of the summary.\nSecond line, more detail."),
]

ARRAY_CASES = [
    ("multi-tag array", ["kubernetes", "cronjob", "networking"]),
    ("empty tag array", []),
]


def main():
    rows = []

    for label, value in SCALAR_CASES:
        jq_out = jq_scalar(value)
        py_out = py_scalar(value)
        rows.append({
            "case": label, "kind": "scalar", "input": value,
            "jq": jq_out, "py": py_out, "match": jq_out == py_out,
        })

    for label, value in ARRAY_CASES:
        jq_out = jq_tags(value)
        py_out = py_tags(value)
        rows.append({
            "case": label, "kind": "array", "input": value,
            "jq": jq_out, "py": py_out, "match": jq_out == py_out,
        })

    n_total = len(rows)
    n_match = sum(1 for r in rows if r["match"])
    verdict = "PARITY ACHIEVED" if n_match == n_total else "PARITY FAILED"

    print(f"Pinned settings: ensure_ascii=False, separators=(',', ':')")
    for r in rows:
        status = "MATCH" if r["match"] else "DIVERGE"
        print(f"  [{status}] {r['case']}")
        if not r["match"]:
            print(f"    jq: {r['jq']!r}")
            print(f"    py: {r['py']!r}")
    print(f"\n=== verdict: {verdict} ({n_match}/{n_total}) ===")

    out_path = f"/home/seanai/gemma-openclaw/eval/smoke/serialization-parity-spike-{date.today()}.md"
    lines = [
        f"# P1-0 serialization-parity spike — {date.today()}",
        "",
        f"**Verdict:** {verdict}",
        f"**Result:** {n_match}/{n_total} cases byte-identical",
        f"**Pinned settings:** `ensure_ascii=False`, `separators=(',', ':')`",
        f"**jq run inside:** `{CONTAINER}` container (jq 1.7.1, the same binary "
        f"`_write_memory_entries.sh` uses)",
        f"**Recorded (UTC):** {datetime.now(timezone.utc).isoformat()}",
        "",
        "## Per-case outcomes",
        "",
        "| case | kind | match | jq bytes | python bytes |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['case']} | {r['kind']} | {r['match']} | "
            f"`{r['jq']}` | `{r['py']}` |"
        )
    lines += [
        "",
        "## Notes",
        "",
        "- Scalar cases reproduce `jq -nc --arg v \"$X\" '$v'`, the exact "
        "invocation `_write_memory_entries.sh` uses for `title`, `channel` "
        "and `summary`.",
        "- Array cases reproduce `jq -c '.tags // []'`, the exact invocation "
        "used for `tags`.",
        "- A failing case here is a specification finding (I-NC42), not a "
        "porting defect, and is never grounds for loosening AC-23.",
    ]

    with open(out_path, "w") as f:
        f.write("\n".join(lines) + "\n")

    print(f"wrote {out_path}")
    if n_match != n_total:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
