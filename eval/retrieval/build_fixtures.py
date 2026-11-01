"""E-2: fixture bookkeeping. Pure file transforms on the host; no DB, no model.

  python3 build_fixtures.py normalize
      Adds qid / origin / variant to the existing sets in place (idempotent):
        synthetic_questions.jsonl, sample12.jsonl -> origin "synthetic"
        day13_hand.jsonl (+ .dump)                -> origin "real" for turns copied from a live
                                                     session, "hand" for analyst-written ones;
                                                     the old free-text origin moves to origin_note
  python3 build_fixtures.py real RAW.jsonl
      Merges extract_real.py output with the hand labels in fixtures/real_labels.jsonl into
      fixtures/real_questions.jsonl. Unlabelled rows keep gold=null (excluded from recall).
  python3 build_fixtures.py select N_EVERY
      Prints the qids of the synthetic rows chosen for paraphrase / pasted variants (every
      N-th usable row in (source_id, content_type, chunk_index) order -> 20% for N=5).

Origins: "synthetic" (written by the resident model from one chunk), "real" (a learner's
note-chat turn), "hand" (written by an analyst). Variant: "base" | "paraphrase" | "pasted".
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures")


def load(p):
    return [json.loads(l) for l in open(p) if l.strip()]


def save(p, rows):
    with open(p, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def syn_qid(x):
    return f'syn-{x["source_id"]}-{x["chunk_index"]}{x["content_type"][0]}'


def normalize():
    for name in ("synthetic_questions.jsonl", "sample12.jsonl", "sample12.dump.jsonl"):
        p = os.path.join(FX, name)
        rows = load(p)
        for x in rows:
            x.setdefault("qid", syn_qid(x))
            x["origin"], x["variant"] = "synthetic", "base"
        save(p, rows)
        print(name, len(rows))
    for name in ("day13_hand.jsonl", "day13_hand.dump.jsonl"):
        p = os.path.join(FX, name)
        rows = load(p)
        for x in rows:
            note = x.get("origin_note", x.get("origin", ""))
            x["origin_note"] = note
            x["origin"] = "real" if note.startswith("real") else "hand"
            x["variant"] = "base"
        save(p, rows)
        print(name, len(rows), [x["origin"] for x in rows])


def real(raw_path):
    labels = {x["qid"]: x for x in load(os.path.join(FX, "real_labels.jsonl"))}
    out, n_lab = [], 0
    for x in load(raw_path):
        lab = labels.get(x["qid"], {})
        gold = lab.get("gold")  # list of [chunk_index, content_type] or null
        x.update(variant="base", gold=gold or None,
                 gold_status=lab.get("status", "unreviewed"), label_note=lab.get("note", ""),
                 chunk_index=gold[0][0] if gold else None, content_type=gold[0][1] if gold else None,
                 has_paste=lab.get("has_paste", False))
        n_lab += bool(gold)
        out.append(x)
    save(os.path.join(FX, "real_questions.jsonl"), out)
    print(f"real_questions.jsonl: {len(out)} rows, {n_lab} with gold, "
          f"{sum(1 for x in out if x['gold_status'] == 'unreviewed')} unreviewed")


def select(every):
    rows = [x for x in load(os.path.join(FX, "synthetic_questions.jsonl"))
            if not x.get("skip") and x.get("question")]
    rows.sort(key=lambda x: (x["source_id"], x["content_type"], x["chunk_index"]))
    return [x for i, x in enumerate(rows) if i % every == 0]


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "normalize":
        normalize()
    elif cmd == "real":
        real(sys.argv[2])
    elif cmd == "select":
        for x in select(int(sys.argv[2])):
            print(x["qid"])
