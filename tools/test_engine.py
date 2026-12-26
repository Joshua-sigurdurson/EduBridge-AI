#!/usr/bin/env python3
"""Assertion tests for the deterministic step engine (parse + check + diagnose).

Run:  python3 tools/test_engine.py     (exit 0 = all pass)
"""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from controller.engine import analyze_attempt
from controller.parse import parse_equation, CantParse

DATA = json.loads(Path("courses/g6-u6-l4-solving-equations.json").read_text())
BY = {p["id"]: p for p in DATA["problems"]}

passed = failed = 0
def check(name, cond):
    global passed, failed
    if cond: passed += 1; print(f"  PASS  {name}")
    else:    failed += 1; print(f"  FAIL  {name}")

print("— parse.py —")
check("8x=56 -> 8*x=56", parse_equation("8x=56") == ("8*x", "56", "x"))
check("÷ normalized",     parse_equation("x = 56 ÷ 8") == ("x", "56/8", "x"))
check("mixed number 4⅚",  parse_equation("x+4⅚=9") == ("x+4+(5/6)", "9", "x"))
try: parse_equation("solve it"); check("nl -> CantParse", False)
except CantParse: check("nl -> CantParse", True)
try: parse_equation("2y+3y=10x"); check("two vars -> CantParse", False)
except CantParse: check("two vars -> CantParse", True)

print("— step check: locate the stuck step —")
r = analyze_attempt(BY["g6-u6-l4-eq-03"], ["8x=56", "x = 56/8", "x=7"])
check("correct path solved", r["solved"] and r["stuck"] is None)

r = analyze_attempt(BY["g6-u6-l4-eq-03"], ["8x=56", "x = 56 - 8", "x=48"])
check("subtract error -> stuck at step 2", r["stuck"] == 2)
check("subtract error -> INV_MULT", r["diagnosis"]["kp"] == "INV_MULT")

r = analyze_attempt(BY["g6-u6-l4-eq-01"], ["18 = 2x", "x = 18 - 2", "x = 16"])
check("18=2x subtract -> INV_MULT (orientation ok)", r["diagnosis"]["kp"] == "INV_MULT")

r = analyze_attempt(BY["g6-u6-l4-eq-02"], ["17 = x+9", "x = 17/9"])
check("addition eq, divided -> INV_ADD", r["diagnosis"]["kp"] == "INV_ADD")

r = analyze_attempt(BY["g6-u6-l4-eq-03"], ["8x=56", "x=56÷8", "x=8"])
check("valid steps then wrong final -> ARITH", r["diagnosis"]["kp"] == "ARITH")
check("arith slip stuck at step 3", r["stuck"] == 3)

print("— alternative correct path must NOT be flagged —")
r = analyze_attempt(BY["g6-u6-l4-eq-03"], ["8x=56", "4x=28", "x=7"])
check("divide-both-by-2 path accepted", r["solved"])

print("— unparseable routes to menu (no guess) —")
r = analyze_attempt(BY["g6-u6-l4-eq-03"], ["8x=56", "x=56/x"])
check("nonlinear -> stuck, status nonlinear",
      r["stuck"] == 2 and r["steps"][1]["status"] == "nonlinear")

print("— no-unique-solution step is NOT recorded as a weak point —")
r = analyze_attempt(BY["g6-u6-l4-eq-03"], ["8x=56", "x+1=x"])   # contradiction w/ variable
check("contradiction -> stuck", r["stuck"] == 2)
check("contradiction -> status no_unique", r["steps"][1]["status"] == "no_unique_solution")
check("contradiction -> NO diagnosis (won't pollute profile)", r["diagnosis"] is None)
# and a no-variable junk line routes to cant_parse, also no diagnosis
r = analyze_attempt(BY["g6-u6-l4-eq-03"], ["8x=56", "56=8"])
check("no-variable line -> cant_parse, no diagnosis",
      r["steps"][1]["status"] == "cant_parse" and r["diagnosis"] is None)

print("— word problem set-up error -> TRANSLATE —")
r = analyze_attempt(BY["g6-u6-l4-wp-04"], ["w = 27*3", "w=81"])
check("bad setup -> TRANSLATE at step 1",
      r["stuck"] == 1 and r["diagnosis"]["kp"] == "TRANSLATE")

r = analyze_attempt(BY["g6-u6-l4-wp-04"], ["3w=27", "w=27/3", "w=9"])
check("good setup then solve -> solved", r["solved"])

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
