"""TR-1-10 / I-TR4 (delete test): remove capabilities/triage/ and its two server.py lines in a copy of
media-worker, then run every existing test file there. Each must give the same result as in the
unmodified tree (existing triage-named tests are excluded; they test the vertical itself)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def stripped_copy():
    dst = os.path.join(tempfile.mkdtemp(), "mw")
    shutil.copytree(HERE, dst, ignore=shutil.ignore_patterns("__pycache__", "test_triage_*", "testdata_triage"))
    shutil.rmtree(os.path.join(dst, "capabilities", "triage"))
    p = os.path.join(dst, "server.py")
    src = open(p).read()
    out = [l for l in src.splitlines(keepends=True)
           if not re.search(r"capabilities\.triage as _triage|_triage\.routes\.bp", l)]
    assert len(out) == len(src.splitlines(keepends=True)) - 2, "expected exactly the two registration lines"
    open(p, "w").write("".join(out))
    return dst


class DeleteTest(unittest.TestCase):
    def test_existing_suite_passes_without_the_vertical(self):
        dst = stripped_copy()
        self.assertFalse(os.path.exists(os.path.join(dst, "capabilities", "triage")))
        # the app still imports
        env = dict(os.environ, ARTIFACTS_DB=os.path.join(tempfile.mkdtemp(), "d.db"), MEDIA_WORKER_API_KEY="test")
        r = subprocess.run([sys.executable, "-c", "import server; assert not any('triage' in str(x) for x in server.app.url_map.iter_rules())"],
                           cwd=dst, env=env, capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        failed = []
        skip = {"test_retrieval_units.py"}  # pre-existing baseline failure (no corpus fixture in a throwaway container)
        for name in sorted(os.listdir(dst)):
            if not (name.startswith("test_") and name.endswith(".py")) or name in skip:
                continue
            r = subprocess.run([sys.executable, name], cwd=dst, env=env, capture_output=True, text=True, timeout=900)
            if r.returncode != 0:
                failed.append((name, r.stderr[-400:]))
        self.assertEqual(failed, [])


if __name__ == "__main__":
    unittest.main()
