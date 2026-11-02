#!/usr/bin/env python3
"""Unit tests for the diagnosis vertical (DD-3-1, DD-3-3, DD-3-4, DD-3-5;
DD-BACKLOG.md). Fixtures from >= 2 topics (I-DD9 spirit): the 2026-10-12 CKA
Service lab, a Python traceback, and a docker-compose/Django env-var slip.

Needs Flask (routes), so run it in the image:
    docker exec media-worker python3 /app/test_diagnosis_units.py
"""
import json
import os
import shutil
import sqlite3
import tempfile
import unittest

from capabilities.diagnosis import checks
from capabilities.diagnosis.episodes import EpisodeStore, delete_note_episode, note_conversation_key
from capabilities.diagnosis.interpret import EVIDENCE_HEADER, earlier_user_turns, interpret, middle_out
from capabilities.diagnosis.parse import parse

# --- fixtures -----------------------------------------------------------------

SVC = """apiVersion: v1
kind: Service
metadata:
  name: myapp
  labels:
    ENV: demo
spec:
  type: NodePort
  selector:
    ENV: {sel}
  ports:
  - nodePort: 30000
    port: 80
    targetPort: 80"""
LAB_T1 = "is this the same as patching:\n# Example structure based on notes\n" + SVC.replace("{sel}", "demo")
LAB_T2 = """root@ip-10-0-8-76:~# kubectl describe service myapp
root@ip-10-0-8-76:~# wget -qO- http://$NODE_IP:$NODE_PORT

returns nothing"""
LAB_T3 = SVC.replace("{sel}", "myapp") + """

root@ip-10-0-8-76:~# kubectl apply -f clusterIP.yaml
root@ip-10-0-8-76:~# wget -qO- http://$NODE_IP:$NODE_PORT

got nothing!"""
LAB_STATE = """$ kubectl get svc myapp -o jsonpath='{.spec.selector}'
{"ENV":"myapp"}
$ kubectl get pods --show-labels
NAME                     READY   STATUS    LABELS
myapp-6d8f7c9b5-x2k4p    1/1     Running   app=myapp,pod-template-hash=6d8f7c9b5
$ kubectl get endpoints myapp
NAME    ENDPOINTS   AGE
myapp   <none>      3m"""
DAY9 = [{"source_id": "tHAQWLKMTB0", "chunk_index": 12,
         "text": "[13:40] label is ENV equal to demo, right? So, [14:39] Selectors match labels uh ENV demo."}]

PY_TB = """I ran the script and got this:
Traceback (most recent call last):
  File "app.py", line 3, in <module>
    total = sum(prices) / len(prices)
ZeroDivisionError: division by zero
what's wrong?"""

COMPOSE = """```yaml
services:
  web:
    image: mysite:dev
    environment:
      DJANGO_SETTINGS: mysite.settings
```
$ docker compose exec web env
DJANGO_SETTINGS_MODULE=mysite.settings
PATH=/usr/local/bin:/usr/bin
the site still says settings are not configured"""
DJANGO_DOCS = [{"source_id": "vid-django", "chunk_index": 3,
                "text": "then we set DJANGO_SETTINGS_MODULE equal to tutorial.settings in the environment"}]


DESCRIBE = """what do you make of this:
kubectl describe pod/myapp-pod -n default
Name:             myapp-pod
Namespace:        default
Status:           Pending
IP:               10.244.1.4
Init Containers:
  init-myservice:
    Image:          busybox:1.28
    Command:
      sh
      -c
    State:          Running
      Started:      Thu, 15 Oct 2026 17:35:29 +0000
    Ready:          False
  init-mydb:
    State:          Waiting
      Reason:       PodInitializing
    Ready:          False
Events:
  Type    Reason     Age   From               Message
  ----    ------     ----  ----               -------
  Normal  Scheduled  3m7s  default-scheduler  Successfully assigned default/myapp-pod to kind-worker"""

SYSTEMCTL = """my nginx won't start
     Loaded: loaded (/lib/systemd/system/nginx.service; enabled)
     Active: failed (Result: exit-code) since Mon 2026-10-19 10:00:00 UTC; 5s ago
    Process: 1234 ExecStartPre=/usr/sbin/nginx -t (code=exited, status=1/FAILURE)
        CPU: 21ms"""


def g(question, passages=(), key="c1"):
    return {"conversationKey": key, "scope": "note", "question": question, "passages": list(passages)}


def history(*user_turns):
    body = "\n\n".join(f"User: {u}\n\nAssistant: ok" for u in user_turns)
    return f"Recent conversation:\n\n{body}\n\n---\n\nThe following passages ... Question: x"


# --- DD-3-1 parsers -------------------------------------------------------------

class ParseTests(unittest.TestCase):
    def test_yaml_comment_is_not_a_shell_prompt(self):
        p = parse(LAB_T1)
        self.assertEqual(p.commands, [])
        self.assertEqual(len(p.artifacts), 1)
        self.assertIn(("spec.selector", "ENV", "demo"), [(k.path, k.key, k.value) for k in p.artifact_kv()])
        self.assertFalse(p.has_state)

    def test_commands_without_output_are_not_state(self):
        p = parse(LAB_T2)
        self.assertEqual([c.cmd for c in p.commands],
                         ["kubectl describe service myapp", "wget -qO- http://$NODE_IP:$NODE_PORT"])
        self.assertFalse(p.has_state, "'returns nothing' is the learner's prose, not output")

    def test_output_under_a_command_is_observed_state(self):
        p = parse(LAB_STATE)
        self.assertTrue(p.has_state)
        obs = {(k.key, k.value) for k in p.observed_kv()}
        self.assertIn(("app", "myapp"), obs)
        self.assertIn(("ENV", "myapp"), obs)   # JSON printed by a command

    def test_python_traceback(self):
        p = parse(PY_TB)
        self.assertEqual(len(p.tracebacks), 1)
        self.assertTrue(p.tracebacks[0].endswith("ZeroDivisionError: division by zero"))
        self.assertTrue(p.has_state)

    def test_fenced_yaml_and_env_output(self):
        p = parse(COMPOSE)
        self.assertEqual(p.artifacts[0].kind, "yaml")
        self.assertIn(("services.web.environment", "DJANGO_SETTINGS", "mysite.settings"),
                      [(k.path, k.key, k.value) for k in p.artifact_kv()])
        self.assertIn(("DJANGO_SETTINGS_MODULE", "mysite.settings"), [(k.key, k.value) for k in p.observed_kv()])

    def test_json_artifact_and_error_line(self):
        p = parse('{"service": {"selector": {"tier": "web"}}}\nerror: no matching pods')
        self.assertEqual(p.artifacts[0].kind, "json")
        self.assertIn("error: no matching pods", p.errors)

    def test_plain_question(self):
        p = parse("what is a service account?")
        self.assertFalse(p.has_artifact or p.has_state)


class PromptlessOutputTests(unittest.TestCase):
    def test_describe_output_without_a_prompt_is_state(self):
        p = parse(DESCRIBE)
        self.assertTrue(p.has_state)
        self.assertEqual(p.commands[0].cmd, "kubectl describe pod/myapp-pod -n default")
        self.assertEqual(p.artifacts, [], "describe output is not the learner's file")

    def test_status_lines_keep_their_section(self):
        r = interpret(g(DESCRIBE), "")
        self.assertIn("`init-myservice > State: Running`", r["evidence_block"])
        self.assertIn("`init-mydb > Reason: PodInitializing`", r["evidence_block"])
        self.assertNotIn("ask them to paste", r["evidence_block"])

    def test_systemctl_colon_aligned_non_k8s(self):
        r = interpret(g(SYSTEMCTL), "")
        self.assertIn("Active: failed", r["evidence_block"])
        self.assertEqual(r["evidence_block"].count("Active: failed"), 1, "not quoted twice")
        self.assertIn("status=1/FAILURE", r["evidence_block"])

    def test_short_caps_table_is_output_with_status_cells(self):
        q = ("kubectl get pods shows\nNAME   READY   STATUS             RESTARTS   AGE\n"
             "web-0  0/1     CrashLoopBackOff   5          3m\nwhat's wrong?")
        p = parse(q)
        self.assertTrue(p.has_state)
        r = interpret(g(q), "")
        self.assertIn("`web-0 > STATUS: CrashLoopBackOff`", r["evidence_block"])
        self.assertIn("`web-0 > READY: 0/1`", r["evidence_block"])

    def test_yaml_is_still_a_file_not_output(self):
        for text in (LAB_T1, COMPOSE):
            p = parse(text)
            self.assertTrue(p.artifacts)
            self.assertFalse(any(c.cmd == "(pasted output)" for c in p.commands))


# --- DD-3-4 checks --------------------------------------------------------------

class CheckTests(unittest.TestCase):
    def test_same_value_other_key_k8s_lab(self):
        f = checks.same_value_other_key(parse(LAB_T3).artifact_kv(), parse(LAB_STATE).observed_kv())
        self.assertEqual([x["kind"] for x in f], ["same_value_other_key"])
        self.assertIn("spec.selector.ENV: myapp", f[0]["text"])
        self.assertIn("`app`", f[0]["text"])

    def test_same_value_other_key_non_k8s(self):
        p = parse(COMPOSE)
        f = checks.same_value_other_key(p.artifact_kv(), p.observed_kv())
        self.assertEqual(len(f), 1)
        self.assertIn("DJANGO_SETTINGS_MODULE", f[0]["text"])

    def test_shallow_schema_fields_are_not_cross_referenced(self):
        # metadata.name: myapp (depth 1) must not fire against app=myapp
        f = checks.same_value_other_key(parse(SVC.replace("{sel}", "x")).artifact_kv(),
                                        parse(LAB_STATE).observed_kv())
        self.assertEqual(f, [])

    def test_copied_from_example_spoken_transcript(self):
        p = parse(LAB_T1)
        f = checks.copied_from_example(p.artifact_kv(), DAY9, [], "", has_state=False)
        self.assertEqual(len(f), 1)
        self.assertIn("ENV: demo", f[0]["text"])
        self.assertIn("tHAQWLKMTB0", f[0]["text"])

    def test_copied_with_state_requires_value_absent_from_output(self):
        art = parse(LAB_T3).artifact_kv()
        obs = parse(LAB_STATE)
        f = checks.copied_from_example(art, DAY9, obs.observed_kv(), obs.observed_text(), has_state=True)
        self.assertEqual(len(f), 1)
        self.assertIn("likely copied", f[0]["text"])
        seen = parse(LAB_STATE + "\n$ kubectl get pods -l ENV=demo\nNAME  LABELS\nx  ENV=demo")
        self.assertEqual(checks.copied_from_example(art, DAY9, seen.observed_kv(), seen.observed_text(), True), [])

    def test_a_convention_across_sources_is_not_flagged(self):
        both = DAY9 + [{"source_id": "other", "chunk_index": 1, "text": "ENV equal to demo again"}]
        self.assertEqual(checks.copied_from_example(parse(LAB_T1).artifact_kv(), both, [], "", False), [])

    def test_non_k8s_copied_needs_exact_pair(self):
        p = parse(COMPOSE)  # value differs (mysite vs tutorial) -> not a copy
        self.assertEqual(checks.copied_from_example(p.artifact_kv(), DJANGO_DOCS, [], "", False), [])


# --- DD-3-5 interpret --------------------------------------------------------------

class InterpretTests(unittest.TestCase):
    def test_plain_turn_contributes_nothing(self):
        r = interpret(g("what is a service account?", DAY9), "")
        self.assertEqual(r["evidence_block"], "")

    def test_passages_are_never_parsed_as_the_learners_file(self):
        course_yaml = [{"source_id": "s", "chunk_index": 0, "text": SVC.replace("{sel}", "demo") + "\n" + LAB_STATE}]
        self.assertEqual(interpret(g("why does my service fail?", course_yaml), "")["evidence_block"], "")

    def test_attempt_without_state_asks_for_it(self):
        r = interpret(g(LAB_T2), "")
        self.assertTrue(r["evidence_block"].startswith(EVIDENCE_HEADER))
        self.assertIn("ask them to paste the output", r["evidence_block"])

    def test_cross_turn_file_then_output(self):
        r = interpret(g(LAB_STATE, DAY9), history(LAB_T1, LAB_T3))
        kinds = [f["kind"] for f in r["findings"]]
        self.assertIn("same_value_other_key", kinds)
        self.assertIn("copied_from_example", kinds)
        self.assertNotIn("ask them to paste", r["evidence_block"])

    def test_traceback_turn(self):
        r = interpret(g(PY_TB), "")
        self.assertIn("ZeroDivisionError: division by zero", r["evidence_block"])

    def test_block_is_capped(self):
        huge = SVC.replace("{sel}", "myapp") + "\n" + LAB_STATE + "\n" + "\n".join(
            f"error: thing {i} " + "x" * 400 for i in range(40))
        r = interpret(g(huge, DAY9), "")
        self.assertLessEqual(len(r["evidence_block"]), 6000)

    def test_earlier_user_turns(self):
        self.assertEqual(earlier_user_turns(history("first\nline2", "second")), ["first\nline2", "second"])
        self.assertEqual(earlier_user_turns("no prefix"), [])

    def test_middle_out(self):
        s = middle_out("a" * 60 + "b" * 40, 50)
        self.assertTrue(s.startswith("a" * 30) and s.endswith("b" * 15) and "[...]" in s)


# --- DD-3-3 episodes --------------------------------------------------------------

class EpisodeTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.store = EpisodeStore(lambda: self.conn)
        self.store._keep_open = True
        self.store.ensure_table()

    def test_file_beyond_the_window_still_cross_referenced(self):
        interpret(g(LAB_T3, DAY9, key="ep"), "", store=self.store, now=1)
        # next turn shows only the state, with NO recent-conversation prefix
        r = interpret(g(LAB_STATE, DAY9, key="ep"), "", store=self.store, now=2)
        self.assertIn("same_value_other_key", [f["kind"] for f in r["findings"]])

    def test_followup_turn_keeps_the_evidence(self):
        interpret(g(LAB_T3 + "\n" + LAB_STATE, DAY9, key="ep2"), "", store=self.store, now=1)
        r = interpret(g("what should I change?", DAY9, key="ep2"), "", store=self.store, now=2)
        self.assertIn("same_value_other_key", [f["kind"] for f in r["findings"]])
        self.assertEqual(r["evidence_block"].count("A key/value match"), 1, "stated once, not duplicated")

    def test_stale_episode_is_ignored(self):
        interpret(g(LAB_T3 + "\n" + LAB_STATE, DAY9, key="ep4"), "", store=self.store, now=1)
        r = interpret(g("what is a pod?", DAY9, key="ep4"), "", store=self.store, now=1 + 3 * 3600)
        self.assertEqual(r["evidence_block"], "")

    def test_plain_turns_are_not_recorded(self):
        interpret(g("what is a pod?", key="ep3"), "", store=self.store)
        self.assertIsNone(self.store.load("ep3"))


    def test_ddl_matches_artifacts_schema(self):
        import artifacts
        a = sqlite3.connect(":memory:")
        a.executescript(artifacts.SCHEMA)
        self.assertEqual(a.execute("PRAGMA table_info(diagnosis_episodes)").fetchall(),
                         self.conn.execute("PRAGMA table_info(diagnosis_episodes)").fetchall())


# --- Clear chat -----------------------------------------------------------------------

class ClearChatTests(unittest.TestCase):
    """The note chat's Clear button, through the real seam: the substrate's
    artifacts.clear_chat_for_note, with the hook the vertical registers on
    import, on a temp artifacts.db."""

    def setUp(self):
        import artifacts
        from capabilities.diagnosis import routes  # noqa: F401 - registers the hook
        self.artifacts = artifacts
        self._dir = tempfile.mkdtemp()
        self._prev = artifacts.ARTIFACTS_DB
        artifacts.ARTIFACTS_DB = os.path.join(self._dir, "artifacts.db")
        artifacts.init_db()
        self.store = EpisodeStore(artifacts.connect)

    def tearDown(self):
        self.artifacts.ARTIFACTS_DB = self._prev
        shutil.rmtree(self._dir, ignore_errors=True)

    def _attempt(self, note_id):
        key = note_conversation_key(note_id)
        interpret(g(LAB_T3 + "\n" + LAB_STATE, DAY9, key=key), "", store=self.store, now=1)
        return key

    def test_the_vertical_registers_itself_with_the_substrate(self):
        self.assertIn(delete_note_episode, self.artifacts.CHAT_CLEAR_HOOKS)

    def test_clear_removes_the_turns_and_the_episode_together(self):
        key = self._attempt("n1")
        self.artifacts.put_chat_turn({"id": "t1", "noteId": "n1", "role": "user", "content": "x", "at": 1})

        self.assertEqual(self.artifacts.clear_chat_for_note("n1"), {"turns_deleted": 1})

        self.assertEqual(self.artifacts.chat_for_note("n1"), [])
        self.assertIsNone(self.store.load(key, now=1))

    def test_an_uncleared_episode_would_have_leaked_into_the_next_turn(self):
        """Why the episode is part of a clear at all: a plain follow-up with an
        empty Recent-conversation window still gets the earlier evidence."""
        key = self._attempt("n1")
        leaked = interpret(g("what should I change?", DAY9, key=key), "", store=self.store, now=2)
        self.assertIn("same_value_other_key", [f["kind"] for f in leaked["findings"]])

        self.artifacts.clear_chat_for_note("n1")

        clean = interpret(g("what should I change?", DAY9, key=key), "", store=self.store, now=3)
        self.assertEqual(clean["findings"], [])
        self.assertEqual(clean["evidence_block"], "")
        self.assertFalse(clean["has_state"])

    def test_clear_never_reaches_another_conversation(self):
        self._attempt("n1")
        survivors = [self._attempt("n2"), self._attempt("n1-b"),  # a note id extending n1
                     "scope-abc", "corpus-abc", "n1"]              # non-note keys, and the bare id
        for key in survivors[2:]:
            interpret(g(LAB_T3 + "\n" + LAB_STATE, DAY9, key=key), "", store=self.store, now=1)

        self.artifacts.clear_chat_for_note("n1")

        self.assertIsNone(self.store.load(note_conversation_key("n1"), now=1))
        for key in survivors:
            self.assertIsNotNone(self.store.load(key, now=1), key)

    def test_a_stale_episode_is_removed_too(self):
        key = self._attempt("n1")
        self.artifacts.clear_chat_for_note("n1")
        conn = self.artifacts.connect()
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM diagnosis_episodes WHERE conversation_key=?",
                                      (key,)).fetchone()[0], 0)
        conn.close()

    def test_a_note_with_no_episode_clears_fine(self):
        self.assertEqual(self.artifacts.clear_chat_for_note("no-episode"), {"turns_deleted": 0})

    def test_a_database_without_the_table_still_clears_the_turns(self):
        conn = self.artifacts.connect()
        conn.execute("DROP TABLE diagnosis_episodes")
        conn.commit()
        conn.close()
        self.artifacts.put_chat_turn({"id": "t1", "noteId": "n1", "role": "user", "content": "x", "at": 1})
        self.assertEqual(self.artifacts.clear_chat_for_note("n1"), {"turns_deleted": 1})

    def test_a_failed_episode_delete_keeps_the_turns(self):
        key = self._attempt("n1")
        self.artifacts.put_chat_turn({"id": "t1", "noteId": "n1", "role": "user", "content": "x", "at": 1})
        def later_hook_fails(conn, note_id):
            raise RuntimeError("boom")
        self.artifacts.CHAT_CLEAR_HOOKS.append(later_hook_fails)
        self.addCleanup(self.artifacts.CHAT_CLEAR_HOOKS.remove, later_hook_fails)

        with self.assertRaises(RuntimeError):
            self.artifacts.clear_chat_for_note("n1")

        self.assertEqual(len(self.artifacts.chat_for_note("n1")), 1)
        self.assertIsNotNone(self.store.load(key, now=1))


# --- route --------------------------------------------------------------------------

class RouteTests(unittest.TestCase):
    def setUp(self):
        from flask import Flask
        from capabilities.diagnosis import routes
        app = Flask(__name__)
        app.register_blueprint(routes.bp)
        routes._store_if_ready = lambda: None
        self.client = app.test_client()

    def test_ok_and_bad_input(self):
        r = self.client.post("/diagnosis/interpret", json={"grounding": g(LAB_T3 + "\n" + LAB_STATE, DAY9),
                                                            "user_text": ""})
        self.assertEqual(r.status_code, 200)
        self.assertIn("same_value_other_key", json.dumps(r.get_json()["findings"]))
        self.assertEqual(self.client.post("/diagnosis/interpret", json={"user_text": "x"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
