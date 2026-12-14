"""Case file P2 (eval/runs/harness-research/CASE-FILE-DESIGN.md): the relation engine computes meanings from the
learner's facts with rules that are data. Day 37 itself is checked by eval/case_file/p2_meanings.py; these cases pin
each engine rule, including a second, non-Kubernetes topic (the engine knows shapes, not technologies)."""
import os
import tempfile
import unittest
from unittest import mock

from capabilities.diagnosis import casefile, flags, relations
from capabilities.diagnosis.episodes import merge_case
from capabilities.diagnosis.parse import PORT_KEY, facts


def fact(kind, obj, key, value, turn=1, source="observed", table=False):
    return {"id": [kind, obj, key, source], "kind": kind, "object": obj, "key": key, "value": value,
            "turn": turn, "source": source, "line": "", "history": [], "table": table}


def k8s(**over):
    """A Day-37-shaped cluster: result's selector is wrong, vote's targetPort is wrong, access-redis admits nobody."""
    base = [
        fact("service", "result", "Selector", "app=results"), fact("service", "result", "TargetPort", "80/TCP"),
        fact("service", "vote", "Selector", "app=vote"), fact("service", "vote", "TargetPort", "8080/TCP"),
        fact("service", "redis", "Selector", "app=redis"), fact("service", "redis", "TargetPort", "6379/TCP"),
        fact("pod", "result-547cf7d898-klvhp", "LABELS", "app=result,pod-template-hash=547cf7d898", table=True),
        fact("pod", "vote-687cc6977d-wtmtv", "LABELS", "app=vote,pod-template-hash=687cc6977d", table=True),
        fact("pod", "worker-d579577cc-kx776", "LABELS", "app=worker,pod-template-hash=d579577cc", table=True),
        fact("pod", "redis-8569c9b7bd-m9km8", "LABELS", "app=redis,pod-template-hash=8569c9b7bd", table=True),
        fact("deployment", "vote", PORT_KEY, "80", turn=4),
        fact("deployment", "result", PORT_KEY, "80", turn=4),
        fact("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector", "app=frontend", turn=7),
        fact("networkpolicy", "access-redis", "PodSelector", "app=redis", turn=7),
    ]
    drop = set(over.pop("drop", ()))
    out = [f for f in base if (f["kind"], f["object"], f["key"]) not in drop]
    return out + over.pop("add", [])


def keys(meanings):
    return {(m["rule"], m["subject"], m["value"]) for m in meanings}


class KubernetesPack(unittest.TestCase):
    def test_pack_holds_the_three_rules(self):
        self.assertEqual({r["name"] for r in relations.load_rules()},
                         {"service-selects-pods", "policy-from-selects-pods", "policy-selects-pods",
                          "service-port-reaches-pods"})

    def test_the_three_bugs_are_proved(self):
        self.assertEqual(keys(relations.evaluate(k8s())), {
            ("service-selects-pods", "result", "app=results"),
            ("service-port-reaches-pods", "vote", "8080"),
            ("policy-from-selects-pods", "access-redis", "app=frontend")})

    def test_near_miss_names_the_nearest_label(self):
        m = [m for m in relations.evaluate(k8s()) if m["subject"] == "result"][0]
        self.assertEqual(m["near"], "app=result")
        self.assertIn("pod result-547cf7d898-klvhp with app=result", m["text"])

    def test_no_near_value_lists_the_values_present(self):
        m = [m for m in relations.evaluate(k8s()) if m["subject"] == "access-redis"][0]
        self.assertIsNone(m["near"])
        self.assertIn("redis, result, vote, worker", m["text"])

    def test_port_names_the_object_holding_the_listen_port(self):
        m = [m for m in relations.evaluate(k8s()) if m["subject"] == "vote"][0]
        self.assertEqual((m["value"], m["other"]), ("8080", "80"))
        self.assertIn("deployment vote", m["text"])

    def test_fixed_state_proves_nothing(self):
        fixed = k8s(drop=[("service", "result", "Selector"), ("service", "vote", "TargetPort"),
                          ("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector")],
                    add=[fact("service", "result", "Selector", "app=result", turn=10),
                         fact("service", "vote", "TargetPort", "80/TCP", turn=10),
                         fact("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector",
                              "app=vote; app=worker", turn=10)])
        self.assertEqual(relations.evaluate(fixed), [])

    def test_only_the_failing_alternative_is_reported(self):
        one_bad = k8s(drop=[("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector")],
                      add=[fact("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector",
                                "app=vote; app=workers", turn=8)])
        m = [m for m in relations.evaluate(one_bad) if m["subject"] == "access-redis"]
        self.assertEqual([x["value"] for x in m], ["app=workers"])
        self.assertEqual(m[0]["near"], "app=worker")

    def test_unknown_listen_port_is_silent_not_guessed(self):
        no_port = k8s(drop=[("deployment", "vote", PORT_KEY)])
        self.assertNotIn("vote", {m["subject"] for m in relations.evaluate(no_port)})

    def test_named_port_is_not_compared(self):
        named = k8s(drop=[("service", "vote", "TargetPort")], add=[fact("service", "vote", "TargetPort", "http")])
        self.assertNotIn("vote", {m["subject"] for m in relations.evaluate(named)})

    def test_a_service_selecting_no_pod_gets_no_port_meaning(self):
        # result's selector is broken: its port is unknowable, only the selector is reported
        self.assertEqual({m["rule"] for m in relations.evaluate(k8s()) if m["subject"] == "result"},
                         {"service-selects-pods"})

    def test_no_pod_labels_pasted_means_no_selector_meaning(self):
        bare = [f for f in k8s() if f["kind"] != "pod"]
        self.assertEqual(relations.evaluate(bare), [])

    def test_selector_assembled_from_the_learners_file(self):
        f = k8s(drop=[("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector")],
                add=[fact("networkpolicy", "access-redis", "spec.ingress.from.podSelector.matchLabels.app",
                          "frontend", turn=7, source="file")])
        m = [m for m in relations.evaluate(f) if m["subject"] == "access-redis"][0]
        self.assertEqual(m["value"], "app=frontend")
        self.assertTrue(m["text"].endswith("(in the learner's file)"))

    def test_cluster_output_beats_the_file_on_the_same_turn_and_later_turns_win(self):
        both = k8s(add=[fact("networkpolicy", "access-redis", "spec.ingress.from.podSelector.matchLabels.app",
                             "vote", turn=7, source="file")])
        self.assertIn(("policy-from-selects-pods", "access-redis", "app=frontend"), keys(relations.evaluate(both)))
        later = k8s(add=[fact("networkpolicy", "access-redis", "spec.ingress.from.podSelector.matchLabels.app",
                              "vote", turn=9, source="file")])
        self.assertNotIn("access-redis", {m["subject"] for m in relations.evaluate(later)})

    def test_labels_printed_one_per_line_are_read(self):
        f = k8s(drop=[("pod", "result-547cf7d898-klvhp", "LABELS")],
                add=[fact("pod", "result-547cf7d898-klvhp", "Labels", "app=results\npod-template-hash=547cf7d898")])
        self.assertNotIn("result", {m["subject"] for m in relations.evaluate(f)})

    def test_through_parsed_paste(self):
        """End to end from the parser: a describe with a broken selector next to a labelled pod list."""
        text = ("kubectl describe svc api\nName:              api\nSelector:          app=apis\n"
                "TargetPort:        80/TCP\nEndpoints:\n\nkubectl get pods --show-labels\n"
                "NAME                   READY   STATUS    RESTARTS   AGE   LABELS\n"
                "api-6d4cf56db6-x2x9z   1/1     Running   0          5m    app=api,pod-template-hash=6d4cf56db6\n")
        merged = merge_case({}, facts(text), 1)["facts"]
        m = relations.evaluate(merged)
        self.assertEqual(keys(m), {("service-selects-pods", "api", "app=apis")})
        self.assertEqual(m[0]["near"], "app=api")


class Holds(unittest.TestCase):
    def holds(self, facts, rules=None):
        return {(m["rule"], m["subject"], m["value"]) for m in relations.evaluate(facts, rules, holds=True)
                if m.get("holds")}

    def test_off_by_default(self):
        self.assertFalse(any(m.get("holds") for m in relations.evaluate(k8s())))

    def test_only_objects_with_a_broken_relation_get_holds_lines(self):
        self.assertEqual(self.holds(k8s()), {
            ("service-selects-pods", "vote", "app=vote"),            # vote's port is broken
            ("policy-selects-pods", "access-redis", "app=redis")})   # its from-selector is broken
        # redis: nothing broken -> no line, though both its relations hold

    def test_a_correct_policy_target_is_stated_as_correct(self):
        line = [m for m in relations.evaluate(k8s(), holds=True)
                if m.get("holds") and m["subject"] == "access-redis"][0]["text"]
        self.assertIn("applies to app=redis, which matches pod redis-8569c9b7bd-m9km8", line)
        self.assertIn("leave it", line)

    def test_fixed_state_has_no_holds_lines(self):
        fixed = k8s(drop=[("service", "result", "Selector"), ("service", "vote", "TargetPort"),
                          ("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector")],
                    add=[fact("service", "result", "Selector", "app=result", turn=10),
                         fact("service", "vote", "TargetPort", "80/TCP", turn=10),
                         fact("networkpolicy", "access-redis", "Allowing ingress traffic > From > PodSelector",
                              "app=vote; app=worker", turn=10)])
        self.assertEqual(relations.evaluate(fixed, holds=True), [])

    def test_many_targets_are_capped(self):
        many = k8s(add=[fact("pod", f"vote-687cc6977d-x{i}", "LABELS", "app=vote", table=True) for i in range(5)])
        line = [m for m in relations.evaluate(many, holds=True) if m.get("holds") and m["subject"] == "vote"][0]
        self.assertIn("and 3 more", line["text"])

    def test_render_groups_each_object_broken_first(self):
        lines = relations.render(relations.evaluate(k8s(), holds=True))
        i_broken = next(i for i, l in enumerate(lines) if "access-redis admits traffic only" in l)
        i_holds = next(i for i, l in enumerate(lines) if "access-redis applies to" in l)
        self.assertEqual(i_holds, i_broken + 1)

    def test_flag_part(self):
        with mock.patch.dict(os.environ, {flags.CASE_FILE: "facts+rules+holds"}):
            self.assertEqual(flags.case_file(), {"facts", "rules", "holds"})
        block = casefile.render(k8s(), "", rules=True, holds=True)
        self.assertIn("this part is correct", block)
        self.assertNotIn("this part is correct", casefile.render(k8s(), "", rules=True))


class SecondTopic(unittest.TestCase):
    """A reverse proxy, not Kubernetes: the rules below are data the engine has never seen."""
    RULES = [
        {"name": "router-selects-containers", "relation": "match",
         "subject": {"kind": "router", "keys": ["rule labels"]},
         "target": {"kind": "container", "keys": ["labels"]},
         "say": "{subject_kind} {subject} routes to {value}, but no {target_kind} has those labels",
         "say_near": "; nearest: {target_kind} {near_object} with {near}",
         "say_present": "; {target_kind} {label} labels: {present}"},
        {"name": "upstream-port-is-listened", "relation": "equal", "normalize": "port",
         "subject": {"kind": "upstream", "keys": ["server port"]},
         "target": {"keys": ["listens on port"]},
         "say": "{subject_kind} {subject} sends to port {value}, but {holder_kind} {holder} listens on {other}"},
    ]

    def proxy(self):
        return [fact("upstream", "api", "server port", "8000", source="file"),
                fact("container", "api", PORT_KEY, "8080", turn=2),
                fact("container", "web-1", "labels", "tier=frontend com.docker.compose.service=web"),
                fact("container", "api", "labels", "tier=backend"),
                fact("router", "public", "rule labels", "tier=fronted")]

    def test_both_relations_fire_on_a_foreign_topic(self):
        m = relations.evaluate(self.proxy(), self.RULES)
        self.assertEqual(keys(m), {("router-selects-containers", "public", "tier=fronted"),
                                   ("upstream-port-is-listened", "api", "8000")})
        router = [x for x in m if x["subject"] == "public"][0]
        self.assertEqual(router["near"], "tier=frontend")
        self.assertIn("container web-1", router["text"])

    def test_same_name_join_holds_when_ports_agree(self):
        ok = [f for f in self.proxy() if f["key"] != PORT_KEY] + [fact("container", "api", PORT_KEY, "8000")]
        self.assertNotIn("api", {m["subject"] for m in relations.evaluate(ok, self.RULES)})

    def test_holds_on_a_foreign_topic(self):
        rules = [dict(r, say_holds="{subject_kind} {subject} routes to {value}: {targets} -- correct")
                 if r["relation"] == "match" else r for r in self.RULES]
        facts = self.proxy() + [fact("router", "public", "rule labels", "tier=fronted"),
                                fact("router", "admin", "rule labels", "tier=backend")]
        held = [m for m in relations.evaluate(facts, rules, holds=True) if m.get("holds")]
        self.assertEqual(held, [])          # admin holds but has nothing broken; public is broken, holds nothing

    def test_kubernetes_rules_do_not_fire_on_it(self):
        self.assertEqual(relations.evaluate(self.proxy()), [])


class TopicFree(unittest.TestCase):
    def test_without_the_pack_there_are_no_rules_and_no_meanings(self):
        with tempfile.TemporaryDirectory() as empty, mock.patch.object(relations, "VOCAB_DIR", empty):
            relations.load_rules.cache_clear()
            try:
                self.assertEqual(relations.load_rules(), [])
                self.assertEqual(relations.evaluate(k8s()), [])
            finally:
                relations.load_rules.cache_clear()

    def test_engine_has_no_topic_words(self):
        # "selector" is the generic shape the engine reads (a label selector), not a technology word
        with open(relations.__file__) as fh:
            src = fh.read().lower()
        for word in ("kubernetes", "kubectl", "service", "networkpolicy", "deployment", "redis", "pod"):
            self.assertNotIn(word, src.split('"""', 2)[2], word)


class Render(unittest.TestCase):
    def test_lines_are_marked_proves_newest_first_and_capped(self):
        lines = relations.render(relations.evaluate(k8s()))
        self.assertEqual(lines[0], relations.HEADER)
        self.assertTrue(all(line.endswith("(proves)") for line in lines[1:]))
        self.assertIn("access-redis", lines[1])      # turn 7: the newest evidence
        many = [{"text": f"m{i}", "turn": i, "subject": f"o{i}"} for i in range(20)]
        self.assertEqual(len(relations.render(many)), relations.MAX_MEANINGS + 1)

    def test_nothing_proved_renders_nothing(self):
        self.assertEqual(relations.render([]), [])

    def test_case_file_appends_meanings_only_with_rules(self):
        merged = k8s()
        self.assertNotIn(relations.HEADER, casefile.render(merged, "", rules=False))
        block = casefile.render(merged, "", rules=True)
        self.assertTrue(block.startswith(casefile.HEADER))
        self.assertIn(relations.HEADER, block)
        self.assertLessEqual(len(block), casefile.MAX_CHARS)

    def test_meanings_survive_a_full_facts_budget(self):
        crowd = k8s(add=[fact("configmap", f"cm-{i:02d}", "data.key", "x" * 100) for i in range(60)])
        block = casefile.render(crowd, "", rules=True)
        self.assertEqual(block.count("(proves)"), 3)
        self.assertLessEqual(len(block), casefile.MAX_CHARS)

    def test_flag_parts(self):
        for value, want in (("facts", False), ("facts+rules", True), ("rules", False), ("", False)):
            with mock.patch.dict(os.environ, {flags.CASE_FILE: value}):
                self.assertEqual("rules" in flags.case_file(), want, value)


if __name__ == "__main__":
    unittest.main()
