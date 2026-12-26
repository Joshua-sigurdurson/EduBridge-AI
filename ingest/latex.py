"""Reduce a LaTeX math fragment to plain algebra that controller.parse can read.

This lives in the ingest layer on purpose: LaTeX is a property of imported
content, not of student-typed input, so controller/parse.py stays focused on
real student typing. We only need enough coverage to recognize linear
equations; anything we can't reduce simply stays unparsed → engine="ai".
"""
from __future__ import annotations

import re

# \red{X} \blueD{X} \maroonC{X} \color{c}{X} \colorbox{c}{X} -> X
_COLOR = re.compile(
    r"\\(?:color|colorbox)\s*\{[^{}]*\}\s*\{([^{}]*)\}"
    r"|\\[a-zA-Z]*(?:red|blue|green|purple|maroon|pink|gold|orange|gray|grey"
    r"|teal|tan|silver|mint|indigo|violet)[A-Z]?\s*\{([^{}]*)\}",
    re.IGNORECASE,
)
# \dfrac{A}{B} \frac{A}{B} \tfrac{A}{B} -> (A)/(B)
_FRAC = re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
# spacing / layout commands to drop
_DROP = re.compile(
    r"\\(?:qquad|quad|,|;|:|!|left|right|displaystyle|textstyle| \|"
    r"|begin\{[^}]*\}|end\{[^}]*\})"
)


def latex_to_plain(s: str) -> str:
    if not s:
        return ""
    prev = None
    # iterate: fractions/colors can nest a couple levels deep
    for _ in range(4):
        if s == prev:
            break
        prev = s
        s = _COLOR.sub(lambda m: m.group(1) or m.group(2) or "", s)
        s = _FRAC.sub(r"(\1)/(\2)", s)
    s = s.replace(r"\cdot", "*").replace(r"\times", "*").replace(r"\div", "/")
    s = s.replace(r"\!", "").replace(r"\,", "").replace(r"\\", " ")
    s = _DROP.sub("", s)
    # any remaining \command -> drop the backslash+name (keep following content)
    s = re.sub(r"\\[a-zA-Z]+", "", s)
    s = s.replace("{", "").replace("}", "")
    return s.strip()
