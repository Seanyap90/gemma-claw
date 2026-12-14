#!/usr/bin/env python3
"""Pre-deploy check of the P1 render (not the gate): the exact note-chat prompts goclaw got for Day 37 t07/t09
(session volume, history included) + production system prompt, sent straight to llama-server with
  F0 = today's two evidence blocks   |   R1 = the same + the case file this tree renders from t01..tN.
Reads the live services; changes nothing. Setup (key, session prompts, system prompt) = casefile_probe.py.

  HF = F0 + the hand case file's facts without its conclusions (--hand-facts: is the render or the content short?)

  python3 eval/case_file/p1_probe.py OUT.json [--hand-facts | --render-only]"""
import importlib.util, json, os, sqlite3, sys, types

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "eval/case_file"))
import extract  # noqa: E402

DIAG = os.path.join(REPO, "media-worker/capabilities/diagnosis")


def diagnosis():
    """The vertical without its package __init__ (which needs Flask)."""
    pkg = types.ModuleType("diag"); pkg.__path__ = [DIAG]; sys.modules["diag"] = pkg
    for n in ("parse", "flags", "status", "checks", "fixes", "cli", "episodes", "casefile", "interpret"):
        spec = importlib.util.spec_from_file_location("diag." + n, f"{DIAG}/{n}.py")
        mod = importlib.util.module_from_spec(spec); sys.modules["diag." + n] = mod
        spec.loader.exec_module(mod); setattr(pkg, n, mod)
    return sys.modules["diag.episodes"], sys.modules["diag.interpret"], sys.modules["diag.casefile"]


def case_blocks():
    """{turn: rendered case file} for Day 37, each turn's full paste."""
    episodes, interpret, casefile = diagnosis()
    os.environ["DIAGNOSIS_CASE_FILE"] = "facts"
    conn = sqlite3.connect(":memory:")
    store = episodes.EpisodeStore(lambda: conn); store._keep_open = True; store.ensure_table()
    out = {}
    for turn, text in extract.pastes("day37-voting"):
        block = interpret.interpret({"conversationKey": "note-probe", "question": text, "passages": []}, "",
                                    store=store)["evidence_block"]
        at = block.find(casefile.HEADER)
        out[turn] = block[at:] if at >= 0 else ""
    return out


def hand_facts_only(src):
    """The hand case file without its computed meanings and without "the instructor's bugs were different"."""
    case = src.split('CASE = """')[1].split('"""')[0]
    return case.split("\nWhat these facts mean")[0].replace(" -- the instructor's bugs were different", "")


def main(out_path, only_hand=False, render_only=False):
    # the hand probe's setup, without running its loop
    src = open(os.path.join(REPO, "eval/runs/harness-research/casefile_probe.py")).read()
    ns = {}
    exec(src.split("CASE = ")[0].replace("OUT, N = sys.argv[1], int(sys.argv[2])", ""), ns)
    exec("BASH = " + src.split("\nBASH = ")[1].split("\nrows = []")[0], ns)
    http, key = ns["http"], ns["KEY"]
    cases, rows = case_blocks(), []
    plan = (("t09", "tell me all 3 resources", ("R1", "F0")), ("t07", "can we start fixing?", ("R1",)))
    if only_hand:
        plan = (("t09", "tell me all 3 resources", ("HF",)),)
    if render_only:
        plan = (("t09", "tell me all 3 resources", ("R1",)), ("t07", "can we start fixing?", ("R1",)))
    if os.environ.get("PROBE_TURN"):
        plan = tuple(x for x in plan if x[0] == os.environ["PROBE_TURN"])
    for turn, marker, arms in plan:
        text = ns["prompt_with"](marker)
        q = text[text.rfind("Question: ") + 10:]
        body = {"grounding": {"question": q}, "user_text": q}
        auth = {"X-API-Key": key}
        today = "\n\n".join(filter(None, (
            http(f"http://127.0.0.1:9000/diagnosis/{p}", body, auth, 300).get("evidence_block", "")
            for p in ("interpreter", "interpret"))))
        for arm in arms:
            extra = {"F0": "", "R1": cases[turn], "HF": hand_facts_only(src)}[arm]
            facts = "\n\n".join(filter(None, (today, extra)))
            for k in range(3):
                reply = http("http://127.0.0.1:8080/v1/chat/completions", {
                    "model": "local-model", "tools": [ns["BASH"]], "max_tokens": 8192,
                    "dry_multiplier": 0.0, "repeat_penalty": 1.0,
                    "messages": [{"role": "system", "content": ns["system"]},
                                 {"role": "user", "content": text + ("\n\n" + facts if facts else "")}]})
                answer = reply["choices"][0]["message"].get("content") or ""
                rows.append({"turn": turn, "arm": arm, "k": k, "prompt_tokens": reply.get("usage", {}).get("prompt_tokens"),
                             "case_chars": len(extra), "answer": answer})
                json.dump(rows, open(out_path, "w"), indent=1, ensure_ascii=False)
                print(turn, arm, k, "prompt_tokens", rows[-1]["prompt_tokens"], "answer chars", len(answer), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], only_hand="--hand-facts" in sys.argv, render_only="--render-only" in sys.argv)
