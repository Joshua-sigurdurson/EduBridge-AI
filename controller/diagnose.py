"""Name the weak knowledge point behind a wrong step, deterministically.

Method: malrule replay. For the problem's actual numbers we generate the
common wrong moves (subtract instead of divide, divide instead of subtract,
etc.), compute what each would produce, and keep the one that REPRODUCES the
student's actual answer. So the knowledge point is named AND verified against
the student's own work — not guessed. Unmatched cases fall back to ARITH /
UNKNOWN, where the LLM-discovery layer (or an expanded malrule library) takes
over.

Scope: one-step linear (px = q, x + p = q) and word-problem setup.
"""
from __future__ import annotations
import ast
from fractions import Fraction

from .stepcheck import _lin, NonLinear

KNOWLEDGE_POINTS = {
    "INV_MULT":  "Solve multiplication equations with the inverse operation: divide, don't add/subtract (6.EE.B.7)",
    "INV_ADD":   "Solve addition equations with the inverse operation: subtract, don't multiply/divide (6.EE.B.7)",
    "ARITH":     "Arithmetic / computation accuracy (6.NS.B.3)",
    "TRANSLATE": "Translate a word-problem situation into an equation (6.EE.B.6/7)",
    "UNKNOWN":   "Specific knowledge point needs the AI-discovery layer",
}


def _eval_side(expr: str, var: str, xval) -> Fraction:
    a, b = _lin(ast.parse(expr, mode="eval"), var)
    return a * Fraction(xval) + b


def malrule_diagnose(problem: dict, bad_value):
    """Try MalruleLib's documented misconceptions to NAME an equation error that
    the built-in rules couldn't (e.g. transposition: moving a term without
    flipping its sign). Only applies to one-step x ± c = q forms (where
    MalruleLib's `algebra` rules fit). Verified against the student's actual
    wrong value -> no hallucination. Returns a diagnosis dict or None.

    External, Non-Commercial dependency — see controller/malrules.py.
    """
    from . import malrules
    if not malrules.available() or bad_value is None:
        return None
    chk = problem.get("check", {})
    if chk.get("var") != "x":
        return None
    try:
        aL, bL = _lin(ast.parse(chk["lhs"], mode="eval"), "x")
        aR, bR = _lin(ast.parse(chk["rhs"], mode="eval"), "x")
    except Exception:
        return None
    if aL == 1 and aR == 0:        # x + bL = bR
        c, q = bL, bR
    elif aR == 1 and aL == 0:      # bL = x + bR
        c, q = bR, bL
    else:
        return None                # px = q etc. -> MalruleLib algebra doesn't fit
    if c == 0 or c.denominator != 1 or q.denominator != 1:
        return None                # the algebra rule's regex is integer-only
    ci, qi = int(c), int(q)
    eq_str, etype = ((f"x + {ci} = {qi}", "x_plus_c") if ci > 0
                     else (f"x - {abs(ci)} = {qi}", "x_minus_c"))
    hit = malrules.match_misconception(
        "algebra", metadata={"equation": eq_str, "equation_type": etype},
        student_answer=bad_value)
    if hit:
        return {"kp": hit["name"], "label": hit["description"][:160],
                "reason": f"documented misconception (MalruleLib): {hit['name']}",
                "source": "MalruleLib"}

    # Arithmetic slip: right inverse op, botched computation. Name the specific
    # digit bug (borrow/carry) by replaying MalruleLib's buggy arithmetic.
    if bad_value.denominator == 1:
        topic, op = (("buggy_subtraction", "subtract") if ci > 0
                     else ("buggy_addition", "add"))
        operands = [qi, abs(ci)]
        try:
            hit2 = malrules.match_misconception(
                topic, operands=operands, operation=op,
                student_answer=int(bad_value))
        except Exception:
            hit2 = None
        if hit2:
            return {"kp": hit2["name"], "label": hit2["description"][:160],
                    "reason": f"documented {topic} bug (MalruleLib): {hit2['name']}",
                    "source": "MalruleLib"}
    return None


def transposition_diagnose(problem: dict, bad_value):
    """Detect a Change-Side-Change-Sign (transposition) error on a GENERAL
    linear equation aL*x + bL = aR*x + bR — including the two-sided case
    (5x = 2x + 9) and two-step case (2x + 3 = 11) that the one-step-only
    `malrule_diagnose` can't reach.

    Method: replay the documented buggy moves — moving a term across the
    equals sign but forgetting to flip its sign — and keep the one that
    REPRODUCES the student's wrong value. Verified against the student's own
    number, so no hallucination. The misconception's NAME + DESCRIPTION are
    pulled from MalruleLib's published `Change-Side-Change-Sign` rule, so the
    label stays sourced from the library even though the detection is ours.
    """
    if bad_value is None:
        return None
    chk = problem.get("check", {})
    var = chk.get("var", "x")
    try:
        aL, bL = _lin(ast.parse(chk["lhs"], mode="eval"), var)
        aR, bR = _lin(ast.parse(chk["rhs"], mode="eval"), var)
    except Exception:
        return None
    v = Fraction(bad_value)

    # Buggy transposition variants (a sign NOT flipped when a term crosses '='):
    #   - x-term not flipped  -> denominator aL+aR instead of aL-aR
    #   - constant not flipped -> numerator bR+bL instead of bR-bL
    cands = []
    if (aL + aR) != 0:
        cands.append((bR - bL) / (aL + aR))      # didn't flip the moved x-term
        cands.append((bR + bL) / (aL + aR))      # didn't flip either
    if (aL - aR) != 0:
        cands.append((bR + bL) / (aL - aR))      # didn't flip the moved constant
    if not any(v == c for c in cands):
        return None

    from . import malrules
    info = malrules.get_rule("algebra", "Change-Side-Change-Sign") if malrules.available() else None
    if info:
        return {"kp": info["name"], "label": info["description"][:160],
                "reason": "moved a term across '=' without flipping its sign (transposition)",
                "source": "MalruleLib"}
    return {"kp": "TRANSPOSE",
            "label": "Change-Side-Change-Sign: moved a term across the equals sign without flipping its sign",
            "reason": "moved a term across '=' without flipping its sign (transposition)",
            "source": "built-in"}


def classify(problem: dict, bad_value, is_setup_step: bool):
    """Return (kp_key, human_reason). bad_value is the solution the student's
    wrong step implies (a Fraction), or None."""
    if problem.get("type") == "word_problem" and is_setup_step:
        return "TRANSLATE", "the very first (set-up) line already disagrees with the correct equation"

    chk = problem["check"]
    var = chk["var"]
    v = bad_value
    if v is None:
        return "UNKNOWN", "could not pin down a specific knowledge point"

    try:
        aL, _ = _lin(ast.parse(chk["lhs"], mode="eval"), var)
        var_side, other_side = ((chk["lhs"], chk["rhs"]) if aL != 0
                                else (chk["rhs"], chk["lhs"]))
        m = abs(_lin(ast.parse(var_side, mode="eval"), var)[0])   # |coef of x|
        oc = abs(_eval_side(other_side, var, 0))                  # other-side number
    except NonLinear:
        return "UNKNOWN", "could not pin down a specific knowledge point"

    if m != 1:   # multiplicative:  m*x = oc
        for val, why in [(oc - m, "subtracted the coefficient (should divide by it)"),
                         (oc + m, "added the coefficient (should divide by it)"),
                         (oc * m, "multiplied by the coefficient again (should divide)")]:
            if v == val:
                return "INV_MULT", why
        return "ARITH", "right method, slipped on the calculation"

    # additive:  x + c1 = oc
    c1 = abs(_eval_side(var_side, var, 0))
    cands = [(oc * c1, "used multiplication (should subtract)"), (oc, "did not apply an inverse operation")]
    if c1 != 0:
        cands.insert(0, (oc / c1, "used division (should subtract)"))
    for val, why in cands:
        if v == val:
            return "INV_ADD", why
    return "ARITH", "right method, slipped on the calculation"
