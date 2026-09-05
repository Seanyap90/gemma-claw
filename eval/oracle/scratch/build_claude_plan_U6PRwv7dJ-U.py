#!/usr/bin/env python3
"""Temporary: build an audit-plan.json for U6PRwv7dJ-U using the Claude+Whisper
pilot pass, in the exact schema aggregate_audit.py emits so apply_corrections.py
can consume it unchanged. K=1 (single oracle pass, not a K-run agreement gate).

Corrections were selected by manual review of:
  - the video-analyzer skill's grids (visual chunks cross-check)
  - whisper base transcript (transcript chunks cross-check)
  - the CKO's own chunk text (source of the wrong_span strings)
Only high-confidence, directly-verifiable errors are included.
"""
import json
from pathlib import Path

VIDEO_ID = "U6PRwv7dJ-U"
RUNS_DIR = Path("/home/seanai/gemma-openclaw/eval/runs/oracle") / VIDEO_ID
CHUNKS = json.load(open(f"/tmp/video-analysis-{VIDEO_ID}/chunks.json"))["chunks"]

# Each: (content_type, wrong_span, correct_span, reason, locator)
CORRECTIONS = [
    # === TRANSCRIPT ===
    ("transcript", "my name is PE",
     "my name is Piyush",
     "The presenter's name is Piyush (established across the series).",
     "[00:01]"),
    ("transcript", "in the series CK",
     "in the series CKA",
     "The series is the CKA 2024 certification exam prep series, not 'CK'.",
     "[00:04]"),
    ("transcript", "work aode failure scenarios",
     "worker node failure scenarios",
     "The video is on 'worker node failure' (title/topic confirms). ASR compressed 'worker node' -> 'work aode'.",
     "[00:24]"),
    ("transcript", "K get\n[01:16] notes",
     "k get\n[01:16] nodes",
     "Terminal (visual chunk 2, [01:32]) shows 'k get nodes' with output including 'master Ready ...', not 'notes'.",
     "[01:14]"),
    ("transcript", "pot\n[01:54] topot networking",
     "pod to\n[01:54] pod networking",
     "Standard Kubernetes concept; ASR mis-heard 'pod to pod' as 'pot topot'.",
     "[01:52]"),
    ("transcript", "taga operator",
     "tigera operator",
     "Visual chunk 5 ([02:28]) shows 'tigera-operator' namespace listed in 'k get ns' output.",
     "[02:35]"),
    ("transcript", "Tiga operator",
     "tigera operator",
     "Same namespace name; visual chunk 8 ([03:23]) shows 'tigera-operator-...' pod running.",
     "[03:12]"),
    ("transcript", "10 Calico config list",
     "10-calico.conflist",
     "Visual chunk 11 ([04:37]) shows the file listed as '10-calico.conflist' (JSON conflist file).",
     "[04:19]"),
    ("transcript", "Calico Cube config",
     "calico-kubeconfig",
     "Visual chunk 11 ([04:37]) shows the file listed as 'calico-kubeconfig' next to 10-calico.conflist.",
     "[04:23]"),
    ("transcript", "I'm going to SSS to each",
     "I'm going to SSH to each",
     "Standard SSH; ASR truncated 'SSH' phoneme to 'SSS'. Followed immediately by the actual command 'ssh worker1'.",
     "[05:34]"),
    ("transcript", "we did an overview\n[06:57] of a service called cuet",
     "we did an overview\n[06:57] of a service called kubelet",
     "The service being discussed is kubelet (the Kubernetes node agent). Visual chunks 19/20 show 'kubelet.service - kubelet: The Kubernetes Node Agent'.",
     "[06:54]"),
    ("transcript", "unable\n[11:16] to loog client CA file Etc kubernetes\n[11:19] pki I'm wrong. CT",
     "unable\n[11:16] to load client CA file /etc/kubernetes/pki/IAMWRONG.crt",
     "Visual chunk 22 ([12:00]) shows 'clientCAFile: /etc/kubernetes/pki/IAMWRONG.crt' as the wrong path in kubelet config.yaml.",
     "[11:14]"),
    ("transcript", "sud sudoi config.yml",
     "sudo vi config.yaml",
     "Visual chunk 22 ([12:00]) shows the file as 'config.yaml' 48L, 1108B; command is 'sudo vi config.yaml'.",
     "[11:55]"),
    ("transcript", "pki ca. sort",
     "pki ca.crt",
     "Visual chunk 22 shows 'clientCAFile: /etc/kubernetes/pki/...crt' - the correct filename is 'ca.crt'.",
     "[12:22]"),
    ("transcript", "General CTL commands",
     "journalctl commands",
     "The command being introduced is 'journalctl' (systemd log utility); visual chunk 21 ([10:10]) literally shows 'journalctl -u' typed.",
     "[10:03]"),

    # === VISUAL ===
    ("visual", "10-calico.conflict",
     "10-calico.conflist",
     "Visual chunks 11 and 12 (later frames of the same terminal, [04:37] and [04:56]) render it correctly as '10-calico.conflist'. Chunk 10's 'conflict' is an OCR mistake on the same file.",
     "[04:19]"),
]


def build_plan():
    # Group chunk text by content_type for chunk_matches counting.
    by_type = {"transcript": [], "visual": []}
    for c in CHUNKS:
        by_type[c["content_type"]].append(c.get("text", ""))

    plan = []
    for ct, ws, cs, reason, loc in CORRECTIONS:
        n_match = sum(1 for t in by_type[ct] if ws in t)
        resolvable = n_match == 1 or (n_match > 1 and bool(loc))
        note = ""
        if n_match == 0:
            resolvable, note = False, "wrong_span no longer in any chunk"
        elif n_match > 1 and not loc:
            resolvable, note = False, f"matches {n_match} chunks, no locator"
        plan.append({
            "content_type": ct, "wrong_span": ws, "correct_span": cs,
            "reason": reason, "locator": loc,
            "agreement": "1/1", "status": "active",
            "chunk_matches": n_match, "resolvable": resolvable, "note": note,
        })
    return plan


def main():
    plan = build_plan()
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    out = RUNS_DIR / "audit-plan.json"
    out.write_text(json.dumps(
        {"video_id": VIDEO_ID, "K": 1, "plan": plan, "promotions": [],
         "_oracle": "claude+whisper-base-pilot"}, indent=2))
    print(f"wrote {out}")
    for p in plan:
        flag = "" if p["resolvable"] else f"  [UNRESOLVABLE: {p['note']}]"
        print(f"  {p['content_type']:10} match={p['chunk_matches']}  "
              f"{p['wrong_span'][:50]!r} -> {p['correct_span'][:40]!r}"
              f"  @{p['locator']}{flag}")


if __name__ == "__main__":
    main()
