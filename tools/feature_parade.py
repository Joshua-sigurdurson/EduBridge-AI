#!/usr/bin/env python3
"""Feature parade: exercise every working capability end-to-end, real data."""
import json, sys
from pathlib import Path
from fractions import Fraction
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from controller.parse import parse_equation, CantParse
from controller.engine import analyze_attempt
from controller.diagnose import KNOWLEDGE_POINTS

DATA = json.loads(Path("courses/g6-u6-l4-solving-equations.json").read_text())
BY = {p["id"]: p for p in DATA["problems"] + DATA["spaced_retrieval"]}
def line(t): print("\n" + "="*64 + f"\n{t}\n" + "="*64)

# 1 ───────────────────────────────────────────────────────────────
line("① 课程与答案核验:每个存的答案必须让方程成立(确定性)")
ok = 0
for pid, p in BY.items():
    a = p["check"]["answer"]; v = p["check"]["var"]
    r = analyze_attempt(p, [f"{v}={a}"])           # the answer must solve its own equation
    if r["solved"]: ok += 1
print(f"  {ok}/{len(BY)} 道题的答案通过确定性核验  ✅")

# 2 ───────────────────────────────────────────────────────────────
line("② 解析潦草输入:能归一的归一,判不了的显式落菜单")
for raw in ["8x=56", "x = 56 ÷ 8", "(1/4)x = 21", "x+4⅚=9", "56 = 8·x",
            "solve it pls", "2y+3y=10x", "x = 56/x"]:
    try:
        lhs, rhs, var = parse_equation(raw)
        print(f"  {raw:16s} → {lhs} = {rhs}   (变量 {var})")
    except CantParse as e:
        print(f"  {raw:16s} → 解析不了:{e}  → 弹兜底菜单")

# 3 ───────────────────────────────────────────────────────────────
line("③ 逐步判定 + 卡点定位(解集保持,任意正确路径都认)")
demos = [
    ("eq-03 正解",        "g6-u6-l4-eq-03", ["8x=56","x=56/8","x=7"]),
    ("eq-03 另一条正确路", "g6-u6-l4-eq-03", ["8x=56","4x=28","x=7"]),
    ("eq-03 用错运算",    "g6-u6-l4-eq-03", ["8x=56","x=56-8","x=48"]),
]
for name, pid, steps in demos:
    r = analyze_attempt(BY[pid], steps)
    where = "全程合法,已解出" if r["solved"] else f"卡在第 {r['stuck']} 步"
    print(f"  {name:16s}: {steps}  → {where}")

# 4 ───────────────────────────────────────────────────────────────
line("④ 五类知识点诊断(误规则重放,确定性命名)")
cases = [
    ("INV_MULT", "g6-u6-l4-eq-03", ["8x=56","x=56-8"]),     # 该除却减
    ("INV_ADD",  "g6-u6-l4-eq-02", ["17=x+9","x=17/9"]),    # 该减却除
    ("ARITH",    "g6-u6-l4-eq-03", ["8x=56","x=56/8","x=8"]),# 方法对算错
    ("TRANSLATE","g6-u6-l4-wp-04", ["w=27*3"]),             # 列式错
    ("不记录",   "g6-u6-l4-eq-03", ["8x=56","x+1=x"]),       # 矛盾式 → 不污染
]
for expect, pid, steps in cases:
    r = analyze_attempt(BY[pid], steps)
    d = r["diagnosis"]
    if d: print(f"  {expect:9s}: 卡第{r['stuck']}步 → 【{d['kp']}】{d['reason']}")
    else: print(f"  {expect:9s}: 卡第{r['stuck']}步 → 不记录(状态 {r['steps'][r['stuck']-1]['status']},无法可靠归因)")

# 5 ───────────────────────────────────────────────────────────────
line("⑤ 模拟一次学情:多题做下来,自动聚合薄弱知识点")
profile = {}
session = [
    ("g6-u6-l4-eq-03", ["8x=56","x=56-8"]),
    ("g6-u6-l4-eq-01", ["18=2x","x=18-2"]),
    ("g6-u6-l4-eq-05", ["6x=45","x=45-6"]),
    ("g6-u6-l4-eq-02", ["17=x+9","x=17/9"]),
    ("g6-u6-l4-wp-04", ["w=27*3"]),
    ("g6-u6-l4-eq-03", ["8x=56","x=56/8","x=7"]),   # 这道做对了
]
for pid, steps in session:
    d = analyze_attempt(BY[pid], steps)["diagnosis"]
    if d:
        w = profile.setdefault(d["kp"], {"count":0, "examples":[]})
        w["count"] += 1; w["examples"].append(f"{pid}:{d['bad_step']}")
print("  本次会话学情档案(按薄弱程度排序):")
for kp, w in sorted(profile.items(), key=lambda x:-x[1]["count"]):
    print(f"    ×{w['count']}  {kp:9s} {KNOWLEDGE_POINTS[kp].split('(')[0]}")
    print(f"          证据: {', '.join(w['examples'])}")

# 6 ───────────────────────────────────────────────────────────────
line("⑥ 间隔回忆题(Cool-Down,可换数重练)")
sr = DATA["spaced_retrieval"][0]
print(f"  {sr['id']}: {sr['stem']}  (答案 {sr['check']['answer']})  — {sr['note'][:40]}…")

print("\n" + "★"*64)
print("以上全部确定性、零模型。模型在真实系统里只把这些事实说成一句人话。")
print("★"*64)
