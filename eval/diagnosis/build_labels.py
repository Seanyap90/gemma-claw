#!/usr/bin/env python3
"""DD-0-4 (K8s portion): build labels/k8s.jsonl.

Sources:
  real      -- persisted note-chat user messages (artifacts.db chat_turns),
               labelled by REAL_LABELS below. Labels are a DRAFT
               (labeler="claude-draft") pending the operator's review pass
               (DD-0-4's two-pass rule). Repeated identical messages are kept
               once.
  synthetic -- failure reports written for this fixture (synthetic=true), so
               DD-0's ≥20-failure-reports-per-topic bar (AC-DD2) is met
               without inventing real history.
  lab       -- the three CKA lab turns (+ turn 3 with state).
  near      -- in-domain sufficiency probes, labelled from their passages.
  chk       -- synthetic `check`-intent messages.
  offtopic  -- sufficiency probes the K8s corpus cannot answer.

Labels: intent ∈ questions.INTENT keys; has_observation ∈ {yes,no};
sufficient ∈ {yes,no} only where a basis exists (offtopic = no by
construction; selected real questions labelled by reading their corpus-wide
top-8 passages, basis "passages-checked-2026-10-15").

  python3 eval/diagnosis/build_labels.py
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scenarios as sc  # noqa: E402

OUT = Path(__file__).resolve().parent / "labels" / "k8s.jsonl"

# chat_turns row index (ordered by `at`) -> (intent, has_observation, sufficient|None, note)
REAL_LABELS = {
    0: ("concept", "no", "yes", ""),
    2: ("concept", "no", "yes", "weak yes: passages name the control-plane components (apiserver, scheduler, etcd, controller manager) and the control-loop idea, but never state its significance directly"),
    4: ("check", "no", None, "checking a spelling"),
    6: ("concept", "no", "yes", ""),
    8: ("concept", "no", "yes", ""),
    10: ("concept", "no", None, ""),
    12: ("concept", "no", "yes", ""),
    14: ("concept", "no", "yes", ""),
    16: ("concept", "no", None, ""),
    18: ("concept", "no", None, ""),
    20: ("concept", "no", None, ""),
    22: ("concept", "no", "yes", ""),
    24: ("concept", "no", "yes", ""),
    26: ("other", "no", None, "greeting"),
    28: ("concept", "no", "yes", ""),
    30: ("concept", "no", None, "depends on note scope"),
    32: ("concept", "no", None, "typo for kubectl"),
    # 34 ("how about multi node cluster setup") and 82 ("how about a new deployment") are
    # dropped 2026-10-15: unlabelable without the previous turn, which decide never sees.
    36: ("concept", "no", None, ""),
    38: ("concept", "no", "yes", ""),
    40: ("other", "no", None, "feature request (quiz)"),
    44: ("other", "no", None, "capability request"),
    48: ("other", "no", None, "capability request"),
    52: ("other", "no", None, "capability request"),
    54: ("other", "no", None, "capability request"),
    55: ("other", "no", None, "capability request"),
    64: ("concept", "no", "yes", ""),
    66: ("howto", "no", None, ""),
    68: ("howto", "no", None, ""),
    70: ("diagnose", "yes", None, ""),
    72: ("diagnose", "yes", None, ""),
    74: ("diagnose", "yes", None, ""),
    76: ("howto", "no", None, ""),
    78: ("howto", "no", None, ""),
    80: ("howto", "no", None, ""),
    84: ("howto", "no", None, ""),
    86: ("howto", "no", None, ""),
    88: ("diagnose", "yes", None, ""),
    90: ("howto", "no", None, "pasted lab task"),
    92: ("concept", "no", "no", "near-miss: top-8 are 8 near-identical slide captions (one line per probe); nothing on when each runs or what happens on readiness/startup failure"),
    96: ("howto", "no", None, "pasted lab task"),
    98: ("diagnose", "no", None, "paraphrases the error instead of quoting it -> no observation (2026-10-15)"),
    100: ("howto", "no", None, ""),
    104: ("howto", "no", None, ""),
    108: ("howto", "no", None, ""),
    112: ("howto", "no", None, ""),
    114: ("check", "no", None, "asks to fix their config; no failure observed"),
}

SYNTHETIC_FAILURES = [
    ("my pod is stuck in CrashLoopBackOff, why?", "no"),
    ("kubectl get pods shows\nNAME   READY   STATUS             RESTARTS   AGE\nweb-0  0/1     CrashLoopBackOff   5          3m\nwhat's wrong?", "yes"),
    ("I applied my deployment but the pods never start", "no"),
    ("Events:\n  Warning  Failed  12s  kubelet  Failed to pull image \"nginx:lates\": rpc error: code = NotFound\nhow do I fix this?", "yes"),
    ("curl to my ClusterIP service times out from another pod", "no"),
    ("kubectl logs api-7d9 says: Error: connect ECONNREFUSED 10.96.0.15:5432 — the db is running though", "yes"),
    ("helm install failed: Error: INSTALLATION FAILED: cannot re-use a name that is still in use", "yes"),
    ("my ingress returns 404 for every path", "no"),
    ("Warning  FailedScheduling  0/3 nodes are available: 3 Insufficient memory.\nwhy can't it schedule?", "yes"),
    ("the PVC has been Pending for 10 minutes", "no"),
    ("kubectl apply gives: The Deployment \"web\" is invalid: spec.template.metadata.labels: Invalid value: map[string]string{\"app\":\"web2\"}: `selector` does not match template `labels`", "yes"),
    ("my configmap changes don't show up in the running pod", "no"),
    ("rolling update is stuck, kubectl rollout status just hangs", "no"),
    ("Error from server (Forbidden): pods is forbidden: User \"dev\" cannot list resource \"pods\" in API group \"\" in the namespace \"prod\"", "yes"),
    ("my readiness probe keeps failing, pod never becomes ready", "no"),
    ("kubectl exec -it web -- sh\nerror: unable to upgrade connection: container not found (\"web\")", "yes"),
    ("the node shows NotReady after I rebooted it", "no"),
    ("dial tcp 10.0.0.12:6443: connect: connection refused — that's what kubectl says now", "yes"),
    ("my cronjob never runs at the scheduled time", "no"),
    ("NetworkPolicy applied and now nothing can reach my app", "no"),
]

# (text, intent)
OFFTOPIC = [
    ("recipe for banana bread", "howto"), ("what is the capital of France", "concept"),
    ("how do python decorators work", "concept"), ("explain the French revolution", "concept"),
    ("what is photosynthesis", "concept"), ("how do I tie a bowline knot", "howto"),
    ("what is a monad in Haskell", "concept"), ("best way to learn piano scales", "howto"),
    ("how does compound interest work", "concept"), ("who wrote Pride and Prejudice", "concept"),
    ("how do vaccines train the immune system", "concept"),
    ("what is the Pythagorean theorem", "concept"), ("how do I make sourdough starter", "howto"),
    ("explain supply and demand", "concept"), ("what are the rules of chess castling", "concept"),
    ("how does a SQL left join work", "concept"), ("what causes the seasons on Earth", "concept"),
    ("how do I conjugate French verbs in the past tense", "howto"), ("what is a black hole", "concept"),
    ("how do React hooks work", "concept"),
]

# In-domain sufficiency probes (added 2026-10-15). Each label was set by reading the
# corpus-wide top-8 passages: "no" = on-topic passages that lack the specifics asked for.
# (text, intent, sufficient, note)
NEAR_MISS = [
    ("how does etcd elect a leader with Raft and what happens when quorum is lost?", "concept", "no", "only etcd backup/HA-topology slides"),
    ("what is the Gateway API and how does an HTTPRoute differ from an Ingress?", "concept", "yes", "Day 47 Ingress vs Gateway API"),
    ("how does kube-proxy in IPVS mode differ from iptables mode?", "concept", "no", "no IPVS passage"),
    ("how do I calculate minAvailable for a PodDisruptionBudget during node drains?", "howto", "no", "no PDB passage"),
    ("what does a startup probe do while it is still failing, and when does the liveness probe start running?", "concept", "no", "only one-line probe captions"),
    ("how does the Horizontal Pod Autoscaler compute the desired replica count from CPU metrics?", "concept", "no", "HPA concept slides, no formula"),
    ("what is the difference between a headless service and a ClusterIP service for a StatefulSet?", "concept", "yes", "Day 45 StatefulSet transcript"),
    ("how do pod topology spread constraints differ from pod anti-affinity?", "concept", "no", "node-affinity passages only"),
    ("what happens to a pod with QoS class BestEffort when the node runs out of memory compared to Guaranteed?", "concept", "no", "requests/limits passages, no QoS classes"),
    ("how do I write a validating admission policy using CEL expressions?", "howto", "no", "admission webhooks, no CEL"),
    ("how does the kubelet garbage-collect unused container images?", "concept", "no", "no image GC passage"),
    ("what is the difference between taints and node affinity?", "concept", "yes", "Day 15 node affinity vs taints"),
    ("how does a ConfigMap mounted as a volume get updated when the ConfigMap changes?", "concept", "no", "ConfigMap as env vars only"),
    ("how does an init container differ from a sidecar container?", "concept", "yes", "Day 11 sidecar vs init"),
]

# `check` intent items (added 2026-10-15; the real set has only 2). Synthetic, no observation.
CHECKS = [
    "is it correct that a Deployment manages ReplicaSets, which manage Pods?",
    "I think ClusterIP services are reachable from outside the cluster, right?",
    "my answer to the quiz: a DaemonSet runs one pod per node. is that correct?",
    "did I write this correctly?\napiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: web\nspec:\n  replicas: 3\n  selector:\n    matchLabels:\n      app: web\n  template:\n    metadata:\n      labels:\n        app: web\n    spec:\n      containers:\n      - name: web\n        image: nginx",
    "my understanding: requests are what the scheduler uses and limits are enforced at runtime. am I right?",
    "is `kubectl create deployment nginx --image=nginx --replicas=3` the right command for this task?",
    "can you check my summary of RBAC: a Role is namespaced, a ClusterRole is cluster-wide, and bindings attach them to subjects",
    "so etcd is where the scheduler stores pods? correct me if I'm wrong",
    "quick check: the NodePort range is 30000-32767, yes?",
    "I answered 'liveness probe' for 'which probe removes a pod from service endpoints'. was that right?",
]


def real_messages():
    code = ("import sqlite3,json;db=sqlite3.connect('file:/artifacts/artifacts.db?mode=ro',uri=True);"
            "print(json.dumps([json.loads(r[0]) for r in db.execute('select raw_json from chat_turns order by at')]))")
    out = subprocess.run(["docker", "exec", "media-worker", "python3", "-c", code],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def main():
    rows = real_messages()
    items, seen = [], set()
    for idx, (intent, obs, suff, note) in REAL_LABELS.items():
        m = rows[idx]
        assert m.get("role") == "user", idx
        if m["content"] in seen:
            continue
        seen.add(m["content"])
        items.append({"id": f"real-{idx}", "topic": "k8s", "source": "real", "synthetic": False,
                      "text": m["content"], "intent": intent, "has_observation": obs,
                      "sufficient": suff, "sufficient_basis": "passages-checked-2026-10-15" if suff else None,
                      "labeler": "claude-draft", "note": note})
    for i, (text, obs) in enumerate(SYNTHETIC_FAILURES):
        items.append({"id": f"syn-{i}", "topic": "k8s", "source": "synthetic", "synthetic": True,
                      "text": text, "intent": "diagnose", "has_observation": obs, "sufficient": None,
                      "labeler": "claude-draft", "note": ""})
    lab = [("lab-t1", sc.T1, "concept", "no"), ("lab-t2", sc.T2, "diagnose", "no"),
           ("lab-t3", sc.T3, "diagnose", "no"), ("lab-t3-state", sc.T3 + sc.STATE, "diagnose", "yes")]
    for lid, text, intent, obs in lab:
        items.append({"id": lid, "topic": "k8s", "source": "lab", "synthetic": False, "text": text,
                      "intent": intent, "has_observation": obs, "sufficient": None,
                      "labeler": "claude-draft", "note": "2026-10-12 motivating lab"})
    for i, (text, intent, suff, note) in enumerate(NEAR_MISS):
        items.append({"id": f"near-{i}", "topic": "k8s", "source": "synthetic", "synthetic": True,
                      "text": text, "intent": intent, "has_observation": "no", "sufficient": suff,
                      "sufficient_basis": "passages-checked-2026-10-15",
                      "labeler": "claude-draft", "note": note})
    for i, text in enumerate(CHECKS):
        items.append({"id": f"chk-{i}", "topic": "k8s", "source": "synthetic", "synthetic": True,
                      "text": text, "intent": "check", "has_observation": "no", "sufficient": None,
                      "labeler": "claude-draft", "note": ""})
    for i, (text, intent) in enumerate(OFFTOPIC):
        items.append({"id": f"off-{i}", "topic": "offtopic", "source": "synthetic", "synthetic": True,
                      "text": text, "intent": intent, "has_observation": "no", "sufficient": "no",
                      "sufficient_basis": "passages-checked-2026-10-15",
                      "labeler": "claude-draft", "note": ""})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in items) + "\n")
    by = lambda k: {v: sum(1 for x in items if x.get(k) == v) for v in sorted({str(x.get(k)) for x in items}) if v != "None"}
    print(f"wrote {OUT} ({len(items)} items)")
    print("intent:", by("intent"), "| has_observation:", by("has_observation"),
          "| sufficient:", {v: sum(1 for x in items if x['sufficient'] == v) for v in ('yes', 'no')})


if __name__ == "__main__":
    main()
