"""Map a universal Perseus record -> EduBridge problem JSON.

Two layers:
  1. Universal record (always): id, stem, answer, hints, widget_type, ... —
     AI-readable for ANY content type.
  2. Engine enrichment (only when verifiable): if the stem contains a single
     -variable linear equation AND solving it reproduces the stored answer,
     attach check{var,lhs,rhs,answer} and tag engine="stepcheck". Otherwise
     engine="ai". The tag is thus VERIFIED, never guessed.
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Optional

from .latex import latex_to_plain

# Reuse the live deterministic utilities (read-only; no runtime coupling).
try:
    from controller.parse import parse_equation, CantParse
    from controller.stepcheck import solve, NonLinear
    _ENGINE_OK = True
except Exception:                      # keep ingest usable even if controller absent
    _ENGINE_OK = False

    class CantParse(Exception):
        pass

# $...=...$  segments (inline or display) that might be an equation
_EQ_SEG_RE = re.compile(r"\$+([^$]*=[^$]*?)\$+")


def _as_fraction(v) -> Optional[Fraction]:
    try:
        return Fraction(str(v).strip())
    except Exception:
        return None


def _try_equation(stem: str, answer) -> Optional[dict]:
    """Return verified check{} or None. Verified = solving the extracted
    equation yields exactly the stored numeric answer."""
    if not _ENGINE_OK or not answer:
        return None
    target = _as_fraction(answer[0] if isinstance(answer, list) else answer)
    if target is None:
        return None
    for seg in _EQ_SEG_RE.findall(stem or ""):
        try:
            lhs, rhs, var = parse_equation(latex_to_plain(seg))
            sol = solve(lhs, rhs, var)
        except (CantParse, NonLinear, Exception):
            continue
        if sol is not None and sol == target:
            return {"var": var, "lhs": lhs, "rhs": rhs, "answer": str(sol)}
    return None


def build_problem(record: dict, exercise: dict, lesson_id: Optional[str],
                  channel: str) -> dict:
    """Universal record + exercise context -> problem dict."""
    pid = "kh-" + (record.get("item_id") or "")[:16]
    check = (_try_equation(record.get("stem", ""), record.get("answer"))
             if record.get("widget_type") in ("numeric-input", "input-number") else None)

    prob = {
        "id": pid,
        "source": channel,
        "kolibri_exercise_id": exercise.get("kolibri_id") or exercise.get("id"),
        "lesson_kolibri_id": lesson_id,
        "title": exercise.get("title"),
        "widget_type": record.get("widget_type"),
        "stem": record.get("stem"),
        "stem_plain": record.get("stem_plain"),
        "stem_render": record.get("stem_render"),   # student-facing (images kept)
        "answer": record.get("answer"),
        "choices": record.get("choices"),
        "parts": record.get("parts") or [],     # all sub-questions, in stem order
        "hints": record.get("hints"),          # step-by-step ground truth for AI
        "images": record.get("images") or [],
        "figure_text": record.get("figure_text") or "",  # numbers on the figure, for AI
        "exercise_checksum": exercise.get("checksum"),    # locates the .perseus for images
        "has_visual": record.get("has_visual", False),
        "engine": "stepcheck" if check else "ai",
    }
    if check:
        prob["check"] = check
    return prob
