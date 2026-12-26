#!/usr/bin/env python3
"""Proof-of-concept: step-by-step analysis with deterministic math.

Given a problem (from the real Lesson 4 curriculum) and the lines a student
typed one step at a time, this:
  1. parses each line into an equation,
  2. checks whether that line PRESERVES THE SOLUTION SET of the original
     (i.e. is a valid algebraic move) — no fixed path required,
  3. reports the FIRST step where it breaks = where the student is stuck.

Pure stdlib (ast + fractions), exact rational arithmetic, zero dependency.
Linear single-variable only (that's Lesson 4's scope). Nonlinear / unparseable
lines are reported as "cannot verify" — in the real system those route to the
fallback menu instead of guessing.
"""
from __future__ import annotations
import ast, json, sys
from fractions import Fraction
from pathlib import Path

F = Fraction

# ---- linear expression evaluator: returns (a, b) meaning a*x + b ----------

class NonLinear(Exception): pass

def lin(node, var):
    if isinstance(node, ast.Expression): return lin(node.body, var)
    if isinstance(node, ast.BinOp):
        a1,b1 = lin(node.left, var); a2,b2 = lin(node.right, var)
        if isinstance(node.op, ast.Add):  return (a1+a2, b1+b2)
        if isinstance(node.op, ast.Sub):  return (a1-a2, b1-b2)
        if isinstance(node.op, ast.Mult):
            if a1==0: return (a2*b1, b2*b1)      # const * expr
            if a2==0: return (a1*b2, b1*b2)
            raise NonLinear("x*x")
        if isinstance(node.op, ast.Div):
            if a2!=0: raise NonLinear("divide by x")
            return (a1/b2, b1/b2)
        raise NonLinear("op")
    if isinstance(node, ast.UnaryOp):
        a,b = lin(node.operand, var)
        if isinstance(node.op, ast.USub): return (-a,-b)
        if isinstance(node.op, ast.UAdd): return (a,b)
        raise NonLinear("unary")
    if isinstance(node, ast.Constant):
        if isinstance(node.value, int): return (F(0), F(node.value))
        raise NonLinear("non-int literal (write decimals as a/b)")
    if isinstance(node, ast.Name):
        if node.id == var: return (F(1), F(0))
        raise NonLinear(f"unknown name {node.id}")
    raise NonLinear("expr")

def solve_line(line: str, var: str):
    """Return the unique solution (Fraction) of 'L = R', or a status string."""
    if "=" not in line: return ("ERR", "no '=' in line")
    L, R = line.split("=", 1)
    L, R = L.strip(), R.strip()
    try:
        aL,bL = lin(ast.parse(L, mode="eval"), var)
        aR,bR = lin(ast.parse(R, mode="eval"), var)
    except (NonLinear, SyntaxError) as e:
        return ("CANT_VERIFY", str(e))
    A = aL - aR; B = bL - bR            # A*x + B = 0
    if A == 0:
        return ("IDENTITY", None) if B == 0 else ("NO_SOLUTION", None)
    return ("OK", -B / A)

# ---- analyze a full step-by-step attempt ----------------------------------

def analyze(problem, steps):
    var = problem["check"]["var"]
    truth = F(problem["check"]["answer"])      # the verified solution
    print(f"\n# 题目 {problem['id']}: {problem['stem']}")
    print(f"  原方程: {problem['check']['lhs']} = {problem['check']['rhs']}   (解 {var}={truth})")
    stuck = None
    for i, line in enumerate(steps, 1):
        status, val = solve_line(line, var)
        if status == "OK":
            ok = (val == truth)
            mark = "✅ 合法" if ok else "❌ 这一步解集变了"
            print(f"  第{i}步: {line:14s} -> {var}={val:>6}  {mark}")
            if not ok and stuck is None:
                stuck = (i, line, val)
        elif status == "CANT_VERIFY":
            print(f"  第{i}步: {line:14s} -> ⚠️ 解析不了({val}) → 真实系统会弹兜底菜单")
            if stuck is None: stuck = (i, line, None)
        else:
            print(f"  第{i}步: {line:14s} -> ⚠️ {status}")
            if stuck is None: stuck = (i, line, None)
    if stuck is None:
        print(f"  结论: 每一步都保持解集,最终答案可信 ✅(全程零 LLM)")
    else:
        i, line, val = stuck
        extra = f",他这步把答案变成了 {val}" if val is not None else ""
        print(f"  结论: 学生卡/错在【第 {i} 步: {line}】{extra} ← 当场定位,无需 LLM 找错")

# ---- run demos on real Lesson 4 data --------------------------------------

def main():
    data = json.loads(Path("courses/g6-u6-l4-solving-equations.json").read_text())
    by_id = {p["id"]: p for p in data["problems"]}

    # 方程题 8x=56(答案 7)
    eq = by_id["g6-u6-l4-eq-03"]
    print("="*70); print("场景 A:学生解对了(任意合法路径都行)")
    analyze(eq, ["8*x = 56", "x = 56/8", "x = 7"])

    print("\n"+"="*70); print("场景 B:学生用错运算(该除却减)——看能不能定位")
    analyze(eq, ["8*x = 56", "x = 56 - 8", "x = 48"])

    print("\n"+"="*70); print("场景 C:学生走了另一条正确路径(先两边除2)——不该被误判")
    analyze(eq, ["8*x = 56", "4*x = 28", "x = 7"])

    print("\n"+"="*70); print("场景 D:学生写了没法判的东西 → 路由到菜单,不瞎猜")
    analyze(eq, ["8*x = 56", "x = 56/x"])

    # 应用题 wp-04:列式那一步对照 target_equation(3w=27,答案 9)
    wp = by_id["g6-u6-l4-wp-04"]
    print("\n"+"="*70); print("场景 E:应用题——列式错了(乘成了除/反向),在第一步就被抓")
    analyze(wp, ["w = 27*3", "w = 81"])
    print("\n场景 F:应用题——列式对了,继续解")
    analyze(wp, ["3*w = 27", "w = 27/3", "w = 9"])

if __name__ == "__main__":
    main()
