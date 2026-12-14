"""TR-1-1/1-2/1-3: row validation, vertical-owned DDL, seed import and row CRUD.

artifacts.db is authoritative for rows (ADR-TR2). Image packs under packs/ are
seeds: imported only for ids absent from the DB; a newer seed version raises the
`seed_update` flag and never overwrites an edited row. The three tables are
created here with CREATE IF NOT EXISTS when the blueprint registers (BC-2) and
are not part of the snapshot family (import_snapshot never touches them).
"""
import glob
import json
import os
import re
import time

import artifacts

HERE = os.path.dirname(os.path.abspath(__file__))
PACKS_DIR = os.path.join(HERE, "packs")
MAX_PATTERN = 300
STATUSES = ("draft", "active", "quarantined", "retired")

DDL = (
    """CREATE TABLE IF NOT EXISTS triage_rows (
  pack TEXT NOT NULL,
  id TEXT NOT NULL,
  version INTEGER NOT NULL,
  status TEXT NOT NULL,
  family TEXT NOT NULL,
  rank INTEGER NOT NULL,
  layer TEXT NOT NULL,
  seed_version INTEGER,
  seed_update INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL,
  raw_json TEXT NOT NULL,
  PRIMARY KEY (pack, id)
)""",
    """CREATE TABLE IF NOT EXISTS triage_progress (
  pack TEXT NOT NULL,
  row_id TEXT NOT NULL,
  drill_type TEXT NOT NULL,
  family TEXT NOT NULL,
  box INTEGER NOT NULL DEFAULT 1,
  due_at INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0,
  correct INTEGER NOT NULL DEFAULT 0,
  times_json TEXT NOT NULL DEFAULT '[]',
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (pack, row_id, drill_type)
)""",
    """CREATE TABLE IF NOT EXISTS triage_explanations (
  pack TEXT NOT NULL,
  row_id TEXT NOT NULL,
  row_version INTEGER NOT NULL,
  other_id TEXT NOT NULL,
  manifest_version TEXT NOT NULL,
  model_id TEXT NOT NULL,
  explanation TEXT NOT NULL,
  cites_json TEXT NOT NULL DEFAULT '[]',
  created_at INTEGER NOT NULL,
  PRIMARY KEY (pack, row_id, row_version, other_id, manifest_version, model_id)
)""",
)
TABLES = ("triage_rows", "triage_progress", "triage_explanations")


# ---- validation (JSON-Schema subset, driven by schema.json) -------------------

def load_schema():
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        return json.load(f)


_TYPES = {"string": str, "integer": int, "object": dict, "array": list}


def _check(value, spec, path, errs):
    t = spec.get("type")
    if t:
        ok = isinstance(value, _TYPES[t]) and not (t == "integer" and isinstance(value, bool))
        if not ok:
            errs.append({"field": path, "error": f"expected {t}"})
            return
    if "enum" in spec and value not in spec["enum"]:
        errs.append({"field": path, "error": f"must be one of {spec['enum']}"})
    if isinstance(value, str) and len(value) < spec.get("minLength", 0):
        errs.append({"field": path, "error": "too short"})
    if isinstance(value, int) and "minimum" in spec and value < spec["minimum"]:
        errs.append({"field": path, "error": f"must be >= {spec['minimum']}"})
    if isinstance(value, list):
        if len(value) < spec.get("minItems", 0):
            errs.append({"field": path, "error": f"needs at least {spec['minItems']} item(s)"})
        for i, item in enumerate(value):
            if "items" in spec:
                _check(item, spec["items"], f"{path}[{i}]", errs)
    if isinstance(value, dict):
        for req in spec.get("required", ()):
            if req not in value:
                errs.append({"field": f"{path}.{req}" if path else req, "error": "required"})
        for k, sub in spec.get("properties", {}).items():
            if k in value:
                _check(value[k], sub, f"{path}.{k}" if path else k, errs)
        kinds = spec.get("kinds")
        if kinds:
            kind = value.get("kind")
            if kind not in kinds:
                errs.append({"field": f"{path}.kind", "error": f"must be one of {sorted(kinds)}"})
            else:
                for req in kinds[kind]["required"]:
                    if req not in value:
                        errs.append({"field": f"{path}.{req}", "error": f"required for kind {kind}"})


def validate_row(row):
    """Field-level errors for one row: [{field, error}], empty when valid."""
    errs = []
    if not isinstance(row, dict):
        return [{"field": "", "error": "row must be an object"}]
    schema = load_schema()
    _check(row, schema, "", errs)
    docs = row.get("docs")
    if docs == "none-known":  # explicit "no docs page known" (I-TR6)
        errs = [e for e in errs if not e["field"].startswith("docs")]
    if isinstance(row.get("docs"), list):
        for i, d in enumerate(row["docs"]):
            if isinstance(d, dict) and not re.match(r"^https?://", str(d.get("url", ""))):
                errs.append({"field": f"docs[{i}].url", "error": "must be an http(s) URL"})
    for i, item in enumerate(row.get("proves_it") or []):
        if isinstance(item, dict):
            for k in ("text", "pattern", "key", "equals", "within"):
                if k in item and (not isinstance(item[k], (str, int) if k == "equals" else str) or isinstance(item[k], bool) or not str(item[k]).strip()):
                    errs.append({"field": f"proves_it[{i}].{k}", "error": "must be a non-empty string"})
            if isinstance(item.get("pattern"), str) and len(item["pattern"]) > MAX_PATTERN:
                errs.append({"field": f"proves_it[{i}].pattern", "error": f"longer than {MAX_PATTERN} chars"})
        if isinstance(item, dict) and item.get("kind") == "regex" and isinstance(item.get("pattern"), str):
            try:
                re.compile(item.get("pattern", ""))
            except re.error as e:
                errs.append({"field": f"proves_it[{i}].pattern", "error": f"invalid regex: {e}"})
    return errs


# ---- tables -------------------------------------------------------------------

_ready = False


def ensure_tables():
    """Idempotent DDL (CREATE IF NOT EXISTS) plus the seed import; best effort
    callers wrap it. Returns True once the tables exist."""
    global _ready
    if _ready:
        return True
    conn = artifacts.connect()
    try:
        with conn:
            for ddl in DDL:
                conn.execute(ddl)
    finally:
        conn.close()
    import_seeds()
    _ready = True
    return True


def reset_ready():  # tests point ARTIFACTS_DB at a fresh file
    global _ready
    _ready = False


def seed_files():
    return sorted(p for p in glob.glob(os.path.join(PACKS_DIR, "*.json"))
                  if not os.path.basename(p).startswith("_"))


def load_pack_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def import_pack(pack_doc, conn):
    """Seed one pack document: absent ids are inserted; an existing id is never
    overwritten, only flagged `seed_update` when the seed's row version is newer
    than the version it was seeded from (ADR-TR2). Returns (inserted, flagged)."""
    name = pack_doc["pack"]
    inserted = flagged = 0
    for raw in pack_doc.get("rows", []):
        row = dict(raw, pack=name)
        row.setdefault("version", 1)
        errs = validate_row(row)
        if errs:
            raise ValueError(f"seed row {row.get('id')!r} invalid: {errs}")
        cur = conn.execute("SELECT seed_version FROM triage_rows WHERE pack=? AND id=?", (name, row["id"])).fetchone()
        now = int(time.time())
        if cur is None:
            if row["status"] == "active":  # a seed is not exempt from the I-TR6 gate
                from . import lint
                if lint.lint_row(row, [dict(r, pack=name) for r in pack_doc["rows"]]):
                    row["status"] = "draft"
            conn.execute(
                "INSERT INTO triage_rows (pack,id,version,status,family,rank,layer,seed_version,seed_update,updated_at,raw_json)"
                " VALUES (?,?,?,?,?,?,?,?,0,?,?)",
                (name, row["id"], row["version"], row["status"], row["family"], row["rank"], row["layer"],
                 row["version"], now, json.dumps(row)))
            inserted += 1
        elif (cur["seed_version"] or 0) < row["version"]:
            conn.execute("UPDATE triage_rows SET seed_update=? WHERE pack=? AND id=?", (row["version"], name, row["id"]))
            flagged += 1
    return inserted, flagged


def import_seeds(paths=None):
    conn = artifacts.connect()
    try:
        for p in (paths if paths is not None else seed_files()):
            try:  # one bad pack must not block the others
                with conn:
                    import_pack(load_pack_file(p), conn)
            except Exception:  # noqa: BLE001
                import logging
                logging.getLogger(__name__).exception("triage: seed pack %s skipped", p)
    finally:
        conn.close()


# ---- rows ---------------------------------------------------------------------

def _load(r):
    row = json.loads(r["raw_json"])
    row["status"], row["version"] = r["status"], r["version"]
    row["seed_update"] = bool(r["seed_update"])
    return row


def list_rows(pack, status=None, include_retired=True):
    ensure_tables()
    sql, args = "SELECT * FROM triage_rows WHERE pack=?", [pack]
    if status:
        sql += " AND status=?"
        args.append(status)
    elif not include_retired:
        sql += " AND status!='retired'"
    conn = artifacts.connect()
    try:
        rows = conn.execute(sql + " ORDER BY family, rank, id", args).fetchall()
    finally:
        conn.close()
    return [_load(r) for r in rows]


def get_row(pack, row_id):
    ensure_tables()
    conn = artifacts.connect()
    try:
        r = conn.execute("SELECT * FROM triage_rows WHERE pack=? AND id=?", (pack, row_id)).fetchone()
    finally:
        conn.close()
    return _load(r) if r else None


def put_row(row, status=None):
    """Create or edit. Every edit bumps `version`. Returns the stored row."""
    ensure_tables()
    old = get_row(row["pack"], row["id"])
    version = (old["version"] + 1) if old else 1
    stored = dict(row, version=version)
    if status:
        stored["status"] = status
    stored.pop("seed_update", None)
    seed_version = None
    errs = validate_row(stored)
    if errs:
        raise ValueError(errs)
    conn = artifacts.connect()
    try:
        with conn:
            cur = conn.execute("SELECT seed_version, seed_update FROM triage_rows WHERE pack=? AND id=?",
                               (stored["pack"], stored["id"])).fetchone()
            if cur:  # editing acknowledges the offered seed version, so it is not offered again
                seed_version = cur["seed_update"] or cur["seed_version"]
            conn.execute(
                "INSERT INTO triage_rows (pack,id,version,status,family,rank,layer,seed_version,seed_update,updated_at,raw_json)"
                " VALUES (?,?,?,?,?,?,?,?,0,?,?)"
                " ON CONFLICT(pack,id) DO UPDATE SET version=excluded.version, status=excluded.status,"
                " family=excluded.family, rank=excluded.rank, layer=excluded.layer, seed_update=0, seed_version=excluded.seed_version,"
                " updated_at=excluded.updated_at, raw_json=excluded.raw_json",
                (stored["pack"], stored["id"], version, stored["status"], stored["family"], stored["rank"],
                 stored["layer"], seed_version, int(time.time()), json.dumps(stored)))
    finally:
        conn.close()
    return get_row(stored["pack"], stored["id"])


def set_status(pack, row_id, status):
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    ensure_tables()
    conn = artifacts.connect()
    try:
        with conn:
            n = conn.execute("UPDATE triage_rows SET status=?, updated_at=? WHERE pack=? AND id=?",
                             (status, int(time.time()), pack, row_id)).rowcount
    finally:
        conn.close()
    return get_row(pack, row_id) if n else None


def pack_summary():
    """[{pack, counts:{status:n}, seed_updates:n}] over the DB."""
    ensure_tables()
    conn = artifacts.connect()
    try:
        rows = conn.execute("SELECT pack, status, COUNT(*) n, SUM(seed_update) su FROM triage_rows GROUP BY pack, status").fetchall()
    finally:
        conn.close()
    out = {}
    for r in rows:
        p = out.setdefault(r["pack"], {"pack": r["pack"], "counts": {}, "seed_updates": 0})
        p["counts"][r["status"]] = r["n"]
        p["seed_updates"] += r["su"] or 0
    return sorted(out.values(), key=lambda p: p["pack"])


def pack_meta(pack):
    """Pack-level data (layer order, command aliases) from the seed file."""
    for p in seed_files() + sorted(glob.glob(os.path.join(PACKS_DIR, "_*.json"))):
        doc = load_pack_file(p)
        if doc.get("pack") == pack:
            return {k: v for k, v in doc.items() if k != "rows"}
    return {"pack": pack, "layers": [], "aliases": {}}
