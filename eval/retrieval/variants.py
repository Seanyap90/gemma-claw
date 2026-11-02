"""RS-0 / RETRIEVAL-SPEC simulation: /retrieve ranking variants, offline.

Runs inside media-worker (needs retrieval.db, sqlite_vec and the MiniLM model). Use
`eval/retrieval/run.sh`, which copies this file and the fixtures to a unique /tmp dir
in the container and removes it afterwards. Direct use:
  python3 variants.py fidelity [--lists 40] FIX.jsonl...      # GATE: replica == live /retrieve
  python3 variants.py eval [--json OUT] FIX.jsonl...          # metrics per (origin, variant) group
  python3 variants.py baseline-check BASELINE.json FIX.jsonl  # synthetic/base vs stored §3.1, ±tol
  python3 variants.py candidates FIX.jsonl                    # labelling aid (top-k union + snippets)
  python3 variants.py dump FIX.jsonl                          # A0/A1 passages for answer_sim.py

`current` reproduces server.py /retrieve (2026-10-27) ranking exactly: raw
FTS5 MATCH (errors -> no BM25), corpus-wide dense k (200 scoped / 20 not),
RRF k=60, post-fusion source filter, visual quota n//2 on scoped queries.
Each flag turns on one RETRIEVAL-SPEC change. The DB is opened read-only.

Fixture rows (JSONL): qid, origin ("synthetic" | "real"), variant ("base" | "paraphrase" |
"pasted"), parent_qid (variants only), source_id, question, chunk_index + content_type (the
primary gold chunk, or null), optional `gold` (a list of chunk indexes of the row's
content_type, or of [chunk_index, content_type] pairs; null = unlabelled), skip.
Rows whose gold resolves to nothing are excluded from recall/MRR but still counted in the
passages-returned stats (how often a scoped query gets < 8 or 0 passages, RS-2).
"""
import hashlib, json, os, re, sqlite3, sys, urllib.request
from collections import defaultdict
from itertools import zip_longest

import numpy as np
import sqlite_vec
from sentence_transformers import SentenceTransformer

DB = "/home/goclaw/.goclaw/memory/retrieval.db"
STOP = set("""a an the and or of to in on for with is are was were be been do does did how what where
why when which who whom i my me we our you your it its this that these those can could should would will
here there have has had from by as at into using use like about if then so not no yes just also any some
all get got want need make way thing things please tell explain show between vs""".split())

db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)  # read-only: the eval never writes
db.enable_load_extension(True)
sqlite_vec.load(db)
model = SentenceTransformer("all-MiniLM-L6-v2")
META = {r[0]: (r[1], r[2], r[3], r[4]) for r in db.execute(
    "SELECT id, source_id, chunk_index, content_type, frame_path FROM chunks")}
_emb_cache = {}
_q_cache = {}


def encode(q):
    """model.encode with a memo: the same question is ranked by several variants."""
    if q not in _q_cache:
        _q_cache[q] = model.encode(q)
    return _q_cache[q]


def fts_or(q):
    toks = [t for t in re.findall(r"[a-z0-9]+", q.lower()) if len(t) > 1 and t not in STOP]
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(toks))


def emb(rowid):
    if rowid not in _emb_cache:
        b = db.execute("SELECT embedding FROM chunks_vec WHERE rowid=?", (rowid,)).fetchone()[0]
        _emb_cache[rowid] = np.frombuffer(b, dtype=np.float32)
    return _emb_cache[rowid]


def rrf(bm, vec, k=60):
    s = defaultdict(float)
    for i, r in enumerate(bm):
        s[r] += 1 / (k + i + 1)
    for i, r in enumerate(vec):
        s[r] += 1 / (k + i + 1)
    return sorted(s, key=s.get, reverse=True)


def retrieve(q, sids=None, n=8, bm25_sanitize=False, scoped_dense=False, visual_quota=True, stats=None):
    sids_set = set(sids) if sids else None
    # --- BM25 arm
    match = fts_or(q) if bm25_sanitize else q
    sql = "SELECT rowid FROM chunks_fts WHERE text MATCH ?"
    params = [match]
    if sids:
        sql += f" AND source_id IN ({','.join('?' * len(sids))})"
        params += list(sids)
    sql += " ORDER BY rank LIMIT ?"
    params.append(200 if sids else 20)
    try:
        bm = [r[0] for r in db.execute(sql, params)] if match else []
        if stats is not None:
            stats["bm25_zero" if not bm else "bm25_hits"] += 1
    except sqlite3.OperationalError:
        bm = []
        if stats is not None:
            stats["bm25_error"] += 1
    # --- dense arm
    qv = encode(q)
    if sids and scoped_dense:
        rows = [r for r, m in META.items() if m[0] in sids_set]
        qn = qv / np.linalg.norm(qv)
        vec = sorted(rows, key=lambda r: -float(np.dot(qn, emb(r) / np.linalg.norm(emb(r)))))[:200]
    else:
        vec = [r[0] for r in db.execute(
            "SELECT rowid FROM chunks_vec WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (sqlite_vec.serialize_float32(qv.tolist()), 200 if sids else 20))]
    fuse_top = 200 if sids else max(n * 4, 20)
    ranked = [r for r in rrf(bm, vec)[:fuse_top] if not sids_set or META[r][0] in sids_set]
    if sids and visual_quota:
        vis = [i for i, r in enumerate(ranked) if META[r][3]]
        quota = min(len(vis), max(1, n // 2))
        keep = set(vis[:quota])
        for i in range(len(ranked)):
            if len(keep) >= n:
                break
            keep.add(i)
        out = [ranked[i] for i in sorted(keep)][:n]
    else:
        out = ranked[:n]
    return [(META[r][0], META[r][1], META[r][2]) for r in out]


VARIANTS = {
    "current": {},
    "+bm25": {"bm25_sanitize": True},
    "+scoped": {"bm25_sanitize": True, "scoped_dense": True},
    "+noquota": {"bm25_sanitize": True, "scoped_dense": True, "visual_quota": False},
    "scoped_only": {"scoped_dense": True},
    "noquota_only": {"visual_quota": False},
}


def live(q, sid):
    body = {"q": q, "n": 8, **({"source_id": sid} if sid else {})}
    req = urllib.request.Request("http://localhost:9000/retrieve", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "X-API-Key": os.environ.get("MEDIA_WORKER_API_KEY", "")})
    return [(r["source_id"], r["chunk_index"], r["content_type"]) for r in json.load(urllib.request.urlopen(req))["results"]]


def load(path):
    return [json.loads(l) for l in open(path) if l.strip()]


def load_all(paths):
    rows = []
    for p in paths:
        for x in load(p):
            x.setdefault("origin", "synthetic")
            x.setdefault("variant", "base")
            x["_set"] = os.path.basename(p)
            rows.append(x)
    return rows


def usable(x):
    return not x.get("skip") and bool(x.get("question"))


def gold_of(x):
    """The row's gold chunks as (source_id, chunk_index, content_type) triples, or [] when unlabelled."""
    sid, ct = x["source_id"], x.get("content_type")
    if "gold" in x:
        g = x["gold"]
        if not g:
            return []
        return [(sid, e[0], e[1]) if isinstance(e, (list, tuple)) else (sid, e, ct) for e in g]
    if x.get("chunk_index") is None or ct is None:
        return []
    return [(sid, x["chunk_index"], ct)]


def group_key(x):
    """Report group: origin/variant, per fixture set (sets are never pooled, so the §3.1 set
    is reported exactly as stored and real chat turns stay apart from hand-written ones)."""
    return f'{x["origin"]}/{x["variant"]} [{x["_set"].rsplit(".", 1)[0]}]'


GROUP_ORDER = {"synthetic": 0, "real": 1, "hand": 2}


def args_and_paths(argv, opts):
    """Tiny flag parser: opts maps --flag -> default; returns (values, positional)."""
    vals, pos, i = dict(opts), [], 0
    while i < len(argv):
        if argv[i] in opts:
            d = opts[argv[i]]
            vals[argv[i]] = type(d)(argv[i + 1]) if d is not None else argv[i + 1]
            i += 2
        else:
            pos.append(argv[i])
            i += 1
    return vals, pos


# ---------------------------------------------------------------- fidelity (gate)
def fidelity(paths, lists=40):
    """Replica `current` vs live /retrieve. Each picked question yields two lists (scoped to its
    source, and library-wide). Questions are picked round-robin over (origin, source_id), so real
    turns (whose raw text often parses as FTS5, i.e. the BM25 arm is exercised) and every source
    are covered. Returns False (exit 1) unless every list is identical."""
    pool = defaultdict(list)
    for x in load_all(paths):
        if usable(x) and x["variant"] == "base":
            pool[(x["origin"], x["source_id"])].append(x)
    for k in pool:
        pool[k].sort(key=lambda x: (x.get("qid") or "", x["question"]))
    by_origin = defaultdict(list)
    for k in sorted(pool):
        by_origin[k[0]].append(k)
    keys = [k for tier in zip_longest(*by_origin.values()) for k in tier if k]  # alternate origins
    picked, depth = [], 0
    want = (lists + 1) // 2
    while len(picked) < want and any(depth < len(pool[k]) for k in keys):
        for k in keys:
            if depth < len(pool[k]) and len(picked) < want:
                picked.append(pool[k][depth])
        depth += 1
    same = total = 0
    stats = defaultdict(int)
    for x in picked:
        for sid in (x["source_id"], None):
            a = retrieve(x["question"], [sid] if sid else None, stats=stats)
            b = live(x["question"], sid)
            total += 1
            same += a == b
            if a != b:
                print("DIFF", x.get("qid"), sid, repr(x["question"][:60]), a[:3], b[:3])
    origins = defaultdict(int)
    for x in picked:
        origins[x["origin"]] += 1
    print(f"fidelity: {same}/{total} identical result lists  "
          f"(questions by origin {dict(origins)}, sources {len({x['source_id'] for x in picked})}, "
          f"replica bm25 arm {dict(stats)})")
    return same == total and total >= lists


# ---------------------------------------------------------------- eval
SCOPES = {"source": list(VARIANTS), "corpus": ["current", "+bm25"]}  # scoped_dense / quota act on scoped only


def score_group(qs, scope, flags):
    stats = defaultdict(int)
    per = defaultdict(lambda: [0, 0, 0, 0])  # strict, ±1, source-hit, total (labelled rows only)
    mrr, npass = 0.0, defaultdict(int)
    for x in qs:
        sid = x["source_id"]
        res = retrieve(x["question"], [sid] if scope == "source" else None, stats=stats, **flags)
        if len(res) < 8:
            npass["lt8"] += 1
        if not res:
            npass["zero"] += 1
        gold = gold_of(x)
        if not gold:
            continue
        p = per[(sid[:12], gold[0][2])]
        p[3] += 1
        ranks = [res.index(g) for g in gold if g in res]
        if ranks:
            p[0] += 1
            mrr += 1 / (min(ranks) + 1)
        if any(r[0] == sid and r[2] == g[2] and abs(r[1] - g[1]) <= 1 for r in res for g in gold):
            p[1] += 1
        if any(r[0] == sid for r in res):
            p[2] += 1
    tot = [sum(v[i] for v in per.values()) for i in range(4)]
    n = tot[3] or 1
    return {"n_labelled": tot[3], "n_rows": len(qs),
            "recall8": round(tot[0] / n, 3), "pm1": round(tot[1] / n, 3),
            "source_hit": round(tot[2] / n, 3), "mrr": round(mrr / n, 3),
            "passages_lt8": npass["lt8"], "passages_zero": npass["zero"], "bm25": dict(stats),
            "per_source": {f"{k[0]} {k[1]}": [v[0], v[1], v[3]] for k, v in sorted(per.items())}}


def run_eval(paths, groups=None):
    by, rows = defaultdict(list), load_all(paths)
    for x in rows:
        if usable(x):
            by[group_key(x)].append(x)
    # Paired control: the base rows each variant set was derived from (same gold), so a
    # variant's drop is read against its own slice, not against the whole base set.
    qid = {x.get("qid"): x for x in rows if x["variant"] == "base"}
    slices = {}
    for g in [g for g in by if "/base " not in g]:
        parents = [qid[x["parent_qid"]] for x in by[g] if x.get("parent_qid") in qid]
        if parents:
            key = tuple(sorted(p["qid"] for p in parents))
            slices.setdefault(key, [parents, []])[1].append(g.split("/")[1].split(" ")[0])
    for parents, names in slices.values():
        by[f'{parents[0]["origin"]}/base-slice(parents of {"+".join(names)}) '
           f'[{parents[0]["_set"].rsplit(".", 1)[0]}]'] = parents
    out = {}
    for g in sorted(by, key=lambda g: (GROUP_ORDER.get(g.split("/")[0], 9), "/base " not in g, g)):
        if groups and g not in groups:
            continue
        out[g] = {scope: {name: score_group(by[g], scope, VARIANTS[name]) for name in names}
                  for scope, names in SCOPES.items()}
    return out


def print_eval(res):
    for g, scopes in res.items():
        m0 = scopes["source"]["current"]
        print(f"\n# group {g}  rows={m0['n_rows']}  labelled={m0['n_labelled']} "
              f"(recall/MRR over labelled rows only; passages counts over all rows)")
        for scope, ms in scopes.items():
            print(f"## scope={scope}")
            for name, m in ms.items():
                print(f"  {name:12} recall@8 {m['recall8']:.3f}  ±1 {m['pm1']:.3f}  source-hit {m['source_hit']:.3f}"
                      f"  MRR {m['mrr']:.3f}  <8 passages {m['passages_lt8']}/{m['n_rows']}"
                      f"  zero {m['passages_zero']}  bm25 {m['bm25']}")
                if scope == "source" and name in ("current", "+noquota"):
                    for k, (s, l, t) in m["per_source"].items():
                        print(f"       {k:24} {s:3}/{t:<3} strict  {l:3} ±1")
    print("\n# summary (recall@8 over labelled rows; scoped <8 / zero passages over all rows, `current`)")
    print(f"  {'group':58} {'rows':>4} {'lab':>4}  {'src cur':>7} {'+bm25':>6} {'+scop':>6} {'+noq':>6}"
          f"  {'lib cur':>7} {'+bm25':>6}  {'<8':>4} {'zero':>4}")
    for g, sc in res.items():
        s_, c_ = sc["source"], sc["corpus"]
        print(f"  {g:58} {s_['current']['n_rows']:4} {s_['current']['n_labelled']:4}  "
              f"{s_['current']['recall8']:7.3f} {s_['+bm25']['recall8']:6.3f} {s_['+scoped']['recall8']:6.3f} "
              f"{s_['+noquota']['recall8']:6.3f}  {c_['current']['recall8']:7.3f} {c_['+bm25']['recall8']:6.3f}  "
              f"{s_['current']['passages_lt8']:4} {s_['current']['passages_zero']:4}")


def fixture_digest(path):
    """Hash of what the metrics depend on (question, source, gold, skip), not of extra columns."""
    h = hashlib.sha256()
    for x in load(path):
        h.update(json.dumps([x.get("question"), x["source_id"], x.get("chunk_index"), x.get("content_type"),
                             x.get("gold"), bool(x.get("skip"))]).encode())
    return h.hexdigest()


def baseline_check(baseline_path, fixture_path):
    """Re-run the eval on the stored fixture and compare every stored metric within ±tolerance."""
    base = json.load(open(baseline_path))
    tol = base["tolerance"]
    if fixture_digest(fixture_path) != base["fixture_digest"]:
        print("WARN: fixture digest differs from the baseline's: the comparison is not like-for-like")
    res = run_eval([fixture_path], groups={base["group"]})[base["group"]]
    ok = True
    print(f"baseline-check vs {os.path.basename(baseline_path)} (group {base['group']}, tolerance ±{tol})")
    for scope, ms in base["metrics"].items():
        for name, want in ms.items():
            got = res[scope][name]
            for metric, v in want.items():
                d = got[metric] - v
                flag = "ok" if abs(d) <= tol + 1e-9 else "FAIL"
                ok &= flag == "ok"
                print(f"  {flag:4} {scope:6} {name:12} {metric:10} spec {v:.3f}  got {got[metric]:.3f}  Δ {d:+.3f}")
    print("baseline-check:", "PASS" if ok else "FAIL")
    return ok


# ---------------------------------------------------------------- labelling aid, dump
def candidates(path, k=12):
    """For hand-labelling: the union of each variant's scoped top-k for the question, with a
    snippet per chunk, so a labeller can pick the gold chunk(s) or leave gold null."""
    text = {(r[0], r[1], r[2]): r[3] for r in db.execute(
        "SELECT source_id, chunk_index, content_type, text FROM chunks")}
    for x in load(path):
        if not usable(x):
            continue
        sid, seen = x["source_id"], []
        for flags in VARIANTS.values():
            for r in retrieve(x["question"], [sid], n=k, **flags):
                if r not in seen:
                    seen.append(r)
        print(json.dumps({"qid": x.get("qid"), "question": x["question"][:600],
                          "candidates": [[c, t[0], re.sub(r"\s+", " ", text[(s, c, t)])[:300]]
                                         for s, c, t in seen]}))


def dump(path):
    """Passages per selected question for the answer simulation: the live
    /retrieve result (arm A0) and the fixed pipeline (arm A1), with text."""
    text = {(r[0], r[1], r[2]): r[3] for r in db.execute(
        "SELECT source_id, chunk_index, content_type, text FROM chunks")}
    for x in load(path):
        sid = x["source_id"]
        a0 = live(x["question"], sid)
        a1 = retrieve(x["question"], [sid], **VARIANTS["+noquota"])
        x["passages"] = {arm: [{"source_id": s, "chunk_index": c, "content_type": t, "text": text[(s, c, t)]}
                               for s, c, t in res] for arm, res in (("A0", a0), ("A1", a1))}
        print(json.dumps(x))


def main(argv):
    cmd, rest = (argv[0] if argv else ""), argv[1:]
    if cmd == "fidelity":
        o, paths = args_and_paths(rest, {"--lists": 40})
        return 0 if fidelity(paths, o["--lists"]) else 1
    if cmd == "eval":
        o, paths = args_and_paths(rest, {"--json": None})
        res = run_eval(paths)
        print_eval(res)
        if o["--json"]:
            with open(o["--json"], "w") as f:
                json.dump(res, f, indent=1)
        return 0
    if cmd == "baseline-check":
        return 0 if baseline_check(rest[0], rest[1]) else 1
    if cmd == "digest":
        print(fixture_digest(rest[0]))
        return 0
    if cmd == "candidates":
        candidates(rest[0])
        return 0
    if cmd == "dump":
        dump(rest[0])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


