"""End-to-end tests for CKO_CORRECTION_ANCHORS through the real server.

Drives the real ingest path (write_and_index_from_payload -> index_source),
the real /digest and /retrieve overlays and GET /correct/<sid>/resolution, in
scratch ENTRIES/DB (same isolation pattern as test_retrieval_units.py). Uses an
ARTICLE source on purpose: the anchors are media-agnostic, and the video case
is covered by test_correction_anchors_units.py.
"""
import hashlib
import os
import shutil
import tempfile
import unittest

import server

SID = "art-anchor0123456789"
BODY = "the retention window is seven days for application logs by default"


def payload(entries):
    return {"source_id": SID, "source_type": "article",
            "manifest": {"title": "T", "url": "https://example.com/x",
                         "ingested": "2026-11-04", "source": "server-fetch"},
            "entries": entries}


BEFORE = [{"content_type": "text", "chunk_index": 1, "locator": "§Intro#0",
           "text": "intro paragraph"},
          {"content_type": "text", "chunk_index": 2, "locator": "§Body#1", "text": BODY}]
# A re-extraction that finds one more section earlier: Body becomes chunk 3.
AFTER = [{"content_type": "text", "chunk_index": 1, "locator": "§Intro#0",
          "text": "intro paragraph"},
         {"content_type": "text", "chunk_index": 2, "locator": "§Setup#0",
          "text": "a setup section the earlier extraction missed"},
         {"content_type": "text", "chunk_index": 3, "locator": "§Body#1", "text": BODY}]


class _Base(unittest.TestCase):
    def setUp(self):
        self.mem_dir = tempfile.mkdtemp(prefix="anchors-test-entries-")
        self.db_path = tempfile.mktemp(prefix="anchors-test-", suffix=".db")
        self._orig = (server.ENTRIES, server.DB_PATH, server.CKO_TYPE_MAP,
                      server.CKO_CORRECTIONS, server.CKO_CORRECTION_ANCHORS)
        server.ENTRIES, server.DB_PATH = self.mem_dir, self.db_path
        server.CKO_TYPE_MAP = "table"
        server.CKO_CORRECTIONS = True
        server.init_db()
        self.db = server.get_db()
        self.headers = {"X-API-Key": server.API_KEY}

    def tearDown(self):
        self.db.close()
        (server.ENTRIES, server.DB_PATH, server.CKO_TYPE_MAP,
         server.CKO_CORRECTIONS, server.CKO_CORRECTION_ANCHORS) = self._orig
        shutil.rmtree(self.mem_dir, ignore_errors=True)
        for ext in ("", "-wal", "-shm"):
            try:
                os.remove(self.db_path + ext)
            except FileNotFoundError:
                pass

    def ingest(self, entries):
        # A re-ingest of an existing source is the `force` path -- the one a
        # re-extraction (or a backfill) actually takes.
        p = payload(entries)
        if getattr(self, "_ingested", False):
            p["force"] = True
        server.write_and_index_from_payload(p, self.db)
        self.db.commit()
        self._ingested = True

    def correct(self):
        server._write_correction_record(SID, "text", 2, "seven days", "fourteen days",
                                        "doc says fourteen", "active", version="test")

    def digest_text(self):
        with server.app.test_client() as c:
            r = c.post("/digest", json={"source_id": SID}, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        return " ".join(ch["text"] for ch in r.get_json()["chunks"])

    def resolution(self):
        with server.app.test_client() as c:
            r = c.get(f"/correct/{SID}/resolution", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        return r.get_json()

    def corrections_digest(self):
        with open(f"{self.mem_dir}/{SID}-corrections.json", "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()


class FlagOffIsByteIdentical(_Base):
    def test_off_reproduces_the_silent_detachment_bug(self):
        server.CKO_CORRECTION_ANCHORS = False
        self.ingest(BEFORE)
        self.correct()
        self.assertIn("fourteen days", self.digest_text())   # applies before re-ingest
        self.ingest(AFTER)
        text = self.digest_text()
        self.assertIn("seven days", text)                    # silently stopped applying
        self.assertNotIn("fourteen days", text)

    def test_off_never_writes_the_sidecar(self):
        server.CKO_CORRECTION_ANCHORS = False
        self.ingest(BEFORE)
        self.correct()
        self.ingest(AFTER)
        self.assertFalse(os.path.exists(f"{self.mem_dir}/{SID}-anchors.json"))

    def test_on_with_anchors_and_an_unchanged_reingest_serves_the_same_bytes_as_off(self):
        # The safety property for switching the flag on in production: anchors
        # written, nothing actually moved -> identical output to the old keying.
        server.CKO_CORRECTION_ANCHORS = True
        self.ingest(BEFORE)
        self.correct()
        self.ingest(BEFORE)                     # re-ingest, same content: anchors get written
        self.assertTrue(os.path.exists(f"{self.mem_dir}/{SID}-anchors.json"))
        on = self.digest_text()
        server.CKO_CORRECTION_ANCHORS = False
        self.assertEqual(on, self.digest_text())
        self.assertIn("fourteen days", on)

    def test_on_without_reingest_serves_the_same_bytes_as_off(self):
        self.ingest(BEFORE)
        self.correct()
        server.CKO_CORRECTION_ANCHORS = False
        off = self.digest_text()
        server.CKO_CORRECTION_ANCHORS = True
        on = self.digest_text()
        self.assertEqual(on, off)


class FlagOnSurvivesReingest(_Base):
    def setUp(self):
        super().setUp()
        server.CKO_CORRECTION_ANCHORS = True

    def test_correction_follows_its_text_through_a_renumbering_reingest(self):
        self.ingest(BEFORE)
        self.correct()
        self.ingest(AFTER)
        text = self.digest_text()
        self.assertIn("fourteen days", text)
        self.assertNotIn("seven days", text)

    def test_retrieve_applies_it_at_the_new_index_too(self):
        self.ingest(BEFORE)
        self.correct()
        self.ingest(AFTER)
        with server.app.test_client() as c:
            r = c.post("/retrieve", json={"q": "retention window", "source_id": SID, "n": 5},
                       headers=self.headers)
        hit = [x for x in r.get_json()["results"] if x["chunk_index"] == 3]
        self.assertTrue(hit and "fourteen days" in hit[0]["text"] and hit[0].get("corrected"))

    def test_resolution_reports_the_move(self):
        self.ingest(BEFORE)
        self.correct()
        self.ingest(AFTER)
        rep = self.resolution()
        self.assertTrue(rep["anchors_enabled"])
        self.assertEqual(rep["summary"], {"moved": 1})
        row = rep["records"][0]
        self.assertEqual((row["chunk_index"], row["resolved_index"], row["reason"]),
                         (2, 3, "same_place"))

    def test_text_gone_is_reported_not_silent(self):
        self.ingest(BEFORE)
        self.correct()
        gone = [dict(e) for e in AFTER]
        gone[2]["text"] = "the retention window is configurable"
        self.ingest(gone)
        self.assertEqual(self.resolution()["summary"], {"detached:text_gone": 1})

    def test_corrections_file_is_never_rewritten(self):
        self.ingest(BEFORE)
        self.correct()
        before = self.corrections_digest()
        self.ingest(AFTER)
        self.ingest(AFTER)
        self.assertEqual(self.corrections_digest(), before)
        self.assertTrue(os.path.exists(f"{self.mem_dir}/{SID}-anchors.json"))

    def test_second_reingest_keeps_the_original_anchor(self):
        self.ingest(BEFORE)
        self.correct()
        self.ingest(AFTER)
        anchors_1 = server.anchors_for_source(SID)
        self.ingest(AFTER)
        self.assertEqual(server.anchors_for_source(SID), anchors_1)
        self.assertIn("fourteen days", self.digest_text())


if __name__ == "__main__":
    unittest.main()
