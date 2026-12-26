"""Combined step-by-step analysis: check + locate + diagnose knowledge point.

This is the deterministic core the controller/UI calls. Zero LLM. The LLM,
when present, only phrases the resulting hint; it never decides correctness or
the knowledge point.
"""
from __future__ import annotations
from fractions import Fraction

from .stepcheck import analyze
from .diagnose import classify, KNOWLEDGE_POINTS, malrule_diagnose, transposition_diagnose


def analyze_attempt(problem: dict, raw_steps: list[str]) -> dict:
    """Full analysis of a step-by-step attempt at one problem.

    Returns:
      {
        steps:   [ {raw, status, value}, ... ],
        stuck:   1-based index of first bad step, or None,
        solved:  bool,
        diagnosis: { kp, label, reason } | None
      }
    """
    var = problem["check"]["var"]
    target = Fraction(problem["check"]["answer"])
    res = analyze(raw_steps, var, target)

    diagnosis = None
    if res["stuck"] is not None:
        i = res["stuck"]
        bad = res["steps"][i - 1]
        # Only a step with a *unique wrong solution* ("wrong") can be mapped to
        # a knowledge point and recorded. The other non-valid statuses are NOT
        # recordable as weak points:
        #   - cant_parse / nonlinear -> route to the fallback menu
        #   - no_unique_solution (identity like 0=0, or contradiction like 8=56)
        #     -> the step neither isolates x nor preserves the equation; we can't
        #        classify it reliably, and recording "UNKNOWN" would pollute the
        #        profile. Tell the student the step doesn't move toward an answer.
        if bad["status"] == "wrong":
            is_setup = (i == 1 and problem.get("type") == "word_problem")
            kp, reason = classify(problem, bad.get("value"), is_setup)
            diagnosis = {"kp": kp, "label": KNOWLEDGE_POINTS[kp], "reason": reason,
                         "bad_step": bad["raw"], "bad_status": bad["status"]}
            # If the built-in rule couldn't pin it down (ARITH/UNKNOWN), let the
            # MalruleLib library try to name a documented misconception
            # (e.g. transposition). Verified against the wrong value -> no hallucination.
            if kp in ("ARITH", "UNKNOWN") and not is_setup:
                # First the one-step MalruleLib rules; then the general
                # transposition (Change-Side-Change-Sign) detector that also
                # covers two-step and variable-on-both-sides equations.
                m = (malrule_diagnose(problem, bad.get("value"))
                     or transposition_diagnose(problem, bad.get("value")))
                if m:
                    diagnosis = {**m, "bad_step": bad["raw"],
                                 "bad_status": bad["status"]}
    return {**res, "diagnosis": diagnosis}
