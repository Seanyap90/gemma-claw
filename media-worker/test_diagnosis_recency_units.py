"""Two diagnosis-layer bugs found by the kind upgrade lab simulation (eval/runs/sim-kind-upgrade/REPORT.md):

1. A false dangling-reference "computed fix": `localhost` in a kubeadm certSANs list was "fixed" to the
   nearby section key `local`, stated as verified evidence. Fix: an item of a list that also holds
   non-names is a value, not a reference; and a fix inferred from the file's shape alone (nothing the
   learner observed names it) is stated as a possible fix to check, not a verified one.
2. Earlier-turn evidence never expired: "sed can't read kubernetes.list" was restated as verified
   evidence on every later turn. Fix (DIAGNOSIS_EVIDENCE_RECENCY): a follow-up gets the last paste
   turn's findings; a new paste gets earlier findings only if they name something in it; the episode's
   file is used only from the previous paste turn.
"""
import sqlite3
import unittest

from capabilities.diagnosis.episodes import EpisodeStore
from capabilities.diagnosis.interpret import interpret
from test_diagnosis_fixes_units import CM_T1, CM_T2, COMPOSE_SVC_NO_OUTPUT, FIX_ONLY, FlagEnv, fixes_of, run
from test_diagnosis_units import g

# kind upgrade lab, turn 9: the learner's exported kubeadm ClusterConfiguration
KUBEADM_CFG = """cat /tmp/kubeadm-cluster.yaml
apiServer:
  certSANs:
  - localhost
  - 127.0.0.1
  extraArgs:
  - name: runtime-config
    value: ""
apiVersion: kubeadm.k8s.io/v1beta4
certificatesDir: /etc/kubernetes/pki
clusterName: kind
controlPlaneEndpoint: kind-control-plane:6443
etcd:
  local:
    dataDir: /var/lib/etcd
imageRepository: registry.k8s.io
kind: ClusterConfiguration
kubernetesVersion: v1.37.0
networking:
  dnsDomain: cluster.local
  podSubnet: 192.168.0.0/16
  serviceSubnet: 10.96.0.0/16"""

SED_FAIL = """root@kind-control-plane:/# sed -i 's/v1.36/v1.37/g' /etc/apt/sources.list.d/kubernetes.list
sed: can't read /etc/apt/sources.list.d/kubernetes.list: No such file or directory"""

UPGRADE_OK = """[upgrade/staticpods] Component "etcd" upgraded successfully!
[upgrade/staticpods] Component "kube-apiserver" upgraded successfully!
[upgrade/control-plane] The control plane instance for this node was successfully upgraded!"""

TOO_MANY = """root@kind-control-plane:/tmp# systemctl stop kubelet
Failed to allocate directory watch: Too many open files"""

RECENCY = {**FIX_ONLY, "DIAGNOSIS_EVIDENCE_RECENCY": "1"}


class LiteralListTests(unittest.TestCase):
    def test_certsans_localhost_is_not_a_reference(self):
        r = run(KUBEADM_CFG, **FIX_ONLY)
        self.assertEqual(fixes_of(r, "dangling_reference"), [])
        self.assertNotIn("`local`", r["evidence_block"])

    def test_list_of_names_is_still_checked(self):
        """compose `depends_on: [redis]` holds only names: still resolved to `redis-cache`."""
        f = fixes_of(run(COMPOSE_SVC_NO_OUTPUT, **FIX_ONLY), "dangling_reference")
        self.assertEqual([(x["refs"]["old"], x["refs"]["new"]) for x in f], [("redis", "redis-cache")])

    def test_json_list_with_a_number_is_literal(self):
        doc = '```json\n{"services": {"redis-cache": {"image": "redis"}}, "web": {"deps": ["redis", 6379]}}\n```'
        self.assertEqual(fixes_of(run(doc, **FIX_ONLY), "dangling_reference"), [])


class ShapeOnlyFixWordingTests(unittest.TestCase):
    def test_file_only_fix_is_a_possible_fix(self):
        f = fixes_of(run(CM_T1, **FIX_ONLY), "dangling_reference")
        self.assertEqual(len(f), 1)
        self.assertTrue(f[0]["text"].startswith("Possible fix (from the file's shape only"), f[0]["text"])
        self.assertIn("change `key: DATABASE_HOST` to `key: DB_HOST`", f[0]["text"])

    def test_fix_named_by_the_learners_error_stays_computed(self):
        """File in one turn, the error naming the key in the next: corroborated, so still 'Computed'."""
        conn = sqlite3.connect(":memory:")
        store = EpisodeStore(lambda: conn)
        store._keep_open = True
        store.ensure_table()
        with FlagEnv(**FIX_ONLY):
            interpret(g(CM_T1, key="w"), "", store=store, now=1)
            r = interpret(g(CM_T2, key="w"), "", store=store, now=2)
        f = fixes_of(r, "dangling_reference")
        self.assertEqual(len(f), 1)
        self.assertTrue(f[0]["text"].startswith("Computed fix (re-checked:"), f[0]["text"])


class RecencyTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.store = EpisodeStore(lambda: self.conn)
        self.store._keep_open = True
        self.store.ensure_table()

    def turns(self, msgs, flags, key="k"):
        with FlagEnv(**flags):
            return [interpret(g(m, key=key), "", store=self.store, now=i + 1) for i, m in enumerate(msgs)]

    def test_old_error_is_not_restated_on_an_unrelated_paste(self):
        out = self.turns([SED_FAIL, UPGRADE_OK, TOO_MANY], RECENCY)
        self.assertNotIn("kubernetes.list", out[2]["evidence_block"])

    def test_old_error_is_restated_without_the_flag(self):
        """DD-3 behaviour is unchanged with the flag off (the golden covers it byte for byte)."""
        out = self.turns([SED_FAIL, UPGRADE_OK, TOO_MANY], FIX_ONLY)
        self.assertIn("Earlier in this conversation", out[2]["evidence_block"])

    def test_followup_question_keeps_the_last_paste(self):
        out = self.turns([SED_FAIL, "so what should I do instead?"], RECENCY)
        self.assertIn("Earlier in this conversation", out[1]["evidence_block"])
        self.assertIn("kubernetes.list", out[1]["evidence_block"])

    def test_two_followups_still_keep_the_last_paste(self):
        out = self.turns([SED_FAIL, "why?", "and how do I fix it?"], RECENCY)
        self.assertIn("kubernetes.list", out[2]["evidence_block"])

    def test_followup_question_does_not_reach_two_pastes_back(self):
        out = self.turns([SED_FAIL, TOO_MANY, "what now?"], RECENCY)
        self.assertNotIn("kubernetes.list", out[2]["evidence_block"])
        self.assertIn("Too many open files", out[2]["evidence_block"])

    def test_new_paste_naming_the_old_thing_keeps_it(self):
        again = "ls /etc/apt/sources.list.d/kubernetes.list\nls: cannot access '/etc/apt/sources.list.d/kubernetes.list': No such file or directory"
        out = self.turns([SED_FAIL, again], RECENCY)
        self.assertIn("Earlier in this conversation", out[1]["evidence_block"])

    def test_file_then_output_still_cross_referenced(self):
        """The designed case: file in one turn, the output in the next."""
        out = self.turns([CM_T1, CM_T2], RECENCY)
        f = fixes_of(out[1])
        self.assertEqual([(x["refs"]["old"], x["refs"]["new"]) for x in f], [("DATABASE_HOST", "DB_HOST")])

    def test_file_two_pastes_back_is_not_reused(self):
        """kind lab: the turn-9 YAML kept yielding a fix at turn 11, after an unrelated paste."""
        out = self.turns([CM_T1, UPGRADE_OK, TOO_MANY], RECENCY)
        self.assertEqual(fixes_of(out[2]), [])


if __name__ == "__main__":
    unittest.main()
