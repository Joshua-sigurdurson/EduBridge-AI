"""Token budgeting and prompt packing.

We never call a real tokenizer — that would require shipping a model file
or making an HTTP roundtrip to llama-server's /tokenize per turn. Instead
we use a conservative estimator with a 15% safety margin, calibrated to
Gemma's vocabulary (CJK chars ≈ 1 token, English ≈ 3.5 chars/token).

All three live modes (Socratic / Review / Recall) and the background
summarizer share the same 1024-token ctx cap by default.
"""

from __future__ import annotations

DEFAULT_CTX = 1024
ROLE_OVERHEAD = 4              # tokens spent on role markers per chat message
SAFETY_MARGIN = 8              # subtract from budget so we never sit on the edge

# Output reserves per mode.
RESERVE_SOCRATIC = 250
RESERVE_REVIEW   = 600
RESERVE_RECALL   = 350
RESERVE_SUMMARIZER = 150

# Hard caps for blocks that we control (not the model's output).
MAX_ROLLING_TOKENS = 120
MAX_SESSIONS_BLOCK_TOKENS = 220


def est_tokens(s: str) -> int:
    """Conservative token estimate for arbitrary text."""
    if not s:
        return 0
    cjk = sum(1 for c in s if "一" <= c <= "鿿")
    ascii_chars = len(s) - cjk
    # CJK: ~1 token/char; English: ~3.5 chars/token; +2 padding per chunk.
    return cjk + (ascii_chars // 3) + 2


def msg_cost(message: dict) -> int:
    return est_tokens(message.get("content", "")) + ROLE_OVERHEAD


def _greedy_tail(messages: list[dict], budget: int) -> list[dict]:
    """Take the newest messages that still fit in `budget`."""
    window: list[dict] = []
    used = 0
    for m in reversed(messages):
        c = msg_cost(m)
        if used + c > budget:
            break
        window.insert(0, m)
        used += c
    return window


# ----------------------------- live chat packers ----------------------------

def pack_socratic(system_prompt: str, rolling_summary: str,
                  recent: list[dict], user_message: str,
                  ctx: int = DEFAULT_CTX) -> list[dict]:
    sys_block = system_prompt
    if rolling_summary:
        sys_block += f"\n\nSTUDENT CONTEXT:\n{rolling_summary}"

    budget = ctx - RESERVE_SOCRATIC - SAFETY_MARGIN
    used = est_tokens(sys_block) + ROLE_OVERHEAD
    used += est_tokens(user_message) + ROLE_OVERHEAD
    history_budget = max(0, budget - used)

    window = _greedy_tail(recent, history_budget)
    return [{"role": "system", "content": sys_block}] + window + \
           [{"role": "user", "content": user_message}]


def pack_review(system_prompt: str, rolling_summary: str,
                user_message: str, ctx: int = DEFAULT_CTX) -> list[dict]:
    """Review mode drops chat history per design B."""
    sys_block = system_prompt
    if rolling_summary:
        sys_block += f"\n\nSTUDENT CONTEXT:\n{rolling_summary}"
    return [
        {"role": "system", "content": sys_block},
        {"role": "user", "content": user_message},
    ]


def pack_recall(system_prompt: str, rolling_summary: str,
                session_summaries: list[dict], recent: list[dict],
                user_message: str, ctx: int = DEFAULT_CTX) -> list[dict]:
    """Recall mode: load recent session summaries, keep last 1-2 chat msgs only."""
    # Build sessions block from newest, capped at MAX_SESSIONS_BLOCK_TOKENS.
    lines = []
    used_sessions = 0
    header = "PAST SESSIONS (most recent first):\n"
    for s in reversed(session_summaries):
        line = f"- {s.get('date','?')} [{s.get('topic','?')}]: {s.get('summary','')}\n"
        c = est_tokens(line)
        if used_sessions + c > MAX_SESSIONS_BLOCK_TOKENS:
            break
        lines.append(line)
        used_sessions += c
    sessions_block = header + "".join(lines) if lines else ""

    sys_block = system_prompt
    if sessions_block:
        sys_block += "\n\n" + sessions_block
    if rolling_summary:
        sys_block += f"\nCURRENT STUDENT CONTEXT:\n{rolling_summary}"

    budget = ctx - RESERVE_RECALL - SAFETY_MARGIN
    used = est_tokens(sys_block) + ROLE_OVERHEAD
    used += est_tokens(user_message) + ROLE_OVERHEAD
    chat_budget = max(0, budget - used)

    # Only the last 1-2 messages, fit within chat_budget.
    window = _greedy_tail(recent[-2:], chat_budget)
    return [{"role": "system", "content": sys_block}] + window + \
           [{"role": "user", "content": user_message}]


# ----------------------------- background summarizer ----------------------------

def pack_summarizer(summarizer_system_prompt: str, current_rolling: str,
                    popped_messages: list[dict], ctx: int = DEFAULT_CTX) -> list[dict]:
    """Pack a one-shot summarization call. Used by the background thread."""
    budget = ctx - RESERVE_SUMMARIZER - SAFETY_MARGIN
    used = est_tokens(summarizer_system_prompt) + ROLE_OVERHEAD

    header = (f"CURRENT ROLLING SUMMARY (≤{MAX_ROLLING_TOKENS} tokens — keep what's still relevant):\n"
              f"{current_rolling or '(none yet)'}\n\n"
              "NEW MESSAGES SINCE LAST SUMMARY (oldest first):\n")
    used += est_tokens(header) + ROLE_OVERHEAD
    msgs_budget = max(0, budget - used)

    # Fit as many oldest popped messages as we can.
    lines = []
    used_msgs = 0
    for m in popped_messages:
        line = f"{m.get('role','?').upper()}: {m.get('content','')[:600]}\n"
        c = est_tokens(line)
        if used_msgs + c > msgs_budget:
            break
        lines.append(line)
        used_msgs += c

    full_user = header + "".join(lines)
    return [
        {"role": "system", "content": summarizer_system_prompt},
        {"role": "user", "content": full_user},
    ]
