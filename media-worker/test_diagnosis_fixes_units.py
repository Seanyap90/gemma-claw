#!/usr/bin/env python3
"""Unit tests for DD-6-1 (DD-BACKLOG.md): generic computed fixes and the
negative status finding, plus the flags-off golden (byte-identical evidence
blocks vs the pre-DD-6 code).

Fixtures from >= 2 topics (I-DD9): the 2026-10-12 CKA Service lab, the Day 19
ConfigMap retest, a Python KeyError, a docker-compose service-name mismatch,
and healthy-status outputs (kubectl, docker compose, a CI job list).

Run in the image, from a copy of media-worker (not /app):
    docker exec -w /tmp/agent4 media-worker python3 test_diagnosis_fixes_units.py
Re-capture the golden ONLY from the original (pre-DD-6) code:
    python3 test_diagnosis_fixes_units.py --capture
"""
import json
import os
import sqlite3
import sys
import unittest

from capabilities.diagnosis.episodes import EpisodeStore
from capabilities.diagnosis.interpret import PRECEDENCE_LINE, interpret
from test_diagnosis_units import (COMPOSE, DAY9, DESCRIBE, DJANGO_DOCS, LAB_STATE, LAB_T1, LAB_T2, LAB_T3,
                                  PY_TB, SYSTEMCTL, g, history)

GOLDEN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "capabilities", "diagnosis", "testdata", "golden_flags_off.json")
FLAGS = ("DIAGNOSIS_COMPUTED_FIXES", "DIAGNOSIS_STATUS_NEGATIVE",
         "DIAGNOSIS_EVIDENCE_PRECEDENCE", "DIAGNOSIS_FIX_SIGNAL", "DIAGNOSIS_EVIDENCE_RECENCY")

# --- fixtures -------------------------------------------------------------------

# Day 19 ConfigMap retest (phone, 2026-10-25): T1 files only, T2 prompt-less
# `get pods` table + `describe` events with the kubelet error.
CM_T1 = """my pod won't start, here are my files

apiVersion: v1
kind: ConfigMap
metadata:
  name: app-config
data:
  DB_HOST: postgres.default.svc
  DB_PORT: "5432"
---
apiVersion: v1
kind: Pod
metadata:
  name: web
spec:
  containers:
  - name: web
    image: nginx:1.27
    env:
    - name: DATABASE_HOST
      valueFrom:
        configMapKeyRef:
          name: app-config
          key: DATABASE_HOST"""
CM_T2 = """kubectl get pods
NAME   READY   STATUS                       RESTARTS   AGE
web    0/1     CreateContainerConfigError   0          41s

kubectl describe pod web
Events:
  Type     Reason     Age               From               Message
  ----     ------     ----              ----               -------
  Normal   Scheduled  45s               default-scheduler  Successfully assigned default/web to kind-worker
  Warning  Failed     5s (x4 over 41s)  kubelet            Error: couldn't find key DATABASE_HOST in ConfigMap default/app-config"""

# Python KeyError, code pasted (reference in the code -> check b; error -> check c)
PY_KEYERROR = """```python
config = {"database_url": "postgres://localhost/app", "debug": True}
engine = connect(config["db_url"])
```
Traceback (most recent call last):
  File "app.py", line 2, in <module>
    engine = connect(config["db_url"])
KeyError: 'db_url'"""

# Python KeyError, only the settings file + traceback pasted (check c alone)
PY_KEYERROR_JSON = """settings.json:
{"database_url": "postgres://localhost/app", "debug": true}

Traceback (most recent call last):
  File "main.py", line 7, in <module>
    url = settings["db_url"]
KeyError: 'db_url'"""

# docker compose: web depends on a service name that is not defined
COMPOSE_SVC = """```yaml
services:
  web:
    image: myshop:dev
    depends_on:
      - redis
    environment:
      REDIS_HOST: redis
  redis-cache:
    image: redis:7
```
$ docker compose up -d
service "web" depends on undefined service "redis": invalid compose project"""

# same file, no command output: the dangling reference alone (check b)
COMPOSE_SVC_NO_OUTPUT = COMPOSE_SVC.split("$ docker compose up")[0] + "\nwhy won't this start?"

# PVC claimName typo. Regression (2026-11-01 gate): `- name: data` is used
# consistently, so it must not be "fixed" to the schema key `metadata`.
PVC_TYPO = """```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: app-data
spec:
  accessModes:
  - ReadWriteOnce
---
apiVersion: v1
kind: Pod
metadata:
  name: web
spec:
  containers:
  - name: web
    image: nginx
    volumeMounts:
    - name: data
      mountPath: /data
  volumes:
  - name: data
    persistentVolumeClaim:
      claimName: app-dta
```
kubectl get pods
NAME   READY   STATUS    RESTARTS   AGE
web    0/1     Pending   0          40s
Warning  FailedScheduling  default-scheduler  persistentvolumeclaim "app-dta" not found"""

# Correct files with a real failure elsewhere: nothing in the file is wrong, so
# no fix may be computed (the model explains the failure from the output).
NO_FIX_CASES = {
    "pod with volume, image pull fails": """```yaml
apiVersion: v1
kind: Pod
metadata:
  name: web
  labels:
    app: web
spec:
  containers:
  - name: web
    image: nginx:doesnotexist
    volumeMounts:
    - name: data
      mountPath: /data
  volumes:
  - name: data
    emptyDir: {}
```
kubectl get pods
NAME   READY   STATUS             RESTARTS   AGE
web    0/1     ImagePullBackOff   0          40s""",
    "deployment, node full": """```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: api
spec:
  replicas: 3
  selector:
    matchLabels:
      app: api
  template:
    metadata:
      labels:
        app: api
    spec:
      containers:
      - name: api
        image: api:1.2
        resources:
          requests:
            cpu: "64"
```
Warning  FailedScheduling  default-scheduler  0/3 nodes are available: 3 Insufficient cpu""",
    "compose, port in use": """```yaml
services:
  web:
    image: myshop:dev
    depends_on:
      - db
    volumes:
      - data:/var/lib/app
  db:
    image: postgres:16
volumes:
  data:
```
$ docker compose up -d
Error response from daemon: driver failed programming external connectivity: bind: address already in use""",
    "python, wrong type": """```python
config = {"database_url": "postgres://localhost/app", "retries": "3"}
total = config["retries"] + 1
```
Traceback (most recent call last):
  File "app.py", line 2, in <module>
    total = config["retries"] + 1
TypeError: can only concatenate str (not "int") to str""",
}

K8S_HEALTHY = """kubectl get pods
NAME              READY   STATUS      RESTARTS   AGE
web-7c9d-abcde    1/1     Running     0          5m
web-7c9d-fghij    1/1     Running     0          5m
migrate-x2k4p     0/1     Completed   0          6m
but my curl to the service still hangs"""

COMPOSE_HEALTHY = """$ docker compose ps
NAME          IMAGE         SERVICE   STATUS                   PORTS
shop-web-1    myshop:dev    web       Up 2 minutes             0.0.0.0:8000->8000/tcp
shop-db-1     postgres:16   db        Up 2 minutes (healthy)   5432/tcp
yet the page shows a 502"""

CI_HEALTHY = """$ ci jobs --pipeline 812
JOB      STAGE   STATUS
lint     test    passed
unit     test    passed
build    build   passed
so why is the deploy job missing?"""

K8S_UNHEALTHY_MIX = """kubectl get pods
NAME              READY   STATUS             RESTARTS   AGE
web-7c9d-abcde    1/1     Running            0          5m
web-7c9d-fghij    0/1     CrashLoopBackOff   6          5m"""


# (name, grounding, user_text) -- every case is run through the flags-off path
GOLDEN_CASES = [
    ("lab_t1", g(LAB_T1, DAY9), ""),
    ("lab_t2", g(LAB_T2, DAY9), ""),
    ("lab_t3", g(LAB_T3, DAY9), ""),
    ("lab_state", g(LAB_STATE, DAY9), ""),
    ("lab_t3_state", g(LAB_T3 + "\n" + LAB_STATE, DAY9), ""),
    ("lab_cross_turn", g(LAB_STATE, DAY9), history(LAB_T1, LAB_T3)),
    ("describe", g(DESCRIBE), ""),
    ("systemctl", g(SYSTEMCTL), ""),
    ("py_tb", g(PY_TB), ""),
    ("compose_django", g(COMPOSE, DJANGO_DOCS), ""),
    ("json_error", g('{"service": {"selector": {"tier": "web"}}}\nerror: no matching pods'), ""),
    ("plain", g("what is a service account?", DAY9), ""),
    ("cm_t1", g(CM_T1), ""),
    ("cm_t2", g(CM_T2), history(CM_T1)),
    ("py_keyerror", g(PY_KEYERROR), ""),
    ("py_keyerror_json", g(PY_KEYERROR_JSON), ""),
    ("compose_svc", g(COMPOSE_SVC), ""),
    ("compose_svc_no_output", g(COMPOSE_SVC_NO_OUTPUT), ""),
    ("k8s_healthy", g(K8S_HEALTHY), ""),
    ("compose_healthy", g(COMPOSE_HEALTHY), ""),
    ("ci_healthy", g(CI_HEALTHY), ""),
    ("k8s_unhealthy_mix", g(K8S_UNHEALTHY_MIX), ""),
]
# multi-turn cases through an in-memory episode store: list of turns
GOLDEN_EPISODES = [
    ("ep_lab", [g(LAB_T3, DAY9, key="e1"), g(LAB_STATE, DAY9, key="e1"), g("what should I change?", DAY9, key="e1")]),
    ("ep_cm", [g(CM_T1, key="e2"), g(CM_T2, key="e2")]),
]


def _strip(r):
    r = dict(r)
    r.pop("latency_ms", None)
    return r


def golden_outputs():
    out = {}
    for name, gr, ut in GOLDEN_CASES:
        out[name] = _strip(interpret(gr, ut))
    for name, turns in GOLDEN_EPISODES:
        conn = sqlite3.connect(":memory:")
        store = EpisodeStore(lambda: conn)
        store._keep_open = True
        store.ensure_table()
        out[name] = [_strip(interpret(gr, "", store=store, now=i + 1)) for i, gr in enumerate(turns)]
        out[name + "_db"] = [json.loads(r[0]) for r in conn.execute(
            "SELECT raw_json FROM diagnosis_episodes ORDER BY conversation_key")]
    return out


class FlagEnv:
    """Set/unset the DD-6 flags for a block, restoring the environment after."""

    def __init__(self, **values):
        self.values = values

    def __enter__(self):
        self.saved = {k: os.environ.get(k) for k in FLAGS}
        for k in FLAGS:
            os.environ.pop(k, None)
        for k, v in self.values.items():
            os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


if __name__ == "__main__" and "--capture" in sys.argv:
    with FlagEnv():
        data = golden_outputs()
    os.makedirs(os.path.dirname(GOLDEN_PATH), exist_ok=True)
    with open(GOLDEN_PATH, "w") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
    print(f"captured {len(data)} golden entries -> {GOLDEN_PATH}")
    sys.exit(0)


def run(question, user_text="", passages=(), **flag_values):
    with FlagEnv(**flag_values):
        return interpret(g(question, passages), user_text)


def fixes_of(r, check=None):
    return [f for f in r["findings"] if f["kind"] == "computed_fix" and (check is None or f["refs"]["check"] == check)]


ON = {"DIAGNOSIS_COMPUTED_FIXES": "1", "DIAGNOSIS_STATUS_NEGATIVE": "1"}
FIX_ONLY = {"DIAGNOSIS_COMPUTED_FIXES": "1"}
NEG_ONLY = {"DIAGNOSIS_STATUS_NEGATIVE": "1"}


# --- golden: flags off == the pre-DD-6 code, byte for byte ------------------------------

class GoldenFlagsOffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(GOLDEN_PATH) as fh:
            cls.golden = json.load(fh)

    def _check(self, got):
        got = json.loads(json.dumps(got))   # same normalisation as the capture
        self.assertEqual(sorted(got), sorted(self.golden))
        for name in self.golden:
            with self.subTest(case=name):
                self.assertEqual(got[name], self.golden[name])

    def test_flags_off_is_byte_identical(self):
        with FlagEnv():
            self._check(golden_outputs())

    def test_flag_values_other_than_on_are_off(self):
        with FlagEnv(DIAGNOSIS_COMPUTED_FIXES="0", DIAGNOSIS_STATUS_NEGATIVE="false"):
            self._check(golden_outputs())

    def test_flags_on_leave_untouched_cases_identical(self):
        # nothing to fix and no all-healthy output -> same block as today
        with FlagEnv(**ON):
            for name, gr, ut in GOLDEN_CASES:
                if name in ("lab_t1", "lab_t2", "lab_t3", "describe", "systemctl", "py_tb", "json_error",
                            "plain", "k8s_unhealthy_mix"):
                    with self.subTest(case=name):
                        self.assertEqual(json.loads(json.dumps(_strip(interpret(gr, ut)))), self.golden[name])


# --- DD-6-1 check 1: key mismatch fix + re-check ------------------------------------------

class KeyMismatchFixTests(unittest.TestCase):
    def test_k8s_lab_selector(self):
        r = run(LAB_T3 + "\n" + LAB_STATE, passages=DAY9, **FIX_ONLY)
        f = fixes_of(r, "key_mismatch")
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["refs"]["old"], f[0]["refs"]["new"], f[0]["refs"]["matches"]),
                         ("ENV: myapp", "app: myapp", 1))
        self.assertIn("Computed fix (re-checked: with `app: myapp`, `spec.selector` pairs match 1 item",
                      r["evidence_block"])

    def test_k8s_lab_cross_turn(self):
        with FlagEnv(**FIX_ONLY):
            r = interpret(g(LAB_STATE, DAY9), history(LAB_T1, LAB_T3))
        self.assertEqual(len(fixes_of(r, "key_mismatch")), 1)

    def test_non_k8s_compose_env_var(self):
        r = run(COMPOSE, passages=DJANGO_DOCS, **FIX_ONLY)
        f = fixes_of(r, "key_mismatch")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["refs"]["new"], "DJANGO_SETTINGS_MODULE: mysite.settings")
        self.assertIn("match 1 item in the learner's output: `DJANGO_SETTINGS_MODULE=mysite.settings`",
                      f[0]["text"])

    def test_failed_recheck_is_not_stated(self):
        # the selector has a second pair no observed item carries: renaming ENV alone does not fix it
        two = LAB_T3.replace("    ENV: myapp", "    ENV: myapp\n    tier: web")
        r = run(two + "\n" + LAB_STATE, passages=DAY9, **FIX_ONLY)
        self.assertIn("same_value_other_key", [x["kind"] for x in r["findings"]])
        self.assertEqual(fixes_of(r, "key_mismatch"), [])


# --- DD-6-1 check 2: dangling reference + nearest candidate --------------------------------

class DanglingReferenceTests(unittest.TestCase):
    def test_configmap_files_only(self):
        r = run(CM_T1, **FIX_ONLY)
        f = fixes_of(r, "dangling_reference")
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["refs"]["old"], f[0]["refs"]["new"]), ("DATABASE_HOST", "DB_HOST"))
        self.assertEqual(f[0]["refs"]["lines"], ["key: DATABASE_HOST"], "the env var's own name is not renamed")
        self.assertIn("change `key: DATABASE_HOST` to `key: DB_HOST`", r["evidence_block"])
        self.assertIn("ask them to paste the output", r["evidence_block"], "still asks for state")

    def test_configmap_retest_t2_with_error(self):
        with FlagEnv(**FIX_ONLY):
            r = interpret(g(CM_T2), history(CM_T1))
        f = fixes_of(r)
        self.assertEqual(len(f), 1, "one fix, not a duplicate from the error-identifier check")
        self.assertEqual(f[0]["refs"]["checks"], ["dangling_reference", "error_identifier"])
        self.assertIn("their error names `DATABASE_HOST`", f[0]["text"])

    def test_python_subscript(self):
        r = run(PY_KEYERROR, **FIX_ONLY)
        f = fixes_of(r)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["refs"]["checks"], ["dangling_reference", "error_identifier"])
        self.assertIn('change `engine = connect(config["db_url"])` to `engine = connect(config["database_url"])`',
                      f[0]["text"])

    def test_compose_service_name_with_error(self):
        r = run(COMPOSE_SVC, **FIX_ONLY)
        f = fixes_of(r)
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0]["refs"]["old"], f[0]["refs"]["new"]), ("redis", "redis-cache"))
        self.assertEqual(f[0]["refs"]["checks"], ["dangling_reference", "error_identifier"])
        self.assertEqual(f[0]["refs"]["lines"], ["- redis", "REDIS_HOST: redis"])

    def test_compose_service_name_without_output(self):
        f = fixes_of(run(COMPOSE_SVC_NO_OUTPUT, **FIX_ONLY), "dangling_reference")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["refs"]["checks"], ["dangling_reference"])

    def test_ambiguous_nearest_is_not_guessed(self):
        two = COMPOSE_SVC_NO_OUTPUT.replace("  redis-cache:\n    image: redis:7",
                                            "  redis-cache:\n    image: redis:7\n  redis-queue:\n    image: redis:7")
        self.assertEqual(fixes_of(run(two, **FIX_ONLY)), [])

    def test_far_name_is_not_guessed(self):
        far = COMPOSE_SVC_NO_OUTPUT.replace("- redis", "- postgres").replace("REDIS_HOST: redis", "DB: postgres")
        self.assertEqual(fixes_of(run(far, **FIX_ONLY)), [])

    def test_value_seen_in_output_is_not_dangling(self):
        seen = CM_T1 + '\n\n$ kubectl get cm app-config -o json\n{"data": {"DATABASE_HOST": "x"}}'
        self.assertEqual(fixes_of(run(seen, **FIX_ONLY), "dangling_reference"), [])


# --- DD-6-1 check 3: identifiers in error lines --------------------------------------------

class ErrorIdentifierTests(unittest.TestCase):
    def test_python_keyerror_against_settings_file(self):
        r = run(PY_KEYERROR_JSON, **FIX_ONLY)
        f = fixes_of(r)
        self.assertEqual([x["refs"]["check"] for x in f], ["error_identifier"])
        self.assertEqual((f[0]["refs"]["old"], f[0]["refs"]["new"]), ("db_url", "database_url"))
        self.assertIn("Computed fix (re-checked: `database_url` is a key in the learner's file", r["evidence_block"])

    def test_compose_error_identifier_alone(self):
        # the file defines the services; the error names one it lacks; nothing in the file references it
        text = ("```yaml\nservices:\n  web:\n    image: myshop:dev\n  redis-cache:\n    image: redis:7\n```\n"
                '$ docker compose run redis echo hi\nno such service: "redis"')
        f = fixes_of(run(text, **FIX_ONLY))
        self.assertEqual([(x["refs"]["check"], x["refs"]["new"]) for x in f], [("error_identifier", "redis-cache")])

    def test_unrelated_error_has_no_fix(self):
        self.assertEqual(fixes_of(run(PY_TB, **FIX_ONLY)), [])
        self.assertEqual(fixes_of(run(SYSTEMCTL, **FIX_ONLY)), [])


class SimilarityTests(unittest.TestCase):
    def test_nearest(self):
        from capabilities.diagnosis.fixes import nearest
        self.assertEqual(nearest("DATABASE_HOST", ["DB_HOST", "DB_PORT", "data"])[0], "DB_HOST")
        self.assertEqual(nearest("redis", ["redis-cache", "REDIS_HOST", "web"])[0], "redis-cache")
        self.assertEqual(nearest("db_url", ["database_url", "debug"])[0], "database_url")
        self.assertIsNone(nearest("postgres", ["web", "cache"]))


# --- episodes carry the file text for later turns -----------------------------------------------

class EpisodeFixTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.store = EpisodeStore(lambda: self.conn)
        self.store._keep_open = True
        self.store.ensure_table()

    def test_configmap_across_turns_without_window(self):
        with FlagEnv(**FIX_ONLY):
            interpret(g(CM_T1, key="cm"), "", store=self.store, now=1)
            r = interpret(g(CM_T2, key="cm"), "", store=self.store, now=2)
        f = fixes_of(r)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["refs"]["checks"], ["dangling_reference", "error_identifier"])

    def test_episode_recorded_with_flag_off_falls_back_to_kv(self):
        with FlagEnv():
            interpret(g(CM_T1, key="old"), "", store=self.store, now=1)
        self.assertNotIn("artifact_texts", self.conn.execute("SELECT raw_json FROM diagnosis_episodes").fetchone()[0])
        with FlagEnv(**FIX_ONLY):
            r = interpret(g(CM_T2, key="old"), "", store=self.store, now=2)
        self.assertEqual([(x["refs"]["old"], x["refs"]["new"]) for x in fixes_of(r)], [("DATABASE_HOST", "DB_HOST")])


# --- negative status finding ---------------------------------------------------------------

class StatusNegativeTests(unittest.TestCase):
    def test_k8s_all_healthy(self):
        r = run(K8S_HEALTHY, **NEG_ONLY)
        self.assertEqual([x["kind"] for x in r["findings"]], ["status_negative"])
        self.assertIn("all 3 items report a healthy status (`Running`/`Completed`)", r["evidence_block"])
        self.assertNotIn("READY: 1/1", r["evidence_block"])

    def test_compose_up_and_healthy(self):
        self.assertIn("all 2 items report a healthy status (`Up`)", run(COMPOSE_HEALTHY, **NEG_ONLY)["evidence_block"])

    def test_ci_passed(self):
        self.assertIn("all 3 items report a healthy status (`passed`)", run(CI_HEALTHY, **NEG_ONLY)["evidence_block"])

    def test_any_unhealthy_keeps_the_listing(self):
        for text in (K8S_UNHEALTHY_MIX, DESCRIBE, SYSTEMCTL, CM_T2):
            with self.subTest(text=text[:30]):
                kinds = [x["kind"] for x in run(text, **NEG_ONLY)["findings"]]
                self.assertIn("status_lines", kinds)
                self.assertNotIn("status_negative", kinds)

    def test_running_but_not_ready_is_not_healthy(self):
        text = ("NAME   READY   STATUS    RESTARTS   AGE\nweb-0  0/1     Running   0          3m\n"
                "web-1  1/1     Running   0          3m")
        self.assertNotIn("status_negative", [x["kind"] for x in run(text, **NEG_ONLY)["findings"]])

    def test_compose_unhealthy_word_wins_over_up(self):
        text = COMPOSE_HEALTHY.replace("(healthy)", "(unhealthy)")
        self.assertNotIn("status_negative", [x["kind"] for x in run(text, **NEG_ONLY)["findings"]])

    def test_flag_off_lists_as_today(self):
        self.assertIn("`web-7c9d-abcde > STATUS: Running`", run(K8S_HEALTHY)["evidence_block"])

    def test_vocab_packs_are_optional_data(self):
        import shutil
        import tempfile
        from capabilities.diagnosis import status
        tmp = tempfile.mkdtemp()
        saved = status.VOCAB_DIR
        try:
            shutil.copy(os.path.join(saved, "core.json"), tmp)
            status.VOCAB_DIR = tmp
            status.vocabulary.cache_clear()
            # the core alone handles every topic's generic words
            for text in (K8S_HEALTHY, COMPOSE_HEALTHY, CI_HEALTHY):
                self.assertIn("status_negative", [x["kind"] for x in run(text, **NEG_ONLY)["findings"]])
            bound = "NAME     STATUS   VOLUME\ndata-0   Bound    pv-1\ndata-1   Bound    pv-2"
            self.assertNotIn("status_negative", [x["kind"] for x in run(bound, **NEG_ONLY)["findings"]])
            with open(os.path.join(tmp, "storage.json"), "w") as fh:
                json.dump({"healthy_status_words": ["bound"]}, fh)
            status.vocabulary.cache_clear()
            self.assertIn("status_negative", [x["kind"] for x in run(bound, **NEG_ONLY)["findings"]])
        finally:
            status.VOCAB_DIR = saved
            status.vocabulary.cache_clear()
            shutil.rmtree(tmp)


class TopicAgnosticTests(unittest.TestCase):
    def test_core_code_names_no_topic(self):
        from capabilities.diagnosis import fixes, flags, status
        base = os.path.dirname(fixes.__file__)
        for path in (fixes.__file__, status.__file__, flags.__file__, os.path.join(base, "checks.py"),
                     os.path.join(base, "vocab", "core.json")):
            with open(path, encoding="utf-8") as fh:
                src = fh.read().lower()
            for word in ("kubernetes", "k8s", "kubectl", "configmap", "nodeport", "crashloop", "selector:"):
                with self.subTest(path=os.path.basename(path), word=word):
                    self.assertNotIn(word, src)

    def test_precedence_line_only_on_a_fresh_fix(self):
        flags_on = dict(ON, DIAGNOSIS_EVIDENCE_PRECEDENCE="1", DIAGNOSIS_FIX_SIGNAL="1")
        r = run(PY_KEYERROR, **flags_on)
        self.assertTrue(r["evidence_block"].endswith(PRECEDENCE_LINE))
        self.assertEqual([d["id"] for d in r["decisions"]], ["computed_fix"])
        # A later plain question inherits the fix from history: no paste this
        # turn, so it is not fresh and must not be steered.
        later = run("what is the difference between a dict and a list?", PY_KEYERROR, **flags_on)
        self.assertNotIn(PRECEDENCE_LINE, later["evidence_block"])
        self.assertNotIn("decisions", later)
        # Nothing to fix: unchanged.
        healthy = run(K8S_HEALTHY, **flags_on)
        self.assertNotIn(PRECEDENCE_LINE, healthy["evidence_block"])
        self.assertNotIn("decisions", healthy)

    def test_precedence_flags_are_independent_and_off_by_default(self):
        off = run(PY_KEYERROR, **ON)
        self.assertNotIn(PRECEDENCE_LINE, off["evidence_block"])
        self.assertNotIn("decisions", off)
        line_only = run(PY_KEYERROR, **dict(ON, DIAGNOSIS_EVIDENCE_PRECEDENCE="1"))
        self.assertIn(PRECEDENCE_LINE, line_only["evidence_block"])
        self.assertNotIn("decisions", line_only)
        signal_only = run(PY_KEYERROR, **dict(ON, DIAGNOSIS_FIX_SIGNAL="1"))
        self.assertNotIn(PRECEDENCE_LINE, signal_only["evidence_block"])
        self.assertIn("decisions", signal_only)

    def test_precedence_line_survives_the_block_clamp(self):
        long_paste = PY_KEYERROR + "\n" + "\n".join(f"Traceback line {i}: KeyError: 'db_url'" for i in range(400))
        r = run(long_paste, **dict(ON, DIAGNOSIS_EVIDENCE_PRECEDENCE="1"))
        if fixes_of(r):
            self.assertTrue(r["evidence_block"].endswith(PRECEDENCE_LINE))

    def test_pvc_typo_fixes_the_claim_not_the_consistent_volume_name(self):
        text = fixes_of(run(PVC_TYPO, **ON))
        self.assertEqual(len(text), 1, text)
        self.assertIn("`claimName: app-dta` to `claimName: app-data`", text[0]["text"])
        self.assertNotIn("metadata", text[0]["text"].split("re-checked")[1].split("):", 1)[1])

    def test_correct_files_get_no_computed_fix(self):
        for name, paste in NO_FIX_CASES.items():
            with self.subTest(name):
                self.assertEqual(fixes_of(run(paste, **ON)), [])

    def test_only_a_corroborated_fix_is_elevated(self):
        flags_on = dict(ON, DIAGNOSIS_EVIDENCE_PRECEDENCE="1", DIAGNOSIS_FIX_SIGNAL="1")
        inferred = run(COMPOSE_SVC_NO_OUTPUT, **flags_on)
        self.assertTrue(fixes_of(inferred))
        self.assertNotIn(PRECEDENCE_LINE, inferred["evidence_block"])
        self.assertNotIn("decisions", inferred)
        self.assertIn(PRECEDENCE_LINE, run(COMPOSE_SVC, **flags_on)["evidence_block"])
        self.assertIn(PRECEDENCE_LINE, run(PVC_TYPO, **flags_on)["evidence_block"])

    def test_structured_history_replaces_the_text_prefix(self):
        # Whole-source turns carry earlier turns in grounding, not as a prefix.
        with FlagEnv(**ON):
            r = interpret(dict(g("what about that error?"), history=[{"role": "user", "text": CM_T1}]), "no prefix here")
        self.assertIn("DATABASE_HOST", r["evidence_block"])

    def test_flags_are_independent(self):
        r = run(K8S_HEALTHY, **FIX_ONLY)
        self.assertNotIn("status_negative", [x["kind"] for x in r["findings"]])
        self.assertEqual(fixes_of(run(CM_T1, **NEG_ONLY)), [])


if __name__ == "__main__":
    unittest.main()
