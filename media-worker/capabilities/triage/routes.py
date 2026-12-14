"""TR-1-6: /triage/* routes (X-API-Key enforced app-wide by server.before_request).

Rows live in artifacts.db (store.py); the matcher and lint are pure code. Nothing
here calls a model (I-TR2) and nothing here writes the corpus, CKOs, corrections,
anchors, notes, cards or chat (I-TR1).
"""
import logging
import re

from flask import Blueprint, jsonify, request

from . import anchors, drills, explain, lint, match, runs, store, tidy

bp = Blueprint("triage", __name__)
log = logging.getLogger(__name__)

try:  # create the vertical's tables at registration; routes retry lazily if this fails
    store.ensure_tables()
except Exception:  # noqa: BLE001
    log.exception("triage: could not create tables at registration; will retry per request")


def _pack_arg():
    pack = request.args.get("pack") or (request.get_json(silent=True) or {}).get("pack")
    return pack


@bp.get("/triage/packs")
def packs():
    return jsonify(packs=store.pack_summary())


@bp.get("/triage/families")
def families():
    pack = _pack_arg()
    if not pack:
        return jsonify(error="pack required"), 400
    meta = store.pack_meta(pack)
    fams = {}
    for r in store.list_rows(pack, status="active"):
        fams.setdefault(r["family"], []).append(r)
    cards = []
    for fam, rows in fams.items():
        rows.sort(key=lambda x: x["rank"])
        cards.append({"family": fam, "layer": rows[0]["layer"], "symptom": rows[0]["symptom"],
                      "first_command": (rows[0].get("family_meta") or {}).get("first_command", []),
                      "rows": rows})
    order = meta.get("layers") or []
    cards.sort(key=lambda c: (order.index(c["layer"]) if c["layer"] in order else len(order), c["layer"], c["family"]))
    return jsonify(pack=pack, layers=order, families=cards)


@bp.get("/triage/rows")
def rows():
    pack = _pack_arg()
    if not pack:
        return jsonify(error="pack required"), 400
    return jsonify(pack=pack, rows=store.list_rows(pack, status=request.args.get("status")))


@bp.get("/triage/rows/<path:row_id>")
def row_get(row_id):
    pack = _pack_arg()
    r = store.get_row(pack, row_id) if pack else None
    return (jsonify(r), 200) if r else (jsonify(error="not found"), 404)


def _precompute(row):
    """Accepting a row queues its explanation pairs (one at a time, only once explain_triage is promoted)."""
    try:
        if row and row.get("status") == "active":
            explain.schedule(row["pack"], row["id"])
    except Exception:  # noqa: BLE001
        log.exception("triage explain schedule")


def _lint_gate(row):
    others = store.list_rows(row["pack"], include_retired=False)
    return lint.lint_row(row, others)


@bp.put("/triage/rows/<path:row_id>")
def row_put(row_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="JSON object required"), 400
    body = dict(body, id=row_id)
    existing = store.get_row(body.get("pack", ""), row_id) if isinstance(body.get("pack"), str) and body.get("pack") else None
    want = body.get("status") or (existing["status"] if existing else "draft")
    body["status"] = want
    errs = store.validate_row(dict(body, version=body.get("version", 1)))
    if errs:
        return jsonify(error="invalid row: " + "; ".join(f"{e['field']} {e['error']}" for e in errs), fields=errs), 422
    if body.pop("create_only", False) and existing:
        return jsonify(error=f"a row with the id {row_id} already exists in {body['pack']}; edit that row instead"), 409
    demoted, issues = False, []
    if want == "active":
        issues = _lint_gate(body)
        if issues:  # active only if lint passes
            want, demoted = "draft", True
    stored = store.put_row(body, status=want)
    _precompute(stored)
    return jsonify(row=stored, lint=issues, demoted=demoted)


@bp.post("/triage/rows/<path:row_id>/status")
def row_status(row_id):
    body = request.get_json(silent=True) or {}
    pack, status = body.get("pack") or request.args.get("pack"), body.get("status")
    if not pack or status not in store.STATUSES:
        return jsonify(error=f"pack and status in {list(store.STATUSES)} required"), 400
    row = store.get_row(pack, row_id)
    if not row:
        return jsonify(error="not found"), 404
    if status == "active":
        issues = _lint_gate(row)
        if issues:
            return jsonify(error="lint failed: " + "; ".join(i["message"] for i in issues), lint=issues), 409
    updated = store.set_status(pack, row_id, status)
    _precompute(updated)
    return jsonify(row=updated)


@bp.post("/triage/match")
def match_route():
    body = request.get_json(silent=True) or {}
    pack, text = body.get("pack"), body.get("text")
    if not pack or not isinstance(text, str):
        return jsonify(error="pack and text required"), 400
    result = match.match(store.list_rows(pack, status="active"), text, truncated=body.get("truncated") is True)
    return jsonify(result)


@bp.post("/triage/lint")
def lint_route():
    pack = _pack_arg()
    if not pack:
        return jsonify(error="pack required"), 400
    return jsonify(pack=pack, **lint.lint_pack(store.list_rows(pack)))


_SEED_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


@bp.get("/triage/drills")
def drills_route():
    pack = _pack_arg()
    if not pack:
        return jsonify(error="pack required"), 400
    try:
        stage, n = int(request.args.get("stage", 1)), int(request.args.get("n", 10))
    except ValueError:
        return jsonify(error="stage and n must be integers"), 400
    seed = request.args.get("seed") or None
    types = tuple(t for t in (request.args.get("types") or "A,B,C").split(",") if t in ("A", "B", "C"))
    if stage not in (1, 2, 3) or not 1 <= n <= 50 or not types or (seed and not _SEED_RE.match(seed)):
        return jsonify(error="stage must be 1-3, n 1-50, types from A,B,C, seed [A-Za-z0-9_-]{1,32}"), 400
    result = drills.generate(pack, family=request.args.get("family") or None, stage=stage, n=n, seed=seed, types=types)
    return jsonify(drills.issue(pack, result))


@bp.post("/triage/drills/grade")
def drills_grade():
    body = request.get_json(silent=True) or {}
    pack, token = body.get("pack"), body.get("drill_id")
    if not pack or not isinstance(token, str):
        return jsonify(error="pack and drill_id required"), 400
    try:
        did = drills.redeem(pack, token)
    except KeyError:
        return jsonify(error="this drill was already graded"), 409
    except ValueError as e:
        return jsonify(error=str(e)), 404
    try:
        res = drills.grade(pack, did, body.get("answer"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    drills.record(pack, did.split(drills.SEP)[0], res.pop("row_id"), res.pop("family"), res["correct"], body.get("ms"))
    return jsonify(res)


@bp.get("/triage/progress")
def progress_route():
    pack = _pack_arg()
    if not pack:
        return jsonify(error="pack required"), 400
    return jsonify(pack=pack, families=drills.stats(pack))


@bp.get("/triage/anchors")
def anchors_route():
    pack = _pack_arg()
    if not pack:
        return jsonify(error="pack required"), 400
    return jsonify(pack=pack, anchors=anchors.check_pack(pack))


@bp.post("/triage/draft")
def draft_route():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not (body.get("source_id") or body.get("text")):
        return jsonify(error="source_id or text required"), 400
    status, data = runs.start_draft(body)
    return jsonify(data), status


@bp.get("/triage/explain")
def explain_route():
    pack, row, other = request.args.get("pack"), request.args.get("row"), request.args.get("other")
    if not (pack and row and other):
        return jsonify(error="pack, row and other required"), 400
    return jsonify(explain.request(pack, row, other))


@bp.get("/triage/explain/progress")
def explain_progress_route():
    pack = _pack_arg()
    if not pack:
        return jsonify(error="pack required"), 400
    return jsonify(pack=pack, **explain.progress(pack))


@bp.post("/triage/tidy")
def tidy_route():
    text = (request.get_json(silent=True) or {}).get("text")
    if not isinstance(text, str):
        return jsonify(error="text required"), 400
    return jsonify(text=tidy.tidy(text))
