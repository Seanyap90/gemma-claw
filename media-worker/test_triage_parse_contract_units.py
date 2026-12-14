"""BC-13: the triage matcher reads capabilities/diagnosis/parse.py for `field` signatures.
Run together with the diagnosis tests (any full media-worker run does): a parse.py change
that alters these key/values trips this test before it changes a triage match."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from capabilities.diagnosis import parse  # noqa: E402
from capabilities.triage import match  # noqa: E402


class ParseContract(unittest.TestCase):
    def kv(self, text):
        p = parse.parse(text)
        return {(k.key, k.value) for k in p.artifact_kv() + p.observed_kv()}

    def test_key_value_pairs_the_field_signatures_rely_on(self):
        self.assertIn(("State", "DOWN"), self.kv("Interface: eth0\nState: DOWN"))

    def test_field_signature_matches_through_parse(self):
        row = {"id": "a/b", "status": "active", "proves_it": [{"kind": "field", "key": "State", "equals": "DOWN"}]}
        self.assertEqual(match.match_row(row, "Interface: eth0\nState: DOWN")["state"], "match")
        self.assertEqual(match.match_row(row, "Interface: eth0\nState: UP")["state"], "none")


if __name__ == "__main__":
    unittest.main()
