# Pending Gemini work

**Blocker:** Gemini API returns `RESOURCE_EXHAUSTED` — "Your prepayment credits are depleted."
Not a rate limit, not a token-size issue — confirmed via the raw 429 response body. Fix is
topping up at https://ai.studio/projects, not retrying or waiting.
**Date:** 2026-08-01

---

## 1. FF-B4 — validate the geometry fix on real full videos

`FF-BACKLOG.md` Phase B. The 1152×768 frame-geometry fix is shipped (forward-only) and validated
on hand-picked OCR targets (83% vs 17% correct, `eval/runs/ff-sim/`), but never run through a real
end-to-end Gemini audit. This is the one number that actually confirms "closer to ground truth,"
not just "closer on the targets we picked."

Three videos already ingested at the new geometry, ready to go:
```
2NzYX8_lX_0   2lcx74HUz1U   2sk97jCQcP4
```

```bash
set -a; source .env; set +a
for vid in 2NzYX8_lX_0 2lcx74HUz1U 2sk97jCQcP4; do
  python3 eval/oracle/gemini_oracle.py $vid audit --k 2
  python3 eval/oracle/aggregate_audit.py $vid --k 2
done
```
Compare resulting active visual-correction counts against the pre-fix baseline: **138 visual
corrections / 16 videos ≈ 8.6/video.** Update `FF-BACKLOG.md`'s FF-B4 section with the result.

## 2. Phase D — glossary lever (conditional on #1)

Blocked behind FF-B4's numbers by design (`FF-D1`'s kill-gate: only build the glossary if
fuzzy-vocabulary addressability is still ≥15% of the *post-geometry* residual — pre-geometry it was
14%, likely lower now). Don't start this before #1 reports.

## 3. The rest of the playlist — 40 videos ingested, never audited

All ingested (0 ingest failures — the earlier 6 were transient and cleared on retry). Split:

- **6 videos** already at 448×448 (ingested before the geometry fix shipped): `tHAQWLKMTB0`,
  `yRiFq1ykBxc`, `LvPA-z8Xg4s`, `P0bogYEyfeI`, `uGcDt7iNFkE`, `DswQe7shSa4`
- **34 videos** at the new 1152×768 geometry (includes the 3 from #1): everything else in the list
  below

```
tHAQWLKMTB0  yRiFq1ykBxc  LvPA-z8Xg4s  P0bogYEyfeI   uGcDt7iNFkE  DswQe7shSa4
k2iCq7IlMKM  eVtnevr3Rao  WcdMC3Lj4tU  ZAPX21TMkkQ   2NzYX8_lX_0  fDOoB4k4YSs
VcWpZoRAQXE  EkAzMGldC5M  kf3UjITS91M  NtX75Ze47EU   R2wuFCYgnm4  cNPyajLASms
Mil0HUtPg6I  z6XjbuRl6LE  U6PRwv7dJ-U  l9_UDSaiFj4   QxGy719Xotc  Py-vsaD0WT4
IzFszsRMwf8  k4vhgeTAOn0  Od4BROWS3M0  qLL5wf0ShZY   IICe8Z0lTa4  2lcx74HUz1U
roc8gzDeSmE  3huz7lRzUQo  mTC3UZ8bHJc  wVWV7keQEV4   OKBTg2hMnw4  b8BYiMawi8A
2sk97jCQcP4  dGUAanaYr8o  QXy9OzGavBo  srINQe3iB14
```

State is correct and safe to resume from (see `run_playlist.py` state-tracking bug fixed this
session) — none of these will be silently skipped:

```bash
set -a; source .env; set +a
python3 eval/oracle/run_playlist.py \
  "https://www.youtube.com/playlist?list=PLl4APkPHzsUUOkOv3i62UidrLmSB8DcGC" --k 2 --yes
```

**Cost estimate is stale, read it as a floor, not a ceiling.** The tool prints ~$33–$51 for these
40 videos, but that's computed from pre-geometry-fix, pre-thinking-budget cost constants
(`run_playlist.py`'s `COLD_CALL_COST`/`WARM_CALL_COST`). This session's actual measured cost after
the thinking-budget fix was **~$0.94/video** (see `FF-BACKLOG.md`'s reversal note), higher than
what the tool assumes. Budget closer to **$35–$55** for these 40, and treat #1's 3-video run as
the fresh measurement to recalibrate against before committing to the rest.

**Circuit breaker note:** the playlist runner stops after 2 consecutive Gemini-call failures and
marks the rest `pending_gemini` rather than burning retries. If credits run out again mid-run,
re-running the identical command resumes correctly — already proven this session.

---

## Suggested order

1. Top up credits.
2. Run #1 (3 videos, ~$3). Update `FF-BACKLOG.md`.
3. Decide #2 (glossary) based on #1's number.
4. Run #3 (remaining 37 videos) if #1 looks good, or investigate first if it doesn't.
