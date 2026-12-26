#!/usr/bin/env python3
"""POC: from a wrong attempt -> which knowledge point is weak -> RECORD it.

Pipeline demonstrated (all deterministic, zero LLM):
  messy student lines
    -> parse.normalize  (8x=56 -> 8*x = 56; routes junk to "menu")
    -> step check       (solution-set preserving; locate first bad step)
    -> malrule replay   (name WHICH knowledge point the error reveals)
    -> record           (write a weak_point into the student profile)

The malrule replay is the "discover + deterministic verify" idea, done with a
small library of common wrong moves: we generate candidate misconceptions,
compute what each would produce, and keep the one that REPRODUCES the student's
actual number. So the knowledge point is named, and it's verified against the
student's own work — not guessed by a model.
"""
from __future__ import annotations
import ast, json, sys
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from controller.parse import parse_equation, CantParse   # noqa: E402

# ---- linear solver (same engine as step_check_poc) ------------------------
class NonLinear(Exception): pass
def lin(node, var):
    if isinstance(node, ast.Expression): return lin(node.body, var)
    if isinstance(node, ast.BinOp):
        a1,b1=lin(node.left,var); a2,b2=lin(node.right,var)
        o=node.op
        if isinstance(o,ast.Add): return (a1+a2,b1+b2)
        if isinstance(o,ast.Sub): return (a1-a2,b1-b2)
        if isinstance(o,ast.Mult):
            if a1==0: return (a2*b1,b2*b1)
            if a2==0: return (a1*b2,b1*b2)
            raise NonLinear("x*x")
        if isinstance(o,ast.Div):
            if a2!=0: raise NonLinear("/x")
            return (a1/b2,b1/b2)
        raise NonLinear("op")
    if isinstance(node, ast.UnaryOp):
        a,b=lin(node.operand,var)
        return (-a,-b) if isinstance(node.op,ast.USub) else (a,b)
    if isinstance(node, ast.Constant):
        if isinstance(node.value,int): return (F(0),F(node.value))
        raise NonLinear("non-int")
    if isinstance(node, ast.Name):
        if node.id==var: return (F(1),F(0))
        raise NonLinear("name")
    raise NonLinear("expr")

def solve(lhs, rhs, var):
    aL,bL=lin(ast.parse(lhs,mode="eval"),var)
    aR,bR=lin(ast.parse(rhs,mode="eval"),var)
    A,B=aL-aR,bL-bR
    if A==0: return None
    return -B/A

# ---- knowledge points -----------------------------------------------------
KP = {
  "INV_MULT":  "用逆运算解乘法型方程:要除,不能减/加(6.EE.B.7)",
  "INV_ADD":   "用逆运算解加法型方程:要减,不能除/乘(6.EE.B.7)",
  "ARITH":     "运算/计算准确性(6.NS.B.3)",
  "TRANSLATE": "把文字情境列成方程(6.EE.B.6/7)",
  "UNKNOWN":   "这一步的具体知识点待 AI 进一步判断",
}

def _eval_side(s, var, xval):
    a, b = lin(ast.parse(s, mode="eval"), var)
    return a * F(xval) + b

def classify(problem, bad_line, bad_val, truth):
    """Name the weak knowledge point by replaying common malrules on the
    ORIGINAL numbers of this problem (orientation-independent)."""
    # word-problem setup error: first line already wrong vs target
    if problem.get("type") == "word_problem" and bad_line.get("is_setup"):
        return "TRANSLATE", "列式那一步就和正确方程对不上 → 翻译情境的能力薄弱"

    chk = problem["check"]; var = chk["var"]; v = bad_val
    if v is None:
        return "UNKNOWN", "无法定到具体知识点"
    try:
        aL, _ = lin(ast.parse(chk["lhs"], mode="eval"), var)
        coefL = aL
        var_side, other_side = ((chk["lhs"], chk["rhs"]) if coefL != 0
                                else (chk["rhs"], chk["lhs"]))
        m = abs(lin(ast.parse(var_side, mode="eval"), var)[0])   # |coefficient of x|
        oc = abs(_eval_side(other_side, var, 0))                 # the "other side" number
    except NonLinear:
        return "UNKNOWN", "无法定到具体知识点"

    if m != 1:  # multiplicative  m*x = oc
        for val, why in [(oc - m, "把系数减掉了(该除以系数)"),
                         (oc + m, "把系数加上了(该除以系数)"),
                         (oc * m, "又乘了一次系数(该除以系数)")]:
            if v == val:
                return "INV_MULT", why
        return "ARITH", "方法对、最后算错了一步"
    else:       # additive  x + c1 = oc
        c1 = abs(_eval_side(var_side, var, 0))                   # the added constant
        cands = [(oc * c1, "用了乘法(该用减法)"), (oc, "没做逆运算")]
        if c1 != 0:
            cands.insert(0, (oc / c1, "用了除法(该用减法)"))
        for val, why in cands:
            if v == val:
                return "INV_ADD", why
        return "ARITH", "方法对、最后算错了一步"

# ---- minimal profile recorder (mirrors controller/profile.py weak_points) --
def record(profile, kp_key, evidence):
    wps = profile.setdefault("weak_points", [])
    concept = kp_key
    ex = next((w for w in wps if w["concept"]==concept), None)
    if ex is None:
        wps.append({"concept":concept, "label":KP[kp_key],
                    "evidence_count":1, "evidence":[evidence], "status":"open"})
    else:
        ex["evidence_count"]+=1; ex["evidence"].append(evidence)
        ex["evidence"]=ex["evidence"][-5:]

# ---- run -------------------------------------------------------------------
def attempt(problem, raw_steps, profile):
    var=problem["check"]["var"]; truth=F(problem["check"]["answer"])
    print(f"\n# {problem['id']}: {problem['stem']}  (解 {var}={truth})")
    prev_solution = truth   # the given equation's solution
    for i,raw in enumerate(raw_steps,1):
        try:
            lhs,rhs,v = parse_equation(raw)
        except CantParse as e:
            print(f"  第{i}步 {raw!r}: 解析不了({e}) → 弹菜单,不瞎猜"); return
        try:
            val=solve(lhs,rhs,var)
        except NonLinear as e:
            print(f"  第{i}步 {raw!r}: 非线性({e}) → 弹菜单"); return
        ok = (val==truth)
        print(f"  第{i}步 {raw!r:16s} -> {var}={val}  {'✅' if ok else '❌'}")
        if not ok:
            bad_line={"is_setup": (i==1 and problem.get('type')=='word_problem')}
            kp,why = classify(problem, bad_line, val, truth)
            print(f"     ↳ 诊断: 卡在第{i}步;知识点【{kp}】— {why}")
            print(f"     ↳ 记录: weak_point '{kp}'  ({KP[kp]})")
            record(profile, kp, {"problem":problem['id'],"bad_step":raw,
                                 "got":str(val),"reason":why})
            return
    print("  ✅ 全程合法,答案可信")

def main():
    data=json.loads(Path("courses/g6-u6-l4-solving-equations.json").read_text())
    by={p["id"]:p for p in data["problems"]}
    profile={"student_id":"demo","weak_points":[]}

    print("="*72)
    attempt(by["g6-u6-l4-eq-03"], ["8x=56", "x = 56 - 8", "x=48"], profile)      # 减代除
    attempt(by["g6-u6-l4-eq-01"], ["18 = 2x", "x = 18 - 2", "x = 16"], profile)  # 又一次减代除
    attempt(by["g6-u6-l4-eq-02"], ["17 = x+9", "x = 17/9"], profile)             # 除代减
    attempt(by["g6-u6-l4-eq-03"], ["8x=56", "x = 56÷8", "x = 8"], profile)       # 方法对算错
    attempt(by["g6-u6-l4-wp-04"], ["w = 27*3", "w=81"], profile)                 # 列式错
    attempt(by["g6-u6-l4-eq-03"], ["8x=56", "x = 56/8", "x=7"], profile)         # 全对

    print("\n"+"="*72)
    print("学情档案(记录结果)：")
    print(json.dumps(profile, ensure_ascii=False, indent=2))

if __name__=="__main__":
    main()
