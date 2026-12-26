#!/usr/bin/env python3
"""Deterministically verify a curriculum JSON: every stored answer must make
its equation true (exact rational arithmetic). No unverified answer is allowed
into the library.

Usage:
    python3 tools/verify_curriculum.py courses/g6-u6-l4-solving-equations.json

Exit code 0 = all checks pass; 1 = at least one failure.
No third-party dependency: uses ast + fractions for exact evaluation.
This is the same "judge is deterministic" discipline used at runtime, applied
at build time so the truth values in the library are trustworthy.
"""
from __future__ import annotations
import ast
import json
import sys
from fractions import Fraction


def _eval(node, var: str, val: Fraction) -> Fraction:
    """Exact evaluation of a small arithmetic expression over Fraction.

    Allowed: int literals, + - * / , unary +/-, parentheses, and the variable.
    Integer literals only (decimals must be pre-written as a/b in the JSON),
    so everything stays exact.
    """
    if isinstance(node, ast.Expression):
        return _eval(node.body, var, val)
    if isinstance(node, ast.BinOp):
        l = _eval(node.left, var, val)
        r = _eval(node.right, var, val)
        if isinstance(node.op, ast.Add): return l + r
        if isinstance(node.op, ast.Sub): return l - r
        if isinstance(node.op, ast.Mult): return l * r
        if isinstance(node.op, ast.Div): return l / r
        raise ValueError(f"operator not allowed: {ast.dump(node.op)}")
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, var, val)
        if isinstance(node.op, ast.UAdd): return +v
        if isinstance(node.op, ast.USub): return -v
        raise ValueError("unary op not allowed")
    if isinstance(node, ast.Constant):
        if isinstance(node.value, int):
            return Fraction(node.value)
        raise ValueError(f"only integer literals allowed, got {node.value!r} "
                         f"(write decimals as a/b)")
    if isinstance(node, ast.Name):
        if node.id == var:
            return val
        raise ValueError(f"unknown name: {node.id} (expected var '{var}')")
    raise ValueError(f"disallowed expression: {ast.dump(node)}")


def expr(s: str, var: str, val: Fraction) -> Fraction:
    return _eval(ast.parse(s, mode="eval"), var, val)


def check_one(chk: dict) -> tuple[bool, str]:
    var = chk["var"]
    ans = Fraction(chk["answer"])           # Fraction("15/2") works exactly
    lhs = expr(chk["lhs"], var, ans)
    rhs = expr(chk["rhs"], var, ans)
    ok = lhs == rhs
    detail = f"{var}={ans}: LHS({chk['lhs']})={lhs}  RHS({chk['rhs']})={rhs}"
    return ok, detail


def main(path: str) -> int:
    data = json.loads(open(path, encoding="utf-8").read())
    items = list(data.get("problems", [])) + list(data.get("spaced_retrieval", []))
    fails = 0
    print(f"Verifying {len(items)} items in {path}\n")
    for it in items:
        pid = it.get("id", "?")
        # main check
        ok, detail = check_one(it["check"])
        flag = "PASS" if ok else "FAIL"
        if not ok: fails += 1
        print(f"[{flag}] {pid:18s} {detail}")
        # word problems: the stored target_equation must also hold at the answer
        if it.get("type") == "word_problem" and "target_equation" in it:
            te = dict(it["target_equation"]); te["answer"] = it["check"]["answer"]
            ok2, d2 = check_one(te)
            flag2 = "PASS" if ok2 else "FAIL"
            if not ok2: fails += 1
            print(f"     [{flag2}] target_equation  {d2}")
    print(f"\n{'ALL PASS ✅' if fails == 0 else f'{fails} FAILURE(S) ❌'}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("usage: verify_curriculum.py <curriculum.json>"); sys.exit(2)
    sys.exit(main(sys.argv[1]))
