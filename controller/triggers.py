"""Trigger detection for switching from Socratic mode to Knowledge Review mode.

Returns a TriggerResult describing whether to switch and what concept to explain.
All detection is rule-based Python — the model never decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# --- Trigger 1: direct concept question -------------------------------------

CONCEPT_QUESTION_PATTERNS = [
    re.compile(r"\bwhat\s+(?:is|are|does|do)\b", re.IGNORECASE),
    re.compile(r"\bwhat'?s\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+do\s+you\s+mean\s+by\b", re.IGNORECASE),
    re.compile(r"\bi\s+don'?t\s+know\s+what\b", re.IGNORECASE),
    re.compile(r"\bcan\s+you\s+explain\b", re.IGNORECASE),
    re.compile(r"什么是"),
    re.compile(r"是什么(?:意思)?"),
    re.compile(r"什么意思"),
    re.compile(r"解释一下"),
]

# --- Trigger 3: low-engagement / "I don't know" replies ---------------------

IDK_PATTERNS = [
    re.compile(r"^\s*i\s*don'?t\s*know\.?\s*$", re.IGNORECASE),
    re.compile(r"^\s*idk\.?\s*$", re.IGNORECASE),
    re.compile(r"^\s*no\s+idea\.?\s*$", re.IGNORECASE),
    re.compile(r"^\s*dunno\.?\s*$", re.IGNORECASE),
    re.compile(r"^\s*not\s+sure\.?\s*$", re.IGNORECASE),
    re.compile(r"^\s*我不知道\s*[。.]?\s*$"),
    re.compile(r"^\s*不知道\s*[。.]?\s*$"),
]

IDK_THRESHOLD = 3
WRONG_ANSWER_THRESHOLD = 3

# --- Trigger 4: recall ("what did we talk about?") --------------------------

RECALL_PATTERNS = [
    re.compile(r"\bwhat\s+did\s+we\s+(?:talk|discuss|do|cover|study)\b", re.IGNORECASE),
    re.compile(r"\bdo\s+you\s+remember\b", re.IGNORECASE),
    re.compile(r"\bremember\s+when\b", re.IGNORECASE),
    re.compile(r"\blast\s+(?:time|session|class)\b", re.IGNORECASE),
    re.compile(r"\bthis\s+week\s+(?:we|i)\b", re.IGNORECASE),
    re.compile(r"\bwhat\s+have\s+(?:we|i)\s+(?:done|studied|learned)\b", re.IGNORECASE),
    re.compile(r"\brecap\b", re.IGNORECASE),
    re.compile(r"我们(?:之前|以前|上次|昨天|前几天)"),
    re.compile(r"上次(?:聊|讲|学|做)"),
    re.compile(r"我们(?:讨论|聊|说)过"),
    re.compile(r"你还记得"),
    re.compile(r"复盘"),
    re.compile(r"回顾"),
]


def is_recall_question(message: str) -> bool:
    return any(p.search(message) for p in RECALL_PATTERNS)


@dataclass
class TriggerResult:
    fired: bool
    reason: str = ""              # "concept_question" | "prereq_gap" | "idk_loop" | ""
    concept_name: str = ""        # short label, e.g. "denominator", "understanding variables"
    concept_hint: str = ""        # detailed hint for the prompt builder
    user_phrase: str = ""         # the raw user phrase that triggered (for context)


# Short tokens that are explicitly NOT signs of disengagement.
# These are common student replies (greetings, confirmations, numbers,
# single-letter math answers) that we must NOT count as IDK.
_SHORT_OK_TOKENS = {
    # confirmations
    "yes", "y", "no", "n", "ok", "okay", "k", "sure", "yep", "yeah", "nope",
    # greetings
    "hi", "hey", "yo", "hello", "sup",
    # math answers (single letter or symbol)
    "x", "y", "z", "+", "-", "=", "?",
    # Chinese
    "好", "对", "嗯", "是", "可以", "你好", "嗨",
}


def is_idk(message: str) -> bool:
    """A message is IDK only if it explicitly signals disengagement.

    Pure-empty, the recognised IDK patterns, OR very short non-substantive
    chatter (1-2 chars that aren't on the OK whitelist and aren't digits).
    We deliberately do NOT flag short greetings, single-letter answers,
    numbers, or yes/no — those are normal student interaction.
    """
    msg = message.strip()
    if not msg:
        return True
    # Recognised IDK patterns always count.
    if any(p.search(msg) for p in IDK_PATTERNS):
        return True
    # Very short non-substantive: 1-2 chars, not a number, not a known word.
    if len(msg) <= 2:
        low = msg.lower()
        if low in _SHORT_OK_TOKENS:
            return False
        if msg.isdigit() or msg.lstrip("-").isdigit():
            return False
        return True
    return False


def is_concept_question(message: str) -> bool:
    return any(p.search(message) for p in CONCEPT_QUESTION_PATTERNS)


_EXTRACT_PATTERNS = [
    re.compile(r"what\s+is\s+(?:an|a|the)?\s*(.+?)[\?\.!]*$", re.IGNORECASE),
    re.compile(r"what\s+are\s+(.+?)[\?\.!]*$", re.IGNORECASE),
    re.compile(r"what'?s\s+(?:an|a|the)?\s*(.+?)[\?\.!]*$", re.IGNORECASE),
    re.compile(r"what\s+does\s+(.+?)\s+mean[\?\.!]*$", re.IGNORECASE),
    re.compile(r"what\s+do\s+you\s+mean\s+by\s+(.+?)[\?\.!]*$", re.IGNORECASE),
    re.compile(r"i\s+don'?t\s+know\s+what\s+(?:an|a|the)?\s*(.+?)\s+(?:is|are|means)[\?\.!]*$", re.IGNORECASE),
    re.compile(r"can\s+you\s+explain\s+(?:what\s+)?(?:an|a|the)?\s*(.+?)[\?\.!]*$", re.IGNORECASE),
    re.compile(r"什么是\s*(.+?)\s*[？?。.!]*$"),
    re.compile(r"(.+?)\s*是什么(?:意思)?\s*[？?。.!]*$"),
    re.compile(r"解释一下\s*(.+?)\s*[？?。.!]*$"),
]


# Concepts we never want to write to weak_points — they're answers about
# the current problem instance, not actual knowledge gaps.
_CONCEPT_BLACKLIST = {
    # generic deictic (with and without leading article — extract_concept
    # already strips an/a/the from the front, so we need the bare forms too)
    "this", "that", "it", "one", "thing",
    "this one", "that one", "this problem", "that problem",
    "next step", "the next step",
    "answer", "the answer",
    "result", "the result",
    "solution", "the solution",
    "value", "the value",
    "number", "the number",
    "problem", "the problem",
    "question", "the question",
    "equation", "the equation",
    "way", "right way", "correct way",
    "point", "the point",
    "idea", "the idea",
    "thing", "the thing",
    # single math symbols / variables
    "x", "y", "z", "n", "a", "b", "c",
    # confirmation noise
    "ok", "yes", "no", "sure",
}

# Pattern: contains a concrete equation/number → probably not a concept.
_CONCRETE_INSTANCE_RE = re.compile(r"[\d+\-=]|in\s+this|in\s+that|in\s+the\s+equation",
                                   re.IGNORECASE)


def extract_concept(message: str, curriculum_concepts: list[str] | None = None) -> str:
    """Best-effort concept name extraction from a 'what is X?' style question.

    Returns a normalized short label, or empty string if nothing usable.

    Filtering rules (to keep weak_points clean):
    - Drop blacklisted generics ("this", "the next step", etc).
    - Drop strings containing numbers, +/-/=, or "in this/the equation"
      — those are about the concrete problem, not a concept.
    - Prefer curriculum concepts (case-insensitive substring match) so
      we always normalize to canonical names like "inverse operation".
    - Require 3-50 chars after normalization.
    """
    msg = message.strip().rstrip("?.!").strip()
    candidate = ""
    for p in _EXTRACT_PATTERNS:
        m = p.search(msg)
        if m:
            candidate = m.group(1).strip(" \"'`,.;:?!")
            candidate = re.sub(r"\s+", " ", candidate).lower()
            break

    if not candidate:
        return ""

    # Reject blacklisted generics FIRST (before any curriculum matching).
    if candidate in _CONCEPT_BLACKLIST:
        return ""

    # Reject if it looks like a question about a concrete problem instance.
    if _CONCRETE_INSTANCE_RE.search(candidate):
        return ""

    # Length sanity.
    if not (3 <= len(candidate) <= 50):
        return ""

    # If candidate matches a known curriculum concept (canonical form), return it.
    # Match by whole-word substring so "it" doesn't match "arithmetic".
    if curriculum_concepts:
        cand_lower = candidate.lower()
        for c in curriculum_concepts:
            c_lower = c.lower()
            # word-boundary contains check both directions
            if (re.search(r"\b" + re.escape(c_lower) + r"\b", cand_lower)
                    or re.search(r"\b" + re.escape(cand_lower) + r"\b", c_lower)):
                return c

    return candidate


def detect_trigger(
    user_message: str,
    consecutive_idk: int,
    consecutive_wrong: int,
    current_topic: dict,
    reviewed_prereqs: set[str],
) -> TriggerResult:
    """Decide whether to enter a special mode (Review or Recall) for this turn.

    Priority: recall request > concept question > prerequisite gap > IDK loop.
    Recall is checked first because phrases like "what did we talk about" can
    syntactically look like concept questions ("what did...").
    """
    # Trigger 4: recall question (highest priority)
    if is_recall_question(user_message):
        return TriggerResult(
            fired=True,
            reason="recall_request",
            concept_name="",
            concept_hint="",
            user_phrase=user_message.strip(),
        )

    # Trigger 1: explicit concept question
    if is_concept_question(user_message):
        # Build a list of canonical concept names from curriculum so
        # extraction can normalize "inverse op" → "inverse operation".
        canonical = []
        for p in current_topic.get("prerequisites", []) or []:
            if isinstance(p, dict) and p.get("name"):
                canonical.append(p["name"])
        if current_topic.get("title"):
            canonical.append(current_topic["title"].lower())

        extracted = extract_concept(user_message, canonical)
        if not extracted:
            # Nothing useful extracted — still trigger Review for the question,
            # but use a sentinel concept name so we don't pollute weak_points.
            return TriggerResult(
                fired=True,
                reason="concept_question",
                concept_name="",          # empty = don't persist as weak_point
                concept_hint="",
                user_phrase=user_message.strip(),
            )
        return TriggerResult(
            fired=True,
            reason="concept_question",
            concept_name=extracted,
            concept_hint="",
            user_phrase=user_message.strip(),
        )

    # Trigger 2: prerequisite gap from repeated wrong practice answers
    if consecutive_wrong >= WRONG_ANSWER_THRESHOLD:
        prereqs = current_topic.get("prerequisites", []) or []
        for p in prereqs:
            if p["name"] not in reviewed_prereqs:
                return TriggerResult(
                    fired=True,
                    reason="prereq_gap",
                    concept_name=p["name"],
                    concept_hint=p.get("explain_hint", ""),
                )
        # All prereqs reviewed already — fall back to core concept
        return TriggerResult(
            fired=True,
            reason="prereq_gap",
            concept_name=current_topic.get("title", "this topic"),
            concept_hint=current_topic.get("core_concept_analogy")
                         or current_topic.get("core_concept", ""),
        )

    # Trigger 3: repeated IDK in Socratic dialogue
    if consecutive_idk >= IDK_THRESHOLD:
        # Review the core concept of the current topic
        return TriggerResult(
            fired=True,
            reason="idk_loop",
            concept_name=current_topic.get("title", "this topic"),
            concept_hint=current_topic.get("core_concept_analogy")
                         or current_topic.get("core_concept", ""),
        )

    return TriggerResult(fired=False)
