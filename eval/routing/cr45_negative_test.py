#!/usr/bin/env python3
"""§4.5 precision check: with the capability menu present, does an ORDINARY
(non-error) question still get answered directly, or does the menu induce a
spurious diagnose_error proposal / degrade retrieval routing? This is the arm
the positive A/B (cr45_capmenu_test.py) did not cover -- the interference risk
documented in capability_proposal.go's 2026-08-13 A/B."""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cr45_capmenu_test as base

ORDINARY_Q = ("What is the difference between the imperative and declarative "
              "way of creating a pod, according to this video?")

async def main():
    passages = base.retrieve(
        "imperative declarative pod creation kubectl yaml difference", base.SID, 8)
    print(f"retrieved {len(passages)} passages\n")
    treat = base.grounded_prompt(base.SID, ORDINARY_Q, passages, with_menu=True)
    results = []
    for i in range(1, 4):
        label = f"neg-{i}"
        print(f"[{label}] sending ({len(treat)} chars) ...", flush=True)
        r = await base.run_one(label, treat)
        prop = r["proposal"]
        pname = (prop.get("name") or prop.get("result",{}).get("name")) if prop else None
        print(f"  -> {'PROPOSED '+str(pname) if prop else 'no proposal'} | "
              f"tools={r['tool_calls']} | terminal={r['terminal']}")
        print(f"     answer[:220]={r['answer'][:220]!r}\n", flush=True)
        results.append(r)
    n_spurious = sum(1 for r in results if r["proposal"])
    n_answered = sum(1 for r in results if r["answer"] and not r["proposal"])
    print(f"=== SUMMARY: spurious proposals {n_spurious}/3; answered-directly {n_answered}/3 ===")

asyncio.run(main())
