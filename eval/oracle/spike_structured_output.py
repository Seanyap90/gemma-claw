#!/usr/bin/env python3
"""P0-8 spike (NITRO-CKO-BACKLOG.md): does the pinned llama.cpp build honour
JSON-schema-constrained output on /v1/chat/completions' response_format?

Measurement only -- no production code. Fires N attempts with a small schema
and records, per attempt, whether the response parses as JSON and validates
against the schema. Writes eval/smoke/structured-output-spike-<date>.md.
"""
import argparse
import json
import urllib.request
from datetime import date, timezone, datetime

LLAMA_URL = "http://localhost:8080/v1/chat/completions"

SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string"},
        "answer": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
    },
    "required": ["question", "answer", "tags"],
    "additionalProperties": False,
}

PROMPT = (
    "Generate one flashcard about the Kubernetes control plane. "
    "Return an object with a question, an answer, and 1-3 short tags."
)


def call_once(i):
    body = {
        "model": "local-model",
        "messages": [{"role": "user", "content": PROMPT}],
        "temperature": 0.7,
        "seed": i,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "flashcard", "strict": True, "schema": SCHEMA},
        },
    }
    req = urllib.request.Request(
        LLAMA_URL, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read())


def validate(obj):
    if not isinstance(obj, dict):
        return False, "not an object"
    if set(obj.keys()) - {"question", "answer", "tags"}:
        return False, f"extra keys: {set(obj.keys()) - {'question', 'answer', 'tags'}}"
    for k in ("question", "answer", "tags"):
        if k not in obj:
            return False, f"missing key: {k}"
    if not isinstance(obj["question"], str) or not obj["question"]:
        return False, "question not a non-empty string"
    if not isinstance(obj["answer"], str) or not obj["answer"]:
        return False, "answer not a non-empty string"
    if not isinstance(obj["tags"], list) or not (1 <= len(obj["tags"]) <= 3):
        return False, "tags not a list of 1-3 items"
    if not all(isinstance(t, str) for t in obj["tags"]):
        return False, "tags contains a non-string"
    return True, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    args = ap.parse_args()

    rows = []
    for i in range(1, args.n + 1):
        try:
            resp = call_once(i)
        except Exception as e:
            rows.append({"attempt": i, "http_ok": False, "error": str(e)})
            print(f"  attempt {i}: HTTP/transport error: {e}")
            continue

        choice = resp.get("choices", [{}])[0]
        finish_reason = choice.get("finish_reason")
        content = choice.get("message", {}).get("content", "")

        try:
            obj = json.loads(content)
            parse_ok = True
        except json.JSONDecodeError as e:
            obj = None
            parse_ok = False
            parse_err = str(e)

        if parse_ok:
            valid, reason = validate(obj)
        else:
            valid, reason = False, f"JSON parse failed: {parse_err}"

        truncated = finish_reason not in ("stop", None)
        rows.append({
            "attempt": i, "http_ok": True, "finish_reason": finish_reason,
            "truncated": truncated, "parse_ok": parse_ok,
            "schema_valid": valid, "reason": reason if not valid else "",
            "content": content,
        })
        print(f"  attempt {i}: finish={finish_reason} parse={parse_ok} "
              f"valid={valid}{'' if valid else ' (' + reason + ')'}")

    n_total = len(rows)
    n_valid = sum(1 for r in rows if r.get("schema_valid"))
    n_parsed = sum(1 for r in rows if r.get("parse_ok"))
    n_http_ok = sum(1 for r in rows if r.get("http_ok"))

    verdict = ("SUPPORTED (native json_schema, strict)" if n_valid == n_total
               else "PARTIALLY SUPPORTED" if n_valid > 0
               else "NOT SUPPORTED")

    out_path = f"/home/seanai/gemma-openclaw/eval/smoke/structured-output-spike-{date.today()}.md"
    lines = [
        f"# P0-8 structured-output spike — {date.today()}",
        "",
        f"**Endpoint:** `{LLAMA_URL}`, `response_format: json_schema`, `strict: true`",
        f"**Verdict:** {verdict}",
        f"**Result:** {n_valid}/{n_total} schema-valid, {n_parsed}/{n_total} parsed as JSON, "
        f"{n_http_ok}/{n_total} HTTP 200",
        f"**Mechanism used:** OpenAI-compatible `response_format.json_schema` "
        f"(no grammar file constructed by this spike)",
        f"**Recorded (UTC):** {datetime.now(timezone.utc).isoformat()}",
        "",
        "## Per-attempt outcomes",
        "",
        "| attempt | http_ok | finish_reason | truncated | parse_ok | schema_valid | reason |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['attempt']} | {r.get('http_ok')} | {r.get('finish_reason', '')} | "
            f"{r.get('truncated', '')} | {r.get('parse_ok', '')} | "
            f"{r.get('schema_valid', '')} | {r.get('reason', '')} |"
        )
    lines += ["", "## Raw content per attempt", ""]
    for r in rows:
        lines.append(f"**attempt {r['attempt']}:** `{r.get('content', r.get('error', ''))}`")
        lines.append("")

    with open(out_path, "w") as f:
        f.write("\n".join(lines))

    print(f"\n=== verdict: {verdict} ({n_valid}/{n_total} schema-valid) ===")
    print(f"wrote {out_path}")


if __name__ == "__main__":
    main()
