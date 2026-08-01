#!/usr/bin/env python3
"""Shared Gemini API call wrapper with retry/backoff on rate limits.

Factored out because gemini_oracle.py and compare_answer.py had near-identical
urllib request logic with NO retry handling at all -- a real gap surfaced by
checking this project's actual rate-limit tier (Tier 1) and finding Gemini
enforces a SPEND-based cap over a rolling 10-minute window ($10 for Tier 1),
not just a request-count cap. That matters for the retry shape: a request-count
(RPM) 429 usually clears in seconds: a spend-window 429 does not clear until
enough of the 10-minute window has rolled off, which can be minutes, not
seconds. Backoff here is sized for that -- exponential with a higher ceiling
(up to 4 minutes between retries) and enough retries to plausibly outlast a
worst-case window reset, not just a couple of quick doublings tuned for a
simple burst limit.

Only retries on 429 (rate limit) and 5xx (transient server error). Any other
HTTP error (400 bad request, 403 auth, 404 model not found) is NOT transient
and is re-raised immediately -- retrying those would just fail identically
every time while burning wall-clock time.
"""
import json
import time
import urllib.error
import urllib.request

MAX_RETRIES = 5
BASE_BACKOFF_S = 15
MAX_BACKOFF_S = 240  # 4 min ceiling -- sized for a spend-window reset, not a burst limit
RETRYABLE_CODES = {429, 500, 502, 503, 504}


def call_gemini_api(url, body, key, timeout=600, max_retries=MAX_RETRIES):
    """POSTs body to url with the x-goog-api-key header. Returns the parsed
    JSON response. Retries with exponential backoff on 429/5xx; re-raises
    immediately on anything else."""
    req_bytes = json.dumps(body).encode()
    last_err = None
    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            url, data=req_bytes,
            headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in RETRYABLE_CODES or attempt == max_retries:
                raise
            wait = min(BASE_BACKOFF_S * (2 ** attempt), MAX_BACKOFF_S)
            body_snippet = ""
            try:
                body_snippet = e.read().decode()[:200]
            except Exception:
                pass
            print(f"  [gemini] HTTP {e.code}, retry {attempt+1}/{max_retries} "
                 f"in {wait}s ({body_snippet})")
            last_err = e
            time.sleep(wait)
    raise last_err  # unreachable given the loop's own raise/return, kept for clarity
