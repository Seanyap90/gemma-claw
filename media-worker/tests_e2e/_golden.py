"""DE2E-B3 (DE2E-BACKLOG.md) -- the golden-master helper for Layer A-core.

Stability is proven by re-running, not by a hash frozen in the repo
(DE2E-SPEC.md AC-3: "Every A-core row produces identical canonical-JSON
sha256 on two consecutive runs"). A committed reference hash would need
updating on every legitimate additive response-shape change, which is
exactly the kind of test-editing I-DE2 exists to make suspicious. Comparing
two live calls sidesteps that: an additive change makes both calls agree on
the *new* shape, and a real regression makes them disagree with each other.
"""
import hashlib
import json


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def canonical_hash(obj) -> str:
    return hashlib.sha256(canonical_json(obj).encode()).hexdigest()


def assert_repeatable(get_result, times: int = 2):
    """Call `get_result()` `times` times; assert every call's canonical JSON
    hash is identical (byte-for-byte, per the conditional-key behavior
    documented in DE2E-SPEC.md §5.4 -- a key that is conditionally present
    or absent is part of what gets hashed, which is exactly what a test
    characterizing that behavior wants). Returns the first decoded result
    for further assertions."""
    results = [get_result() for _ in range(times)]
    hashes = [canonical_hash(r) for r in results]
    assert len(set(hashes)) == 1, (
        f"non-deterministic response across {times} calls: hashes={hashes}\n"
        f"first={canonical_json(results[0])[:2000]}\n"
        f"last={canonical_json(results[-1])[:2000]}"
    )
    return results[0]
