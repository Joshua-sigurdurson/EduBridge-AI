"""Normalize messy student-typed math into a clean, parseable equation.

The step-checker needs `lhs = rhs` with explicit operators (8*x, not 8x).
Real students type `8x=56`, `x = 56 ÷ 8`, `½`, etc. This module normalizes
what it confidently can, and REFUSES (raises CantParse) on anything it can't
safely interpret — in the real system a CantParse routes to the fallback menu
instead of guessing. Failing loudly > silently misreading.

Pure stdlib. Linear single-variable scope (Lesson 4).
"""
from __future__ import annotations
import re

VARS = "abcdefghijklmnopqrstuvwxyz"   # any single lowercase letter is a variable

class CantParse(Exception):
    pass

# unicode fraction glyphs -> (num, den)
_FRAC = {
    "½": (1, 2), "⅓": (1, 3), "⅔": (2, 3), "¼": (1, 4), "¾": (3, 4),
    "⅕": (1, 5), "⅖": (2, 5), "⅗": (3, 5), "⅘": (4, 5),
    "⅙": (1, 6), "⅚": (5, 6), "⅛": (1, 8), "⅜": (3, 8), "⅝": (5, 8), "⅞": (7, 8),
}

def _expand_fractions(s: str) -> str:
    out = []
    for ch in s:
        if ch in _FRAC:
            n, d = _FRAC[ch]
            # a digit immediately before a fraction glyph is a mixed number
            # (handled in normalize by inserting '+'); here just emit (n/d)
            out.append(f"({n}/{d})")
        else:
            out.append(ch)
    return "".join(out)

def normalize(raw: str) -> str:
    """Return a cleaned expression string using only  + - * / ( )  digits and var.
    Raises CantParse if anything unexpected remains.
    """
    s = raw.strip()
    if not s:
        raise CantParse("empty")
    # strip surrounding LaTeX $ and whitespace
    s = s.replace("$", "")
    # unify operators
    s = (s.replace("×", "*").replace("·", "*").replace("∙", "*")
           .replace("÷", "/").replace("∶", "/")
           .replace("−", "-").replace("—", "-").replace("–", "-")
           .replace("＝", "="))
    # mixed number: digit directly before a fraction glyph  => digit + (a/b)
    s = re.sub(r"(\d)\s*([½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞])", r"\1+\2", s)
    s = _expand_fractions(s)
    # remove spaces now (after mixed-number handling)
    s = re.sub(r"\s+", "", s)
    # implicit multiplication
    s = re.sub(r"(\d)([A-Za-z(])", r"\1*\2", s)   # 8x -> 8*x, 3( -> 3*(
    s = re.sub(r"(\))(\d|[A-Za-z(])", r"\1*\2", s) # )( -> )*(, )x, )3
    s = re.sub(r"([A-Za-z])(\()", r"\1*\2", s)     # x( -> x*(  (rare)
    # validate: only allowed characters remain ('.' allows decimals like 6.2)
    bad = re.sub(r"[0-9A-Za-z+\-*/().=.]", "", s)
    if bad:
        raise CantParse(f"unexpected chars: {bad!r}")
    # find the variable(s) actually present
    letters = set(re.findall(r"[A-Za-z]", s))
    unknown = letters - set(VARS)
    if unknown:
        raise CantParse(f"unknown symbol(s): {sorted(unknown)}")
    if len(letters) > 1:
        raise CantParse(f"more than one variable: {sorted(letters)}")
    return s

def parse_equation(raw: str):
    """raw -> (lhs, rhs, var). Raises CantParse if not a single-var equation."""
    if "=" not in raw:
        raise CantParse("no '=' (not an equation step)")
    if raw.count("=") != 1:
        raise CantParse("multiple '='")
    L, R = raw.split("=", 1)
    lhs, rhs = normalize(L), normalize(R)
    letters = set(re.findall(r"[A-Za-z]", lhs + rhs))
    if not letters:
        raise CantParse("no variable in equation")
    if len(letters) > 1:
        raise CantParse(f"more than one variable: {sorted(letters)}")
    var = letters.pop()
    return lhs, rhs, var


# quick self-test when run directly
if __name__ == "__main__":
    tests = ["8x=56", "x = 56 ÷ 8", "x=7", "(1/4)x = 21", "x+4⅚=9",
             "3w = 27", "56 = 8·x", "x = 56/x", "solve it pls", "2y + 3y = 10x"]
    for t in tests:
        try:
            print(f"{t:18s} -> {parse_equation(t)}")
        except CantParse as e:
            print(f"{t:18s} -> CantParse: {e}  (→ 菜单)")
