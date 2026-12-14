"""TR-4-8 / I-TR10: the vertical never has more than one capability run in flight. Starting a draft goes through
the substrate's own run route (so a draft is an ordinary capability run, trial or promoted); this module only
adds the guard and the "chat will be slower" notice."""
import sys

import artifacts

TRIAGE_CAPABILITIES = ("draft_triage_rows", "explain_triage")
SLOW_NOTICE = "Chat will be slower while this runs (one model, shared with the chat)."


def in_flight():
    """Triage runs that are queued or running."""
    live = []
    for name in TRIAGE_CAPABILITIES:
        live += [r for r in artifacts.list_runs(manifest_name=name, limit=20) if r.get("state") in ("queued", "running")]
    return live


def start_draft(body, post=None):
    """-> (http_status, payload). `post(path, json)` is injectable for tests; default = the app's own route."""
    live = in_flight()
    if live:
        return 409, {"error": "a triage run is already in progress; wait for it to finish", "run_id": live[0].get("run_id") or live[0].get("id")}
    if post is None:
        srv = sys.modules["server"]
        client = srv.app.test_client()

        def post(path, payload):
            r = client.post(path, json=payload, headers={"X-API-Key": srv.API_KEY})
            return r.status_code, (r.get_json() or {})
    payload = {k: body[k] for k in ("source_id", "text", "trial") if k in body}
    status, data = post("/capabilities/draft_triage_rows/run", payload)
    if status == 202:
        data = dict(data, notice=SLOW_NOTICE)
    return status, data
