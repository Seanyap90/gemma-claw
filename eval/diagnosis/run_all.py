#!/usr/bin/env python3
"""DD-0-1 acceptance entry point: run every fixture into ONE run dir and print
the AC-DD1 table.

  python3 eval/diagnosis/run_all.py [--skip-replay] [--replay-arm raw|ws] [--n 3]

The lab replay is the slow part (3 turns x 2 conditions x n samples of full
generations); --skip-replay runs only the decision fixtures.
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402


def run(*args):
    print("\n$", " ".join(args), flush=True)
    return subprocess.run([sys.executable, *args], check=False).returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-replay", action="store_true")
    ap.add_argument("--replay-arm", default="raw", choices=["raw", "ws"])
    ap.add_argument("--n", default="3")
    args = ap.parse_args()
    run_dir = common.new_run_dir("all")
    rc = run(str(HERE / "day9_context.py"))
    rc |= run(str(HERE / "interpret.py"), "--run-dir", str(run_dir))
    rc |= run(str(HERE / "sufficiency.py"), "--run-dir", str(run_dir))
    rc |= run(str(HERE / "calibrate.py"), str(run_dir))
    if not args.skip_replay:
        rc |= run(str(HERE / "lab_replay.py"), "--arm", args.replay_arm, "--n", args.n)
    print("\nrun dir:", run_dir)
    return rc


if __name__ == "__main__":
    sys.exit(main())
