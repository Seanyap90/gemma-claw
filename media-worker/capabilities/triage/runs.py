"""TR-4-8 / I-TR10: the vertical never has more than one capability run in flight. Starting a draft goes through
the substrate's own run route (so a draft is an ordinary capability run, trial or promoted); this module only
adds the guard and the "chat will be slower" notice."""
import datetime
import sys
import threading

import artifacts

TRIAGE_CAPABILITIES = ("draft_triage_rows", "explain_triage")
SLOW_NOTICE = "Chat will be slower while this runs (one model, shared with the chat)."


STALE_AFTER_S = 45 * 60   # beyond any manifest's wall clock: a run row left 'running' by a restart must not block for ever
_lock = threading.Lock()


def _age_s(run):
    try:
        t = datetime.datetime.fromisoformat(str(run.get("created_at")).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=datetime.timezone.utc)
        return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds()
    except ValueError:
        return 0


def in_flight(now_age=_age_s):
    """Triage runs that are queued or running (a run older than STALE_AFTER_S is a leftover, not in flight)."""
    live = []
    for name in TRIAGE_CAPABILITIES:
        live += [r for r in artifacts.list_runs(manifest_name=name, limit=20)
                 if r.get("state") in ("queued", "running") and now_age(r) < STALE_AFTER_S]
    return live


def start_draft(body, post=None):
    return start("draft_triage_rows", ("source_id", "text"), body, post)


def start(capability, fields, body, post=None):
    """-> (http_status, payload). `post(path, json)` is injectable for tests; default = the app's own route."""
    with _lock:   # check and enqueue as one step: two clicks cannot both pass the check
        return _start(capability, fields, body, post)


def _start(capability, fields, body, post):
    live = in_flight()
    if live:
        return 409, {"error": "a triage run is already in progress; wait for it to finish", "run_id": live[0].get("run_id")}
    if post is None:
        srv = sys.modules["server"]
        client = srv.app.test_client()

        def post(path, payload):
            r = client.post(path, json=payload, headers={"X-API-Key": srv.API_KEY})
            return r.status_code, (r.get_json() or {})
    # `trial` is deliberately not forwarded: a trial run (the promotion evidence) is started on the capability route
    payload = {k: body[k] for k in fields if isinstance(body.get(k), str)}
    status, data = post(f"/capabilities/{capability}/run", payload)
    if status == 202:
        data = dict(data, notice=SLOW_NOTICE)
    return status, data
