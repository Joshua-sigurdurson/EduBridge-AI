"""Deterministic step-by-step checker for linear single-variable equations.

Core idea: a student step is VALID iff it preserves the solution set of the
problem's equation. No fixed path / no standard answer needed; any valid
algebraic route passes. The first step whose solution differs is where the
student went wrong — localized deterministically, no LLM.

Pure stdlib (ast + fractions), exact rational arithmetic.
"""
from __future__ import annotations
import ast
from fractions import Fraction
from typing import Optional

from .parse import parse_equation, CantParse


class NonLinear(Exception):
    pass


def _lin(node, var: str):
    """Evaluate node to (a, b) meaning a*x + b, with exact Fraction a, b."""
    if isinstance(node, ast.Expression):
        return _lin(node.body, var)
    if isinstance(node, ast.BinOp):
        a1, b1 = _lin(node.left, var)
        a2, b2 = _lin(node.right, var)
        op = node.op
        if isinstance(op, ast.Add):
            return (a1 + a2, b1 + b2)
        if isinstance(op, ast.Sub):
            return (a1 - a2, b1 - b2)
        if isinstance(op, ast.Mult):
            if a1 == 0:
                return (a2 * b1, b2 * b1)
            if a2 == 0:
                return (a1 * b2, b1 * b2)
            raise NonLinear("x*x")
        if isinstance(op, ast.Div):
            if a2 != 0:
                raise NonLinear("divide by variable")
            return (a1 / b2, b1 / b2)
        raise NonLinear("operator")
    if isinstance(node, ast.UnaryOp):
        a, b = _lin(node.operand, var)
        if isinstance(node.op, ast.USub):
            return (-a, -b)
        return (a, b)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            raise NonLinear("boolean literal")
        if isinstance(node.value, (int, float)):
            return (Fraction(0), Fraction(str(node.value)))   # exact, incl. decimals
        raise NonLinear("non-numeric literal")
    if isinstance(node, ast.Name):
        if node.id == var:
            return (Fraction(1), Fraction(0))
        raise NonLinear(f"unknown name {node.id}")
    raise NonLinear("expression")


def solve(lhs: str, rhs: str, var: str) -> Optional[Fraction]:
    """Unique solution of 'lhs = rhs', or None if not a unique solution."""
    aL, bL = _lin(ast.parse(lhs, mode="eval"), var)
    aR, bR = _lin(ast.parse(rhs, mode="eval"), var)
    A, B = aL - aR, bL - bR          # A*x + B = 0
    if A == 0:
        return None                  # identity or no-solution
    return -B / A


def check_step(raw: str, var: str, target: Fraction) -> dict:
    """Check one raw student line. Returns a status dict."""
    try:
        lhs, rhs, found_var = parse_equation(raw)
    except CantParse as e:
        return {"raw": raw, "status": "cant_parse", "detail": str(e), "value": None}
    if found_var != var:
        return {"raw": raw, "status": "cant_parse",
                "detail": f"variable {found_var} != {var}", "value": None}
    try:
        val = solve(lhs, rhs, var)
    except (ZeroDivisionError, SyntaxError, ValueError, RecursionError):
        return {"raw": raw, "status": "cant_parse",
                "detail": "check the expression and avoid dividing by zero", "value": None}
    except NonLinear as e:
        return {"raw": raw, "status": "nonlinear", "detail": str(e), "value": None}
    if val is None:
        return {"raw": raw, "status": "no_unique_solution", "value": None}
    ok = (val == target)
    return {"raw": raw, "status": "valid" if ok else "wrong", "value": val}


def analyze(raw_steps: list[str], var: str, target: Fraction) -> dict:
    """Walk the whole attempt. Returns per-step results and the stuck index.

    `stuck` is the 1-based index of the first non-valid step, or None if the
    whole attempt is valid.
    """
    results = []
    stuck = None
    for i, raw in enumerate(raw_steps, 1):
        r = check_step(raw, var, target)
        results.append(r)
        if r["status"] != "valid" and stuck is None:
            stuck = i
            break    # stop at first problem (gating: can't advance past it)
    solved = False
    if results and stuck is None:
        left, right, _ = parse_equation(results[-1]["raw"])
        solved = (left == var and var not in right) or (right == var and var not in left)
    return {"steps": results, "stuck": stuck, "solved": solved}
