"""Case file P0 (eval/runs/harness-research/CASE-FILE-DESIGN.md): parse.facts() reads a paste as facts about
named objects, and the episode store keeps them for the conversation behind DIAGNOSIS_CASE_FILE. The lab
pastes themselves are checked by eval/case_file/extract.py; these cases pin each parser rule."""
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from capabilities.diagnosis import casefile, episodes, flags
from capabilities.diagnosis.episodes import EpisodeStore, delete_note_episode
from capabilities.diagnosis.interpret import interpret
from capabilities.diagnosis.parse import PORT_KEY, facts, parse

DESCRIBE = """Name:                     web
Namespace:                default
Selector:                 app=web
TargetPort:               8080/TCP
Endpoints:                10.0.0.1:8080
Name:                     api
Namespace:                default
Selector:                 app=apis
TargetPort:               80/TCP
Endpoints:
Session Affinity:         None"""


def values(text):
    return {(f.kind, f.name, f.key): f.value for f in facts(text)}


def flag(value):
    return mock.patch.dict(os.environ, {flags.CASE_FILE: value})


class Records(unittest.TestCase):
    def test_repeated_name_starts_a_new_record(self):
        v = values(DESCRIBE)
        self.assertEqual(v[("service", "web", "Selector")], "app=web")
        self.assertEqual(v[("service", "api", "Selector")], "app=apis")
        self.assertEqual(v[("service", "web", "TargetPort")], "8080/TCP")

    def test_empty_value_is_kept(self):
        self.assertEqual(values(DESCRIBE)[("service", "api", "Endpoints")], "")

    def test_nameless_record_takes_the_command_target_only_when_the_keys_agree(self):
        v = values("kubectl describe svc web\nSelector: app=web\nTargetPort: 80/TCP\nEndpoints: 10.0.0.2:80")
        self.assertEqual(v[("service", "web", "TargetPort")], "80/TCP")
        self.assertEqual(values("kubectl describe svc web\nOwner: someone\nColour: blue\nSize: 3"), {})

    def test_nested_sections_and_repeated_keys(self):
        v = values("kubectl describe networkpolicy p\n  PodSelector: app=db\n  Allowing ingress traffic:\n"
                   "    From:\n      PodSelector: app=a\n    From:\n      PodSelector: app=b\n  Policy Types: Ingress")
        self.assertEqual(v[("networkpolicy", "p", "PodSelector")], "app=db")
        self.assertEqual(v[("networkpolicy", "p", "Allowing ingress traffic > From > PodSelector")], "app=a; app=b")

    def test_wrapped_value_continues(self):
        v = values("Name: rs1\nNamespace: default\nLabels:       app=x\n              tier=y\n"
                   "Replicas: 1\nPods Status: 1 Running")
        self.assertEqual(v[("replicaset", "rs1", "Labels")], "app=x,tier=y")

    def test_a_sub_table_header_and_rule_are_not_facts(self):
        v = values("Name: d1\nNamespace: default\nStrategyType: RollingUpdate\nConditions:\n"
                   "  Type          Status  Reason\n  ----          ------  ------\n"
                   "  Available     True    MinimumReplicasAvailable")
        self.assertEqual([k for _, _, k in v if k.startswith("Conditions")], ["Conditions > Available"])

    def test_name_in_a_short_block_is_not_a_record(self):
        self.assertEqual(values("Name:      redis\nAddress 1: 10.0.0.9 redis.local"), {})


class Ports(unittest.TestCase):
    def test_free_text_log_lines(self):
        for line, port in (("[INFO] Listening at: http://0.0.0.0:80 (1)", "80"),
                           ("server listening on :8080", "8080"), ("App running on port 3000", "3000")):
            v = values(f"kubectl logs deployment/api\nstarting\n{line}")
            self.assertEqual(v[("deployment", "api", PORT_KEY)], port, line)

    def test_a_time_is_not_a_port(self):
        self.assertNotIn(("deployment", "api", PORT_KEY),
                         values("kubectl logs deployment/api\njob running at 14:16:36"))

    def test_a_port_with_no_owner_is_dropped(self):
        self.assertEqual(values("server listening on :8080"), {})


class Tables(unittest.TestCase):
    def test_name_column_and_empty_cell(self):
        v = values("NAMESPACE   NAME   CLASS   HOSTS         ADDRESS   PORTS   AGE\n"
                   "default     web    nginx   example.com             80      3h25m")
        self.assertEqual(v[("", "web", "ADDRESS")], "")
        self.assertEqual(v[("", "web", "PORTS")], "80")

    def test_an_event_stream_has_no_objects(self):
        self.assertEqual(values("LAST SEEN   TYPE     REASON    OBJECT\n"
                                "24m         Normal   Pulled    pod/a\n24m         Normal   Started   pod/a"), {})

    def test_same_name_in_unknown_tables_stays_two_objects(self):
        a = facts("NAME   SIZE   OWNER\nweb    1      x")
        b = facts("NAME   COLOUR   OWNER\nweb    red      y")
        self.assertNotEqual([f.ident() for f in a if f.key == "OWNER"], [f.ident() for f in b if f.key == "OWNER"])


class Commands(unittest.TestCase):
    def test_short_answer_is_a_fact(self):
        v = values("kubectl exec deployment/redis -- redis-cli ping\nPONG")
        self.assertEqual(v[("probe", "kubectl exec deployment/redis -- redis-cli ping", "output")], "PONG")

    def test_listed_commands_own_no_output(self):
        v = values("$ kubectl describe svc a\nkubectl describe svc b\nhello there")
        self.assertEqual(v, {})

    def test_further_typed_commands_are_not_output(self):
        self.assertEqual(values('$ A_PATH=$(command -v a)\nB_PATH=$(command -v b)\n'
                                '$ cp "$A_PATH" /tmp\ncp "$B_PATH" /tmp'), {})

    def test_the_learner_talking_is_not_output(self):
        self.assertEqual(values("docker exec -it worker bash\nand then ran all the commands"), {})

    def test_empty_output_needs_a_following_prompt(self):
        v = values("kubectl logs deployment/w --since=30s\nroot@h:~#")
        self.assertEqual(v[("probe", "kubectl logs deployment/w --since=30s", "output")], "")
        self.assertEqual(values("kubectl logs deployment/w --since=30s"), {})

    def test_backslash_continuation(self):
        v = values("$ kubectl logs deployment/w \\\n  --since=1m\n$")
        self.assertIn(("probe", "kubectl logs deployment/w --since=1m", "output"), v)


class Config(unittest.TestCase):
    def test_document_identity(self):
        got = facts("apiVersion: v1\nkind: Service\nmetadata:\n  name: web\nspec:\n  ports:\n  - port: 80\n"
                    "    targetPort: 8080")
        f = next(f for f in got if f.key == "spec.ports.targetPort")
        self.assertEqual((f.kind, f.name, f.value, f.source), ("service", "web", "8080", "file"))

    def test_fragment_with_flags(self):
        v = values("volumes:\n- hostPath:\n    path: /data\n  name: d\ncommand:\n- --data-dir=/x")
        self.assertEqual(v[("fragment", "paste", "volumes.hostPath.path")], "/data")
        self.assertEqual(v[("fragment", "paste", "command.--data-dir")], "/x")

    def test_task_text_and_error_json_are_not_files(self):
        self.assertEqual(values("Create these:\nname: a, image: nginx, replicas: 1\n"
                                "name: b, image: nginx, replicas: 1"), {})
        self.assertEqual(values('Error from server: error when applying patch:\n{"spec":{"port":1}}'), {})

    def test_app_trim_notes_are_not_the_learners(self):
        v = values(DESCRIBE.replace("10.0.0.1:8080", "10.0.0.1:8080 [KnowledgeOS: 2 more lines like this one, "
                                                      "differing only in numbers/ids, collapsed]"))
        self.assertEqual(v[("service", "web", "Endpoints")], "10.0.0.1:8080")


class SecondTopic(unittest.TestCase):
    """Nothing above needs the Kubernetes pack: a service manager, a database and a compose file."""
    def test_non_kubernetes_output(self):
        v = values("$ journalctl -u billing.service\nstarting\nbilling listening on port 5433\n\n"
                   "$ psql -c 'select count(*) from invoices'\n count\n     0\n\n"
                   "NAME      STATE     SINCE\nbilling   running   2d\n\n"
                   "services:\n  billing:\n    ports: 8000\n    image: shop/billing")
        self.assertEqual(v[("", "billing", "STATE")], "running")
        self.assertEqual(v[("probe", "psql -c 'select count(*) from invoices'", "output")], "count; 0")
        self.assertEqual(v[("fragment", "paste", "services.billing.image")], "shop/billing")


class UnnamedConfig(unittest.TestCase):
    TWO = "server:\n  port: 8080\n  host: api\n\nserver:\n  port: 5432\n  host: db"

    def test_two_documents_are_two_objects(self):
        got = [(f.name, f.value) for f in facts(self.TWO) if f.key == "server.port"]
        self.assertEqual(got, [("paste", "8080"), ("paste #2", "5432")])

    def test_a_printed_file_is_named_by_the_command(self):
        got = facts("$ cat compose.yml\nservices:\n  web:\n    image: a\n  db:\n    image: b\n    tag: c")
        self.assertEqual({f.name for f in got}, {"compose.yml"})

    def test_a_printed_env_file_is_its_commands_output(self):
        v = values("$ cat .env\nDB_HOST=localhost\nDB_PORT=5432")
        self.assertEqual(v[("probe", "cat .env", "output")], "DB_HOST=localhost; DB_PORT=5432")


class OtherTools(unittest.TestCase):
    def test_two_word_first_header_and_names_column(self):
        v = values("$ docker ps\nCONTAINER ID   IMAGE        STATUS       NAMES\n"
                   "9f1c2a         shop/web:1   Up 2 hours   web")
        self.assertEqual(v[("", "web", "STATUS")], "Up 2 hours")

    def test_without_any_topic_pack_documents_do_not_merge(self):
        from capabilities.diagnosis import parse as P
        tmp = tempfile.mkdtemp()
        shutil.copy(os.path.join(P.VOCAB_DIR, "core.json"), tmp)
        self.addCleanup(shutil.rmtree, tmp)
        self.addCleanup(P.case_vocabulary.cache_clear)
        with mock.patch.object(P, "VOCAB_DIR", tmp):
            P.case_vocabulary.cache_clear()
            got = facts("kind: A\nmetadata:\n  name: x\nspec:\n  port: 1\n---\n"
                        "kind: B\nmetadata:\n  name: y\nspec:\n  port: 2")
        ports = {f.name: f.value for f in got if f.key == "spec.port"}
        self.assertEqual(ports, {"paste": "1", "paste #2": "2"})


class ParseUnchanged(unittest.TestCase):
    def test_parse_is_independent_of_facts(self):
        before = parse(DESCRIBE)
        facts(DESCRIBE)
        self.assertEqual(before, parse(DESCRIBE))


def g(q, key):
    return {"conversationKey": key, "question": q, "passages": []}


class Store(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.store = EpisodeStore(lambda: self.conn)
        self.store._keep_open = True
        self.store.ensure_table()

    def turn(self, q, key="note-1", now=1):
        return interpret(g(q, key), "", store=self.store, now=now)

    def case(self, key="note-1", now=2):
        return {(c["object"], c["key"]): c for c in self.store.load(key, now=now).case_facts()}

    def test_flag_off_stores_no_case(self):
        with flag(""):
            self.turn(DESCRIBE)
        self.assertEqual(self.store.load("note-1", now=2).case_facts(), [])
        self.assertNotIn('"case"', self.conn.execute("SELECT raw_json FROM diagnosis_episodes").fetchone()[0])

    def test_the_case_file_is_added_last_and_nothing_else_changes(self):
        with flag(""):
            off = [self.turn(q, "note-off")["evidence_block"] for q in (DESCRIBE, "what next?")]
        with flag("facts"):
            on = [self.turn(q, "note-on")["evidence_block"] for q in (DESCRIBE, "what next?")]
        for before, after in zip(off, on):
            self.assertTrue(after.startswith(before))
            self.assertIn(casefile.HEADER, after[len(before):])
        self.assertIn("service api: Selector: app=apis; Endpoints: (empty)", on[1])

    def test_no_facts_means_todays_behaviour(self):
        with flag("facts"):
            self.assertEqual(self.turn("what is a pod?", "note-plain")["evidence_block"], "")

    def test_a_shortened_paste_is_read_in_full(self):
        sent = "kubectl get things\n[... KnowledgeOS omitted 3 lines here ...]"
        full = "NAME   STATE     OWNER\nalpha  running   x\nbeta   crashed   y"
        with flag("facts"):
            casefile.stage("note-1", sent, full, now=1)
            r = self.turn(sent)
            self.assertIn("beta", r["evidence_block"])
            self.assertEqual({c["object"] for c in self.store.load("note-1", now=2).case_facts()}, {"alpha", "beta"})

    def test_latest_wins_with_turn_and_history(self):
        with flag("facts"):
            self.turn(DESCRIBE)
            self.turn("what now?")
            self.turn("kubectl describe svc api\nSelector: app=api\nTargetPort: 80/TCP\nEndpoints: 10.0.0.3:80")
            c = self.case()
        self.assertEqual((c[("api", "Selector")]["value"], c[("api", "Selector")]["turn"]), ("app=api", 3))
        self.assertEqual(c[("api", "Selector")]["history"], [{"value": "app=apis", "turn": 1}])
        self.assertEqual(c[("web", "Selector")]["turn"], 1)

    def test_facts_outlive_the_turn_window(self):
        with flag("facts"):
            self.turn(DESCRIBE)
            for _ in range(episodes.MAX_TURNS + 3):
                self.turn("and then?")
            self.assertEqual(self.case()[("api", "Selector")]["turn"], 1)

    def test_lives_as_long_as_the_conversation(self):
        later = 1 + 48 * 3600
        with flag("facts"):
            self.turn(DESCRIBE, "note-1")
            self.turn(DESCRIBE, "scope-abc")
            self.assertIsNotNone(self.store.load("note-1", now=later))
            self.assertIsNone(self.store.load("scope-abc", now=later), "a reused key keeps the TTL")
        with flag(""):
            self.assertIsNone(self.store.load("note-1", now=later))

    def test_clear_chat_forgets_the_case(self):
        with flag("facts"):
            self.turn(DESCRIBE)
            delete_note_episode(self.conn, "1")
            self.assertIsNone(self.store.load("note-1", now=2))

    def test_a_later_unnamed_document_replaces_nothing(self):
        with flag("facts"):
            self.turn("server:\n  port: 8080\n  host: api")
            self.turn("server:\n  port: 5432\n  host: db")
            got = sorted((c["turn"], c["value"]) for c in self.store.load("note-1", now=2).case_facts()
                         if c["key"] == "server.port")
        self.assertEqual(got, [(1, "8080"), (2, "5432")])

    def test_bounded(self):
        rows = "\n".join(f"item-{i}x   running   1d" for i in range(2000))
        with flag("facts"):
            self.turn("NAME   STATE   AGE\n" + rows)
            self.assertEqual(len(self.store.load("note-1", now=2).case_facts()), episodes.MAX_CASE_FACTS)


class Staging(unittest.TestCase):
    def test_only_the_matching_turn_takes_it_once(self):
        casefile.stage("k", "short", "full text", now=1)
        self.assertIsNone(casefile.take("k", "another message", now=2))
        self.assertIsNone(casefile.take("other", "short", now=2))
        self.assertEqual(casefile.take("k", "short", now=2), "full text")
        self.assertIsNone(casefile.take("k", "short", now=2))

    def test_expires_and_is_bounded(self):
        casefile.stage("k", "short", "full", now=1)
        self.assertIsNone(casefile.take("k", "short", now=2 + casefile.STAGE_TTL_S))
        for i in range(casefile.STAGE_MAX + 5):
            casefile.stage(f"k{i}", "s", "f", now=10 + i)
        self.assertEqual(len(casefile._staged), casefile.STAGE_MAX)
        self.assertFalse(casefile.stage("big", "s", "x" * (casefile.MAX_FULL_CHARS + 1)))

    def test_route(self):
        from flask import Flask
        from capabilities.diagnosis import routes
        app = Flask(__name__)
        app.register_blueprint(routes.bp)
        client = app.test_client()
        body = {"conversationKey": "note-r", "sent": "s", "full": "f"}
        with flag(""):
            self.assertEqual(client.post("/diagnosis/case/paste", json=body).get_json(), {"stored": False})
        with flag("facts"):
            self.assertEqual(client.post("/diagnosis/case/paste", json=body).get_json(), {"stored": True})
            self.assertEqual(client.post("/diagnosis/case/paste", json={"sent": "s"}).status_code, 400)
        self.assertEqual(casefile.take("note-r", "s"), "f")


def entry(name, key, value, turn, kind="service", source="observed", history=(), table=False):
    return {"id": [kind, name, key, source], "kind": kind, "object": name, "key": key, "value": value,
            "turn": turn, "source": source, "history": list(history), "table": table}


class Render(unittest.TestCase):
    def test_one_line_per_object_with_turns_and_changes(self):
        out = casefile.render([entry("web", "Selector", "app=web", 4, history=[{"value": "app=webs", "turn": 1}]),
                               entry("web", "Endpoints", "", 1)])
        self.assertIn("- service web: Selector: app=web (was app=webs at turn 1); Endpoints: (empty) (turn 1) [turn 4]", out)

    def test_the_same_value_written_shorter_is_not_a_change(self):
        out = casefile.render([entry("web", "Port", "80/TCP", 2, history=[{"value": "http 80/TCP", "turn": 1}])])
        self.assertNotIn("was", out.split("\n")[1])

    def test_a_file_older_than_live_output_says_so(self):
        out = casefile.render([entry("web", "spec.port", "1", 1, source="file"), entry("web", "Port", "2", 3)])
        self.assertIn("(the learner's file, pasted before the latest output)", out)

    def test_alike_replicas_share_a_line(self):
        out = casefile.render([entry(f"job-abc123-{s}", "STATUS", "Pending", 1, kind="pod", table=True)
                               for s in ("kx776", "x7nqh")])
        self.assertIn("pod job-abc123-* (2 alike): STATUS: Pending", out)

    def test_budget_keeps_what_the_message_names_and_what_was_inspected(self):
        rows = [entry(f"row{i}", "STATE", "crashed " * 6, 9, table=True) for i in range(200)]
        out = casefile.render(rows + [entry("inspected", "Selector", "a=b", 1),
                                      entry("named", "STATE", "crashed", 1, table=True)], "why is named failing?")
        lines = out.split("\n")[1:]
        self.assertTrue(len(lines) <= casefile.MAX_LINES and len(out) <= casefile.MAX_CHARS)
        self.assertIn("named", lines[0])
        self.assertIn("inspected", lines[1])

    def test_a_list_row_shows_only_if_it_bears_on_something_inspected_or_reports_trouble(self):
        out = casefile.render([entry("web", "Selector", "a=b", 1),
                               entry("web-7f9c-x", "LABELS", "a=b", 1, kind="pod", table=True),
                               entry("other-7f9c-y", "LABELS", "a=c", 1, kind="pod", table=True),
                               entry("batch-1a2b-z", "STATUS", "Failed", 1, kind="pod", table=True)])
        self.assertIn("web-7f9c-x", out)
        self.assertIn("batch-1a2b-z", out)
        self.assertNotIn("other-7f9c-y", out)

    def test_healthy_statuses_are_left_out_unless_they_replaced_something(self):
        self.assertEqual(casefile.render([entry("job", "STATUS", "Running", 1, table=True)]), "")
        out = casefile.render([entry("job", "STATUS", "Running", 2, table=True,
                                     history=[{"value": "Failed", "turn": 1}])])
        self.assertIn("STATUS: Running (was Failed at turn 1)", out)

    def test_description_leads_and_list_columns_fill_up(self):
        rows = [entry("web", k, "v", 1, table=True) for k in ("TYPE", "PORT(S)")]
        out = casefile.render(rows + [entry("web", k, "v", 1) for k in ("Selector", "Endpoints", "TargetPort",
                                                                         "NodePort", "Port")])
        self.assertNotIn("PORT(S)", out)

    def test_failed_commands_are_kept_and_listed_in_turn_order(self):
        probes = [entry(f"cmd {i}", "output", "ok then", i, kind="probe") for i in range(1, 9)]
        out = casefile.render(probes + [entry("cmd bad", "output", "error: no route", 1, kind="probe")])
        lines = out.split("\n")[1:]
        self.assertEqual(len(lines), casefile.MAX_PROBES)
        self.assertIn("cmd bad", lines[0])          # turn 1: kept although newer answers outnumber it
        self.assertEqual([l.split("[turn ")[1] for l in lines], ["1]", "6]", "7]", "8]"])

    def test_noise_keys_are_left_out(self):
        self.assertEqual(casefile.render([entry("web", "AGE", "3d", 1, table=True)]), "")


class Flag(unittest.TestCase):
    def test_values(self):
        for value, parts in (("", set()), ("0", set()), ("rules", set()), ("facts", {"facts"}),
                             ("facts+rules+checklist", {"facts", "rules", "checklist"})):
            with flag(value):
                self.assertEqual(set(flags.case_file()), parts, value)


if __name__ == "__main__":
    unittest.main()
