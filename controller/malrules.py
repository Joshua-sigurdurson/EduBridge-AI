"""Adapter to MalruleLib — an executable misconception library.

⚠️ LICENSING (read before any commercial pivot):
MalruleLib is under a **Non-Commercial + Attribution + Share-Alike** license.
For that reason it is **NOT vendored into this repository** — its code stays
external and is loaded at runtime from MALRULELIB_PATH (default ~/malrulelib).
This keeps EduBridge's own code free of the share-alike obligation and makes a
future commercial pivot a clean swap (remove this adapter's backend).
See `Documents/EduBridge/THIRD_PARTY_LICENSES.md`. Attribution:
MalruleLib — https://github.com/sonkar-lab/malrulelib (Non-Commercial License).

What this gives us: given a problem and the student's WRONG answer, we run each
documented misconception's executable rule and check which one *reproduces* the
student's answer. That VERIFIES the misconception against the student's own
number — deterministic, no LLM, no hallucination.
"""
from __future__ import annotations
import os
import sys
import inspect
import importlib.util
from fractions import Fraction
from pathlib import Path

MALRULELIB_PATH = os.environ.get("MALRULELIB_PATH", str(Path.home() / "malrulelib"))

_AVAILABLE: bool | None = None
_TOPIC_CACHE: dict[str, list] = {}


def available() -> bool:
    """True if MalruleLib is present and importable; adds it to sys.path once."""
    global _AVAILABLE
    if _AVAILABLE is None:
        ok = (Path(MALRULELIB_PATH) / "utils" / "malrule_base.py").exists()
        if ok and MALRULELIB_PATH not in sys.path:
            sys.path.insert(0, MALRULELIB_PATH)
        _AVAILABLE = ok
    return _AVAILABLE


def _load_topic(topic: str) -> list:
    """Load all concrete Malrule instances for a topic folder. Cached."""
    if not available():
        return []
    if topic in _TOPIC_CACHE:
        return _TOPIC_CACHE[topic]
    from utils import Malrule  # MalruleLib base class
    rules = []
    base = Path(MALRULELIB_PATH) / "malrules" / topic
    if base.exists():
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            f = d / "malrule_algorithm.py"
            if not f.exists():
                continue
            try:
                spec = importlib.util.spec_from_file_location(f"ml_{topic}_{d.name}", str(f))
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                cls = next((v for v in vars(mod).values()
                            if inspect.isclass(v) and issubclass(v, Malrule)
                            and v is not Malrule and not inspect.isabstract(v)), None)
                if cls is not None:
                    inst = cls()
                    rules.append((inst.get_name(), inst.get_description(), inst))
            except Exception:
                continue  # never let a broken malrule break diagnosis
    _TOPIC_CACHE[topic] = rules
    return rules


def topics() -> list[str]:
    if not available():
        return []
    base = Path(MALRULELIB_PATH) / "malrules"
    return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.exists() else []


def _eq(a, b) -> bool:
    """Compare a malrule's predicted answer to the student's answer."""
    try:
        return Fraction(str(a)) == Fraction(str(b))
    except Exception:
        return str(a).strip() == str(b).strip()


def get_rule(topic: str, name: str):
    """Return {'name','description'} for a named malrule in a topic, or None.

    Lets callers reuse MalruleLib's published name + description for a
    misconception they detected themselves (e.g. by deterministic replay),
    so the LABEL stays sourced from the library even when MalruleLib's own
    executable rule doesn't fit the equation form.
    """
    for n, desc, _rule in _load_topic(topic):
        if n == name:
            return {"name": n, "description": desc}
    return None


def match_misconception(topic: str, operands=None, operation: str = "",
                        student_answer=None, metadata=None):
    """Find which documented misconception reproduces the student's wrong answer.

    Returns {'name', 'description', 'predicted'} or None.
    The match is a VERIFICATION: the misconception's executable rule must produce
    exactly the student's answer. If none matches -> not a known structural
    misconception (likely a computation slip, or a novel one for AI to discover).

    `operands` suits arithmetic/fraction malrules; `metadata` (e.g. the equation
    string + equation_type) suits algebra/equation malrules. Pass whichever the
    topic's rules read.
    """
    if not available():
        return None
    from utils import Problem
    from utils.malrule_base import DifficultyLevel
    prob = Problem(text="", operands=operands or [], operation=operation,
                   level=1, difficulty=DifficultyLevel.EASY, metadata=metadata or {})
    for name, desc, rule in _load_topic(topic):
        try:
            predicted = rule.calculate_expected_answer(prob)
        except Exception:
            continue
        if _eq(predicted, student_answer):
            return {"name": name, "description": desc, "predicted": str(predicted)}
    return None


if __name__ == "__main__":
    print("MalruleLib available:", available(), "@", MALRULELIB_PATH)
    print("topics:", topics()[:6], "…")
    r = match_misconception("fractions", [(1, 2), (1, 3)], "add", "2/5")
    print("1/2 + 1/3, student answered 2/5 ->", r["name"] if r else None)
