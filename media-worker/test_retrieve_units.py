#!/usr/bin/env python3
"""/retrieve ranking + source-id resolution tests (RETRIEVAL-BACKLOG.md A-1,
A-2, A-3, T-1, and the I-RS2 flags-off golden).

Importing server.py triggers its module-level side effects (SentenceTransformer
load, idempotent sqlite init against the production memory path), so -- like
test_retrieval_units.py -- this runs inside the media-worker container, from a
COPY of the source tree (never /app, which is the deployed code):
    docker cp media-worker/. media-worker:/tmp/agent2/
    docker exec -w /tmp/agent2 media-worker python3 test_retrieve_units.py

Every endpoint test runs against a throwaway fixture DB (sqlite + sqlite_vec,
deterministic hashed bag-of-words vectors from a fake encoder): server.DB_PATH
and server.model are patched, so no test reads or writes the live corpus and
no model inference happens. Fixture text is deliberately topic-neutral.
"""
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

import numpy as np
import sqlite_vec
from flask import jsonify, request

import server

DIM = 384
B, C, D = "6eGf7_VSbrQ", "srINQe3iB14", "yRiFq1ykBxc"   # 11-char, real-id-shaped
A = "AAAAbigsrc0"                                          # the big "starving" source
TYPOS = ("6eGf7_VSbrg", "6eGf7_VSbrR", "6eGf7_VSBrq", "6eGf7_VSbR")  # RS-10, observed


def fake_vec(text):
    """Deterministic hashed bag-of-words, L2-normalised (never all-zero)."""
    v = np.zeros(DIM, dtype=np.float32)
    v[0] = 0.01
    for tok in re.findall(r"[a-z0-9]+", text.lower()):
        v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % DIM] += 1.0
    return v / np.linalg.norm(v)


class FakeModel:
    def encode(self, text):
        return fake_vec(text)


def build_fixture(path):
    """A: 220 chunks dense in "knead"/"dough" (so a corpus-wide top-200 KNN is
    all A -- RS-2's starvation); B: 10 transcript chunks about bread + 4
    visual chunks of unrelated on-screen words; C, D: 10 chunks each."""
    rng = random.Random(1234)
    pools = {
        A: ["how", "do", "i", "knead", "the", "dough"],
        B: ["bread", "flour", "yeast", "dough", "oven", "bake", "knead", "crust", "salt", "water"],
        C: ["river", "boat", "paddle", "current", "bank", "fish", "rope", "dock"],
        D: ["piano", "chord", "melody", "rhythm", "tempo", "scale", "note", "key"],
    }
    rows = []
    for sid, count in ((A, 220), (B, 10), (C, 10), (D, 10)):
        for i in range(count):
            words = [rng.choice(pools[sid]) for _ in range(20 if sid != A else 6)]
            text = f"[{i:02d}:00] " + " ".join(words) + f" segment{i}"
            rows.append((sid, i, "transcript", text, None))
    for i in range(4):
        words = [rng.choice(["screen", "menu", "button", "label", "icon", "window"]) for _ in range(12)]
        rows.append((B, i, "visual", " ".join(words), f"/frames/{B}/{i:03d}.jpg"))

    conn = sqlite3.connect(path)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.executescript(server.SCHEMA)
    conn.execute("ALTER TABLE chunks ADD COLUMN frame_path TEXT")
    conn.execute("ALTER TABLE chunks ADD COLUMN embedding_method TEXT")
    for sid, idx, ctype, text, frame in rows:
        cur = conn.execute(
            "INSERT INTO chunks(source_id, source_type, chunk_index, timestamp, content_type, "
            "text, md_path, frame_path) VALUES (?,?,?,?,?,?,?,?)",
            (sid, "youtube_video", idx, f"[{idx:02d}:00]", ctype, text,
             f"/entries/{sid}-{'visual-' if ctype == 'visual' else ''}{idx:03d}.md", frame))
        conn.execute("INSERT INTO chunks_vec(rowid, embedding) VALUES (?, ?)",
                     (cur.lastrowid, server.serialize_vec(fake_vec(text).tolist())))
    conn.commit()
    conn.close()


def legacy_retrieve_endpoint():
    """FROZEN copy of /retrieve as of f4618f0 (pre-RETRIEVAL-SPEC), comments
    stripped, module globals read through `server.` so the same patches apply.
    The I-RS2 golden compares the new endpoint (flags off) against this
    byte-for-byte. Do not edit except to track a deliberate contract change."""
    S = server
    body = request.get_json(force=True, silent=True) or {}
    q = (body.get("q") or "").strip()
    if not q:
        return jsonify(query=q, results=[])
    raw_source_ids = body.get("source_ids")
    sid = body.get("source_id")
    if raw_source_ids is not None:
        sids = [s for s in raw_source_ids if s]
        if not sids:
            return jsonify(query=q, results=[])
    elif sid:
        sids = [sid]
    else:
        sids = None
    sids_set = set(sids) if sids else None

    n = int(body.get("n", 5))
    db = S.get_db()
    qv = S.model.encode(q).tolist()
    bm_sql = "SELECT rowid, rank FROM chunks_fts WHERE text MATCH ?"
    bm_params = [q]
    if sids:
        bm_sql += f" AND source_id IN ({','.join('?' * len(sids))})"
        bm_params.extend(sids)
    bm_sql += " ORDER BY rank LIMIT ?"
    bm_params.append(200 if sids else 20)
    try:
        bm = db.execute(bm_sql, bm_params).fetchall()
    except sqlite3.OperationalError:
        bm = []
    vec_k = 200 if sids else 20
    vec = db.execute("SELECT rowid, distance FROM chunks_vec "
                     "WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                     (S.serialize_vec(qv), vec_k)).fetchall()
    ranked = []
    fuse_top_n = 200 if sids else max(n * 4, 20)
    for rowid in S.rrf_fuse(bm, vec, top_n=fuse_top_n):
        row = db.execute("SELECT source_id, timestamp, content_type, text, md_path, frame_path, "
                         "chunk_index FROM chunks WHERE id=?", (rowid,)).fetchone()
        if not row or (sids_set and row[0] not in sids_set):
            continue
        result = {"source_id": row[0], "timestamp": row[1],
                  "content_type": row[2], "text": row[3],
                  "frame_path": row[5], "chunk_index": row[6]}
        if S.CKO_LOCATOR:
            result["locator"] = row[1]
        else:
            result["md_path"] = row[4]
        ranked.append(result)

    if sids:
        visual_idx = [i for i, r in enumerate(ranked) if r["frame_path"]]
        quota = min(len(visual_idx), max(1, n // 2))
        keep = set(visual_idx[:quota])
        for i in range(len(ranked)):
            if len(keep) >= n:
                break
            keep.add(i)
        results = [ranked[i] for i in sorted(keep)][:n]
    else:
        results = ranked[:n]

    corrections_by_source = {}
    if S.CKO_CORRECTIONS:
        for result_sid in {r["source_id"] for r in results}:
            by_key = {}
            for c in S.corrections_for_source(result_sid):
                key = (c.get("content_type"), c.get("chunk_index"))
                by_key.setdefault(key, []).append(c)
            corrections_by_source[result_sid] = by_key
    for r in results:
        chunk_index = r.get("chunk_index")
        by_key = corrections_by_source.get(r["source_id"])
        if by_key:
            new_text, applied = S._apply_corrections(
                r["content_type"], chunk_index, r["text"], by_key)
            if applied:
                r["text"] = new_text
                r["corrected"] = True
                r["corrections"] = applied

    resp = {"query": q, "results": results}
    if S.CKO_LEVEL1A or S.CKO_LEVEL1B:
        fact_sql = ("SELECT value, field, source_id, content_type, chunk_index, "
                    "frame_path, evidence, extraction_method FROM facts_fts "
                    "WHERE facts_fts MATCH ?")
        fact_params = ['"' + q.replace('"', '""') + '"']
        if sids:
            fact_sql += f" AND source_id IN ({','.join('?' * len(sids))})"
            fact_params.extend(sids)
        fact_sql += " LIMIT 10"
        try:
            frows = db.execute(fact_sql, fact_params).fetchall()
        except sqlite3.OperationalError:
            frows = []
        resp["facts"] = [{"value": r[0], "field": r[1], "source_id": r[2],
                          "content_type": r[3], "chunk_index": r[4],
                          "frame_path": r[5], "evidence": r[6],
                          "extraction_method": r[7]} for r in frows]
    db.close()
    return jsonify(**resp)


FLAGS_OFF = {"RETRIEVE_BM25_SANITISE": False, "RETRIEVE_SCOPED_DENSE": False,
             "RETRIEVE_RESOLVE_SOURCE_IDS": False}


class FixtureCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="retrieve_units_")
        cls.db_path = os.path.join(cls.tmp, "retrieval.db")
        build_fixture(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.patches = [mock.patch.object(server, "DB_PATH", self.db_path),
                        mock.patch.object(server, "model", FakeModel()),
                        mock.patch.object(server, "REQUIRE_AUTH", False)]
        self.patches += [mock.patch.object(server, k, v) for k, v in FLAGS_OFF.items()]
        for p in self.patches:
            p.start()
        self.client = server.app.test_client()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def flags(self, **kw):
        for k, v in kw.items():
            p = mock.patch.object(server, k, v)
            p.start()
            self.patches.append(p)

    def post_raw(self, body):
        r = self.client.post("/retrieve", data=json.dumps(body), content_type="application/json")
        self.assertEqual(r.status_code, 200)
        return r.get_data()

    def post(self, body):
        return json.loads(self.post_raw(body))

    def legacy_raw(self, body):
        with server.app.test_request_context("/retrieve", method="POST", data=json.dumps(body),
                                             content_type="application/json"):
            return legacy_retrieve_endpoint().get_data()

    def fixture_vectors(self, sids):
        conn = sqlite3.connect(self.db_path)
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        out = {}
        for rowid, text in conn.execute(
                f"SELECT id, text FROM chunks WHERE source_id IN ({','.join('?' * len(sids))})",
                list(sids)):
            out[rowid] = fake_vec(text)
        conn.close()
        return out


# ---------------------------------------------------------------- I-RS2
GOLDEN_QUERIES = ["knead the dough", "how do I knead the dough?", "list all items -A",
                  "colour: blue", 'say "hello" AND NOT world', "river boat", "?",
                  "piano chord melody tempo", "screen menu button", "nothing matches zzzz",
                  "knead OR screen", "flour yeast screen"]   # last two: the visual quota bites
GOLDEN_SCOPES = [{}, {"source_id": B}, {"source_ids": [B]}, {"source_ids": [B, C, D]},
                 {"source_ids": []}, {"source_ids": ["", None]}, {"source_id": "zzzzzzzzzzz"},
                 {"source_id": TYPOS[0]}, {"source_ids": [B, TYPOS[2], "nope"]}, {"source_id": A}]


class GoldenFlagsOffTests(FixtureCase):
    """I-RS2: every flag off and no `frames` field => response bytes identical
    to the frozen pre-change endpoint, over queries x scopes x n."""

    def test_byte_identical_matrix(self):
        checked = 0
        for q in GOLDEN_QUERIES:
            for scope in GOLDEN_SCOPES:
                for n in (None, 3, 8, 20):
                    body = {"q": q, **scope, **({} if n is None else {"n": n})}
                    with self.subTest(body=body):
                        self.assertEqual(self.post_raw(body), self.legacy_raw(body))
                    checked += 1
        self.assertEqual(checked, len(GOLDEN_QUERIES) * len(GOLDEN_SCOPES) * 4)

    def test_byte_identical_edge_bodies(self):
        for body in ({}, {"q": ""}, {"q": "   "}, {"q": "knead", "n": "4", "source_id": B}):
            with self.subTest(body=body):
                self.assertEqual(self.post_raw(body), self.legacy_raw(body))

    def test_byte_identical_under_other_cko_flags(self):
        for loc in (True, False):
            for corr in (True, False):
                with mock.patch.object(server, "CKO_LOCATOR", loc), \
                        mock.patch.object(server, "CKO_CORRECTIONS", corr):
                    for body in ({"q": "knead the dough", "source_id": B, "n": 8},
                                 {"q": "river boat?", "n": 8}):
                        self.assertEqual(self.post_raw(body), self.legacy_raw(body))

    def test_frames_true_is_the_default(self):
        for scope in ({}, {"source_id": B}, {"source_ids": [B, C, D]}):
            body = {"q": "knead the dough", "n": 8, **scope}
            self.assertEqual(self.post_raw({**body, "frames": True}), self.legacy_raw(body))

    def test_golden_is_not_vacuous(self):
        # the matrix really exercises BM25 hits, scoped quota and starvation
        self.assertTrue(self.post({"q": "knead the dough", "source_id": B, "n": 8})["results"])
        self.assertEqual(self.post({"q": "how do I knead the dough?", "source_id": B})["results"], [])
        quota = {"q": "knead OR screen", "source_id": B, "n": 4}
        self.assertNotEqual(self.post(quota)["results"], self.post({**quota, "frames": False})["results"])


# ---------------------------------------------------------------- A-1
class FtsOrTests(unittest.TestCase):
    def assert_fts_ok(self, match):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE VIRTUAL TABLE t USING fts5(text)")
        conn.execute("INSERT INTO t(text) VALUES ('heat the soup quickly in a list of items')")
        if match:
            conn.execute("SELECT rowid FROM t WHERE text MATCH ?", (match,)).fetchall()

    def test_punctuation(self):
        out = server.fts_or("How do I re-heat the soup, quickly?!")
        self.assertEqual(out, '"re" OR "heat" OR "soup" OR "quickly"')
        self.assert_fts_ok(out)

    def test_question_mark(self):
        self.assertEqual(server.fts_or("oven temperature?"), '"oven" OR "temperature"')
        self.assert_fts_ok(server.fts_or("oven temperature?"))

    def test_dash_flag(self):
        out = server.fts_or("list all items -A")
        self.assertEqual(out, '"list" OR "items"')
        self.assert_fts_ok(out)

    def test_key_value(self):
        out = server.fts_or("colour: blue")
        self.assertEqual(out, '"colour" OR "blue"')
        self.assert_fts_ok(out)

    def test_quotes_and_operators_inert(self):
        out = server.fts_or('say "hello" AND NOT world NEAR(x y) title:*')
        self.assertEqual(out, '"say" OR "hello" OR "world" OR "near" OR "title"')
        self.assert_fts_ok(out)

    def test_dedupe_and_case(self):
        self.assertEqual(server.fts_or("Bread bread BREAD flour"), '"bread" OR "flour"')

    def test_empty_token_list(self):
        for q in ("", "?? !! --", "a b c", None):
            self.assertEqual(server.fts_or(q), "")

    def test_all_stopwords(self):
        self.assertEqual(server.fts_or("How do I do this?"), "")
        self.assertEqual(server.fts_or("what is it and why"), "")

    def test_stoplist_matches_eval_replica(self):
        replica = set("""a an the and or of to in on for with is are was were be been do does did how what where
why when which who whom i my me we our you your it its this that these those can could should would will
here there have has had from by as at into using use like about if then so not no yes just also any some
all get got want need make way thing things please tell explain show between vs""".split())
        self.assertEqual(set(server.RETRIEVE_STOPWORDS), replica)


class Bm25EndpointTests(FixtureCase):
    def test_error_counted_and_logged_with_flag_off(self):
        before = server.RETRIEVE_STATS["bm25_errors"]
        with self.assertLogs(server.app.logger, level="WARNING") as logs:
            body = {"q": "how do I knead the dough?", "n": 5}
            self.assertEqual(self.post_raw(body), self.legacy_raw(body))
        self.assertEqual(server.RETRIEVE_STATS["bm25_errors"], before + 1)
        self.assertIn("BM25 MATCH failed", "\n".join(logs.output))

    def test_sanitised_question_hits_bm25(self):
        self.flags(RETRIEVE_BM25_SANITISE=True)
        before = server.RETRIEVE_STATS["bm25_errors"]
        res = self.post({"q": "how do I knead the dough?", "source_id": B, "n": 8})["results"]
        self.assertEqual(server.RETRIEVE_STATS["bm25_errors"], before)
        self.assertTrue(res)
        self.assertTrue(all(r["source_id"] == B for r in res))

    def test_all_stopword_question_skips_bm25(self):
        self.flags(RETRIEVE_BM25_SANITISE=True)
        before = server.RETRIEVE_STATS["bm25_errors"]
        with mock.patch.object(server, "_note_bm25_error") as note:
            resp = self.post({"q": "how do I do this?", "n": 5})
        note.assert_not_called()
        self.assertEqual(server.RETRIEVE_STATS["bm25_errors"], before)
        self.assertEqual(len(resp["results"]), 5)  # dense arm still answers

    def test_query_echo_is_raw_text(self):
        self.flags(RETRIEVE_BM25_SANITISE=True)
        self.assertEqual(self.post({"q": " colour: blue? "})["query"], "colour: blue?")


# ---------------------------------------------------------------- A-2
class ScopedDenseTests(FixtureCase):
    def assert_exact_cosine_order(self, got, q, sids):
        # same rows as an independent brute force, best-first (float32 ties
        # may swap, so order is checked by value with a tolerance)
        qv = fake_vec(q)
        vecs = self.fixture_vectors(sids)
        self.assertEqual(sorted(r for r, _ in got), sorted(vecs))
        cos = [float(np.dot(qv, vecs[r])) for r, _ in got]
        for a, b in zip(cos, cos[1:]):
            self.assertGreaterEqual(a, b - 1e-6)
        for (r, d) in got:
            self.assertAlmostEqual(d, 1.0 - float(np.dot(qv, vecs[r])), places=5)

    def test_single_source_no_longer_starved(self):
        body = {"q": "how do I knead the dough?", "source_id": B, "n": 8, "frames": False}
        self.assertEqual(self.post(body)["results"], [])        # RS-2 today
        self.flags(RETRIEVE_SCOPED_DENSE=True)
        res = self.post(body)["results"]
        self.assertEqual(len(res), 8)
        self.assertTrue(all(r["source_id"] == B for r in res))

    def test_single_source_order_is_exact_cosine(self):
        conn = server.get_db()
        try:
            got = server.scoped_dense_rows(conn, fake_vec("knead the dough").tolist(), [B])
        finally:
            conn.close()
        self.assert_exact_cosine_order(got, "knead the dough", [B])
        self.assertEqual(len(got), 14)
        dists = [d for _, d in got]
        self.assertEqual(dists, sorted(dists))

    def test_folder_of_three(self):
        conn = server.get_db()
        try:
            got = server.scoped_dense_rows(conn, fake_vec("river piano bread").tolist(), [B, C, D])
        finally:
            conn.close()
        self.assert_exact_cosine_order(got, "river piano bread", [B, C, D])
        self.assertEqual(len(got), 34)
        self.flags(RETRIEVE_SCOPED_DENSE=True)
        res = self.post({"q": "river piano bread?", "source_ids": [B, C, D], "n": 12,
                         "frames": False})["results"]
        self.assertEqual(len(res), 12)
        self.assertEqual({r["source_id"] for r in res} - {B, C, D}, set())
        self.assertEqual({r["source_id"] for r in res}, {B, C, D})

    def test_k_caps_the_pool(self):
        conn = server.get_db()
        try:
            got = server.scoped_dense_rows(conn, fake_vec("knead").tolist(), [A], k=200)
        finally:
            conn.close()
        self.assertEqual(len(got), 200)

    def test_corpus_scope_unchanged(self):
        self.flags(RETRIEVE_SCOPED_DENSE=True)
        for q in ("knead the dough", "river boat?", "piano"):
            for n in (None, 8):
                body = {"q": q, **({} if n is None else {"n": n})}
                self.assertEqual(self.post_raw(body), self.legacy_raw(body))


# ---------------------------------------------------------------- A-3
class FramesFieldTests(FixtureCase):
    def test_frames_false_drops_visual_quota(self):
        self.flags(RETRIEVE_SCOPED_DENSE=True)
        body = {"q": "knead the dough", "source_id": B, "n": 8}
        with_frames = self.post(body)["results"]
        without = self.post({**body, "frames": False})["results"]
        self.assertEqual(sum(1 for r in with_frames if r["frame_path"]), 4)   # quota n//2
        self.assertEqual(sum(1 for r in without if r["frame_path"]), 0)
        self.assertEqual(len(without), 8)

    def test_frames_false_is_plain_top_n(self):
        # frames:false == the first n of the n=200 scoped ranking (RRF order)
        body = {"q": "knead the dough", "source_id": B}
        top = self.post({**body, "n": 200, "frames": False})["results"]
        self.assertEqual(self.post({**body, "n": 5, "frames": False})["results"], top[:5])

    def test_frames_false_corpus_unchanged(self):
        body = {"q": "knead the dough", "n": 8}
        self.assertEqual(self.post_raw({**body, "frames": False}), self.legacy_raw(body))

    def test_only_literal_false_disables(self):
        body = {"q": "knead the dough", "source_id": B, "n": 8}
        for v in (True, None, 0, "false"):
            self.assertEqual(self.post_raw({**body, "frames": v}), self.legacy_raw(body))


# ---------------------------------------------------------------- T-1
KNOWN = [B, C, D, A, "dQw4w9WgXcQ", "M7lc1UVf-VE"]


class ResolveSourceIdTests(unittest.TestCase):
    def test_observed_typos_resolve(self):
        for typo in TYPOS:
            with self.subTest(typo=typo):
                self.assertEqual(server.nearest_unique_source_id(typo, KNOWN), B)
                self.assertEqual(server.resolve_source_ids([typo], KNOWN),
                                 ([B], [{"from": typo, "to": B}], []))

    def test_exact_id_passes_through(self):
        self.assertEqual(server.resolve_source_ids([B, C], KNOWN), ([B, C], [], []))

    def test_random_id_unknown(self):
        self.assertEqual(server.resolve_source_ids(["Zq9xK2mPw7L"], KNOWN),
                         ([], [], ["Zq9xK2mPw7L"]))

    def test_three_edits_is_too_far(self):
        self.assertIsNone(server.nearest_unique_source_id("6eGf7_XXXrQ", KNOWN))

    def test_two_candidate_tie_unknown(self):
        known = ["aaaaaaaaaaa", "aaaaaaaaabb"]
        self.assertIsNone(server.nearest_unique_source_id("aaaaaaaaaab", known))
        self.assertEqual(server.resolve_source_ids(["aaaaaaaaaab"], known),
                         ([], [], ["aaaaaaaaaab"]))

    def test_mixed_and_deduplicated(self):
        got = server.resolve_source_ids([B, TYPOS[0], "nope", TYPOS[3]], KNOWN)
        self.assertEqual(got, ([B], [{"from": TYPOS[0], "to": B}, {"from": TYPOS[3], "to": B}],
                               ["nope"]))

    def test_separation_metric(self):
        self.assertEqual(server.min_source_id_separation(["abcdefghijk", "abcdefgxyzk"]), 3)
        self.assertEqual(server.min_source_id_separation(["abcDEF", "ABCdef"]), 0)  # case-only
        self.assertIsNone(server.min_source_id_separation(["only1"]))
        self.assertTrue(server.source_id_resolution_safe(KNOWN))

    def test_boot_check_disables_when_ids_too_close(self):
        crowded = KNOWN + ["6eGf7_VSxyz"]          # 3 edits from B: < 5
        self.assertFalse(server.source_id_resolution_safe(crowded))
        # a typo that would be a unique match is still NOT resolved
        self.assertEqual(server.nearest_unique_source_id(TYPOS[0], crowded), B)
        self.assertEqual(server.resolve_source_ids([TYPOS[0], B], crowded),
                         ([B], [], [TYPOS[0]]))

    def test_boot_check_logs(self):
        with mock.patch.object(server, "RETRIEVE_RESOLVE_SOURCE_IDS", True), \
                mock.patch.object(server, "_known_source_ids", return_value=KNOWN + ["6eGf7_VSxyz"]), \
                self.assertLogs(server.app.logger, level="WARNING") as logs:
            server._boot_check_source_id_resolution()
        self.assertIn("DISABLED", "\n".join(logs.output))
        with mock.patch.object(server, "RETRIEVE_RESOLVE_SOURCE_IDS", False), \
                mock.patch.object(server, "_known_source_ids") as known:
            server._boot_check_source_id_resolution()
        known.assert_not_called()


class ResolveEndpointTests(FixtureCase):
    def test_typo_resolves_and_reports(self):
        self.flags(RETRIEVE_RESOLVE_SOURCE_IDS=True)
        for typo in TYPOS:
            resp = self.post({"q": "knead the dough", "source_id": typo, "n": 8})
            self.assertEqual(resp["scope_resolved"], [{"from": typo, "to": B}])
            self.assertNotIn("unknown_source_ids", resp)
            direct = self.post({"q": "knead the dough", "source_id": B, "n": 8})
            self.assertEqual(resp["results"], direct["results"])
            self.assertTrue(resp["results"])

    def test_unknown_only_returns_empty_not_corpus(self):
        self.flags(RETRIEVE_RESOLVE_SOURCE_IDS=True)
        resp = self.post({"q": "knead the dough", "source_ids": ["Zq9xK2mPw7L", "nope"]})
        self.assertEqual(resp, {"query": "knead the dough", "results": [],
                                "unknown_source_ids": ["Zq9xK2mPw7L", "nope"]})

    def test_mixed_folder(self):
        self.flags(RETRIEVE_RESOLVE_SOURCE_IDS=True)
        resp = self.post({"q": "river piano", "source_ids": [C, TYPOS[2], "nope"], "n": 30,
                          "frames": False})
        self.assertEqual(resp["scope_resolved"], [{"from": TYPOS[2], "to": B}])
        self.assertEqual(resp["unknown_source_ids"], ["nope"])
        self.assertTrue({r["source_id"] for r in resp["results"]} <= {B, C})

    def test_exact_ids_byte_identical(self):
        self.flags(RETRIEVE_RESOLVE_SOURCE_IDS=True)
        for scope in ({"source_id": B}, {"source_ids": [B, C, D]}, {}):
            body = {"q": "knead the dough", "n": 8, **scope}
            self.assertEqual(self.post_raw(body), self.legacy_raw(body))

    def test_flag_off_typo_is_todays_empty(self):
        resp = self.post({"q": "knead the dough", "source_id": TYPOS[0]})
        self.assertEqual(resp, {"query": "knead the dough", "results": []})


if __name__ == "__main__":
    unittest.main(verbosity=1)
