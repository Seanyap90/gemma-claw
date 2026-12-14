"""TR-1-8 / I-TR8: the triage engine carries no topic words. Topic lives in packs."""
import glob
import os
import re
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(HERE, "capabilities", "triage")
# case-insensitive whole-word-ish; "pod" must not fire inside e.g. "episode"
FORBIDDEN = re.compile(r"(?<![A-Za-z])(kubectl|kubernetes|k8s|pods?|nodes?|kubelet|etcd|docker|container|cluster|"
                       r"namespace|ingress|deployment|crashloop\w*|oomkilled|systemctl|apiserver)(?![A-Za-z])", re.I)


def violations(paths):
    out = []
    for p in paths:
        for n, line in enumerate(open(p, encoding="utf-8"), 1):
            if FORBIDDEN.search(line):
                out.append(f"{os.path.relpath(p, HERE)}:{n}: {line.strip()}")
    return out


def engine_files():
    return sorted(glob.glob(os.path.join(ENGINE, "*.py")))


class TopicWords(unittest.TestCase):
    def test_engine_code_is_topic_free(self):
        self.assertTrue(engine_files())
        self.assertEqual(violations(engine_files()), [])

    def test_a_planted_topic_word_is_caught(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "x.py")
        open(p, "w").write("x = 1\n# restart the kubelet\n")
        self.assertEqual(len(violations([p])), 1)
        open(p, "w").write("episode = 1  # not a topic word\n")
        self.assertEqual(violations([p]), [])

    def test_schema_is_topic_free(self):
        self.assertEqual(violations([os.path.join(ENGINE, "schema.json")]), [])


if __name__ == "__main__":
    unittest.main()
