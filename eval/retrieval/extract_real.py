"""E-2: pull real note-chat questions from the frontend artifacts DB (read-only).

Runs inside media-worker (the artifacts DB is mounted at /artifacts); `run.sh real-extract`
does the copy:
  docker exec media-worker python3 /tmp/<dir>/extract_real.py > real_raw.jsonl

One line per user turn whose note is bound to a source the retrieval DB knows:
{qid, origin:"real", note_id, source_id, at, question, n_chunks_in_source}.
Gold labels are NOT produced here. They are added by hand in fixtures/real_labels.jsonl and
merged by `build_fixtures.py real`; gold stays null where the answer chunk is not clear, and
those rows are excluded from recall (they still count for the passages-returned stats).
Both DBs are opened read-only (`mode=ro`).
"""
import json, sqlite3

ART = "file:/artifacts/artifacts.db?mode=ro"
RET = "file:/home/goclaw/.goclaw/memory/retrieval.db?mode=ro"

a = sqlite3.connect(ART, uri=True)
r = sqlite3.connect(RET, uri=True)
nchunks = dict(r.execute("SELECT source_id, count(*) FROM chunks GROUP BY source_id"))
src = {}
for nid, sid, raw in a.execute("SELECT id, source_id, raw_json FROM notes"):
    src[nid] = sid or json.loads(raw).get("sourceId")
for tid, nid, at, raw in a.execute("SELECT id, note_id, at, raw_json FROM chat_turns ORDER BY note_id, at"):
    j = json.loads(raw)
    if j.get("role") != "user":
        continue
    sid = src.get(nid)
    if not sid or sid not in nchunks:
        continue
    print(json.dumps({"qid": "real-" + tid[:8], "origin": "real", "note_id": nid, "source_id": sid,
                      "at": at, "question": j.get("content", ""), "n_chunks_in_source": nchunks[sid]}))
