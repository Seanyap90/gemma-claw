"""DD-6 feature flags for the diagnosis vertical (default OFF).

Read from the environment at call time, so a flag flip needs no code change
and tests can toggle them. With every flag off, /diagnosis/interpret output is
byte-identical to the DD-3 behaviour (golden test in
test_diagnosis_fixes_units.py).

  DIAGNOSIS_COMPUTED_FIXES   DD-6-1 computed, re-checked fixes (key mismatch,
                             dangling reference, identifiers in error lines)
  DIAGNOSIS_STATUS_NEGATIVE  all-healthy status output -> one negative finding
                             instead of listing every healthy status line
  DIAGNOSIS_EVIDENCE_PRECEDENCE  a fresh computed fix -> one line telling the
                             model the evidence outranks the passages
  DIAGNOSIS_FIX_SIGNAL       a fresh computed fix -> a `computed_fix` decision
                             in the response, so the client can act on it
  DIAGNOSIS_CLI_CHECKS       generic command-line checks (cli.py): parser-error
                             token, flag shape, course-command diff; tool
                             knowledge only from optional vocab/cli/*.json packs
  DIAGNOSIS_EVIDENCE_RECENCY  earlier-turn evidence only while it still bears on the
                             turn: a follow-up gets the last paste turn's findings; a new
                             paste gets earlier findings only if they name something in
                             it; an episode file only from the previous paste turn
  DIAGNOSIS_INTERPRETER      POST /diagnosis/interpreter runs interpret_paste on
                             paste turns (interpreter A, LAB-GAP-PROGRAM.md 11.2);
                             also needs the capability promoted
"""
import os

COMPUTED_FIXES = "DIAGNOSIS_COMPUTED_FIXES"
STATUS_NEGATIVE = "DIAGNOSIS_STATUS_NEGATIVE"
EVIDENCE_PRECEDENCE = "DIAGNOSIS_EVIDENCE_PRECEDENCE"
FIX_SIGNAL = "DIAGNOSIS_FIX_SIGNAL"
CLI_CHECKS = "DIAGNOSIS_CLI_CHECKS"
INTERPRETER = "DIAGNOSIS_INTERPRETER"
EVIDENCE_RECENCY = "DIAGNOSIS_EVIDENCE_RECENCY"
_ON = ("1", "true", "yes", "on")


def enabled(name):
    return (os.environ.get(name) or "").strip().lower() in _ON
