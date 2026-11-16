"""Unit tests for capabilities/diagnosis/cli.py (generic CLI checks).

Error strings are the real ones printed by kubectl v1.32, docker 28.3 and
git 2.43 (captured 2026-11-15). Cases span three tools from different parser
families plus a tool with NO pack, to prove the core is topic-free.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from capabilities.diagnosis import cli  # noqa: E402

PACKS = cli.load_packs()


def run(q, passages=(), packs=PACKS):
    return cli.check(q, [{"text": t} for t in passages], packs)


def by(findings, check):
    return [f for f in findings if f["refs"].get("check") == check]


class Kubernetes(unittest.TestCase):
    def test_day17_load_generator(self):
        q = ('kubectl run -i -tty load--generator --rm=image=busy-box:1.28 --restart=Never \\ -- /bin/sh -c '
             '"while sleep 0.01; do \\ wget -q -O- http://php-apache; \\ done"\n'
             "error: unknown shorthand flag: 'y' in -y")
        course = ('[22:12] Piyush--> kubectl run -i -tty load-generator --rm=image=busybox:1.28 --restart=Never '
                  '-- /bin/sh -c "while sleep 0.01; do wget -q -O- http://php-apache; done"')
        f = run(q, [course])
        fix = by(f, "cli_error_token")
        self.assertEqual(len(fix), 1)
        self.assertEqual(fix[0]["kind"], "computed_fix")
        self.assertIn("--tty", fix[0]["refs"]["fixed"])
        self.assertIn("--rm --image=", fix[0]["refs"]["fixed"])
        diff = fix[0]["refs"]["diffs"]
        self.assertIn(["load--generator", "load-generator"], diff)
        self.assertTrue(any("busy-box" in a and "busybox" in b for a, b in diff), diff)
        # every slip fixed at once: course spelling + two-dash flags
        self.assertEqual(fix[0]["refs"]["fixed"],
                         'kubectl run -i --tty load-generator --rm --image=busybox:1.28 --restart=Never -- /bin/sh -c '
                         '"while sleep 0.01; do wget -q -O- http://php-apache; done"')
        self.assertTrue(by(f, "cli_course_transcription"), "the course's own -tty should be flagged too")

    def test_day14_taint_trailing_dash(self):
        q = ("root@ip-10-0-8-76:/home/ubuntu# kubectl taint node kind-worker gpu=true:NoSchedule -\n"
             "error: invalid taint spec: , name part must be non-empty; name part must consist of alphanumeric characters")
        fix = by(run(q), "cli_error_token")
        self.assertEqual(fix[0]["refs"]["fixed"], "kubectl taint node kind-worker gpu=true:NoSchedule-")

    def test_wide_is_a_value(self):
        fix = by(run("kubectl get pods --wide\nerror: unknown flag: --wide"), "cli_error_token")
        self.assertEqual(fix[0]["refs"]["fixed"], "kubectl get pods -o wide")

    def test_misspelt_long_flag(self):
        fix = by(run("kubectl run x --image=busybox --restat=Never\nerror: unknown flag: --restat"), "cli_error_token")
        self.assertIn("--restart=Never", fix[0]["refs"]["fixed"])

    def test_alias_k(self):
        fix = by(run("k get po --wide\nerror: unknown flag: --wide"), "cli_error_token")
        self.assertEqual(fix[0]["refs"]["tool"], "kubectl")


class Docker(unittest.TestCase):
    def test_single_dash_name(self):
        fix = by(run("docker run -it -name web nginx\nunknown shorthand flag: 'n' in -name"), "cli_error_token")
        self.assertIn("--name web", fix[0]["refs"]["fixed"])

    def test_silent_bundle_is_still_flagged(self):
        # docker parses -all as -a -l -l and prints NO error; the check still sees it
        f = run("docker ps -all")
        self.assertEqual(f[0]["kind"], "cli_note")
        self.assertEqual(f[0]["refs"]["fixed"], "docker ps --all")

    def test_misspelt(self):
        fix = by(run("docker run --nmae web nginx\nunknown flag: --nmae"), "cli_error_token")
        self.assertIn("--name", fix[0]["refs"]["fixed"])


class Git(unittest.TestCase):
    def test_amend(self):
        fix = by(run("git commit -amend\nerror: did you mean `--amend` (with two dashes)?"), "cli_error_token")
        self.assertEqual(fix[0]["refs"]["fixed"], "git commit --amend")

    def test_force_typo(self):
        fix = by(run("$ git push --forse\nerror: unknown option `forse'"), "cli_error_token")
        self.assertEqual(fix[0]["refs"]["fixed"], "git push --force")

    def test_log_oneline_silent(self):
        f = run("git log -oneline")
        self.assertEqual(f[0]["refs"]["fixed"], "git log --oneline")


class Recheck(unittest.TestCase):
    def test_fixed_command_passes_its_own_rules(self):
        q = "kubectl get pods --wide\nerror: unknown flag: --wide"
        fix = by(run(q), "cli_error_token")[0]
        self.assertTrue(fix["refs"]["rechecked"])

    def test_unfixable_command_is_not_elevated(self):
        # a pack whose rule "fixes" into another bad shape must not be trusted
        packs = {"tool": {"binary": "tool", "global": {"long": ["tty", "tt"]}, "subcommands": {},
                          "rules": [{"match_re": "--tty", "replace": "-tt", "explain": "bad rule"}]}}
        f = cli.check("tool x -tty\nerror: unknown shorthand flag: 'y' in -tty", [], packs)
        self.assertNotEqual(f[0]["kind"], "computed_fix")
        self.assertFalse(f[0]["refs"]["rechecked"])


class NoPack(unittest.TestCase):
    def test_flags_learned_from_course_text(self):
        q = "mytool deploy --dry-rn --env prod\nError: unknown flag: --dry-rn"
        f = run(q, ["$ mytool deploy --dry-run --env prod"], packs={})
        fix = by(f, "cli_error_token")
        self.assertEqual(fix[0]["refs"]["fixed"], "mytool deploy --dry-run --env prod")
        self.assertFalse(fix[0]["refs"]["pack"])


class Negatives(unittest.TestCase):
    def test_valid_command(self):
        self.assertEqual(run("kubectl get pods -o wide"), [])

    def test_prose(self):
        self.assertEqual(run("what is the difference between a ConfigMap and a Secret?"), [])

    def test_after_double_dash_is_not_ours(self):
        self.assertEqual(run('kubectl exec -it web -- sh -c "ls -la"'), [])

    def test_intentional_edits_not_typos(self):
        f = run("kubectl label node worker02 disktype=ssd", ["kubectl label nodes worker01 disktype=ssd"])
        self.assertEqual(f, [])

    def test_pure_copy_slip_without_error(self):
        f = run("kubectl create deploy web --image=ngnix", ["$ kubectl create deploy web --image=nginx"])
        self.assertEqual(f[0]["refs"]["check"], "cli_source_diff")
        self.assertEqual(f[0]["refs"]["fixed"], "kubectl create deploy web --image=nginx")

    def test_broken_pack_ignored(self):
        self.assertEqual(cli.Flags(None, "", set()).long, set())


class ThroughInterpret(unittest.TestCase):
    Q = ('kubectl run -i -tty load-generator --rm=image=busybox:1.28 --restart=Never\n'
         "error: unknown shorthand flag: 'y' in -y")

    def _run(self, on):
        from unittest import mock
        from capabilities.diagnosis.interpret import interpret
        env = {"DIAGNOSIS_CLI_CHECKS": "1"} if on else {}
        with mock.patch.dict(os.environ, env, clear=False):
            if not on:
                os.environ.pop("DIAGNOSIS_CLI_CHECKS", None)
            return interpret({"question": self.Q, "passages": [{"text": "$ " + self.Q.splitlines()[0]}]}, self.Q)

    def test_flag_on_puts_fix_in_evidence(self):
        r = self._run(True)
        self.assertIn("--tty", r["evidence_block"])
        self.assertIn("mis-transcribed", r["evidence_block"])
        self.assertTrue(any(f["refs"].get("check") == "cli_error_token" for f in r["findings"]))

    def test_flag_off_adds_nothing(self):
        r = self._run(False)
        self.assertFalse(any(f["refs"].get("check", "").startswith("cli_") for f in r["findings"]))


if __name__ == "__main__":
    unittest.main()
