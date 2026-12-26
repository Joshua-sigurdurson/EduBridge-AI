"""Core teaching controller: holds session state, picks mode, packs prompts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .budget import (
    pack_socratic, pack_review, pack_recall,
    RESERVE_SOCRATIC, RESERVE_REVIEW, RESERVE_RECALL,
)
from .history import HistoryStore
from .profile import ProfileStore
from .prompts import SOCRATIC_PROMPT, build_review_prompt, build_recall_prompt
from .summary import (
    BackgroundSummarizer, read_rolling, read_sessions, write_rolling,
    rule_update_rolling, upsert_today_session, make_rule_session_entry,
)
from .triggers import detect_trigger, is_idk, TriggerResult


COURSES_DIR = Path(__file__).parent.parent / "courses"

POP_BATCH_ON_OVERFLOW = 6     # how many oldest messages to pop+summarize


class TutorController:
    def __init__(self, topic_file: str = "one_step_linear.json",
                 profile_store: Optional[ProfileStore] = None,
                 history_store: Optional[HistoryStore] = None,
                 summarizer: Optional[BackgroundSummarizer] = None):
        self.topic = json.loads((COURSES_DIR / topic_file).read_text())
        self.consecutive_idk: int = 0
        self.consecutive_wrong: int = 0
        self.reviewed_prereqs: set[str] = set()

        self.profile_store = profile_store or ProfileStore()
        self.history = history_store or HistoryStore(lambda: self.profile_store.eb_dir)
        self.summarizer = summarizer

        # Seed reviewed_prereqs from persisted profile.
        prof = self.profile_store.profile
        if prof:
            for w in prof.get("weak_points", []):
                if w.get("status") == "under_review":
                    self.reviewed_prereqs.add(w["concept"])

    # ---- public events from the web layer ----------------------------------

    def reset(self) -> None:
        self.consecutive_idk = 0
        self.consecutive_wrong = 0
        self.reviewed_prereqs.clear()
        self.history.reset()
        # We do NOT clear profile or sessions — those are persistent.

    def on_usb_changed(self) -> None:
        """Called by the watchdog whenever the loaded profile changes
        (new USB inserted, USB swapped, blank USB initialized, etc).

        Drops all per-session in-memory state so the new student doesn't
        inherit the previous student's IDK counter, reviewed-prereq set,
        or chat history. HistoryStore reloads from the new USB lazily on
        its next access.
        """
        self.consecutive_idk = 0
        self.consecutive_wrong = 0
        self.reviewed_prereqs.clear()
        # History will reload from the new USB the next time it's queried;
        # we don't proactively clear here because the previous USB's
        # in-memory buffer was already flushed in end_session.
        prof = self.profile_store.profile
        if prof:
            for w in prof.get("weak_points", []):
                if w.get("status") == "under_review":
                    self.reviewed_prereqs.add(w["concept"])

    def record_wrong_answer(self, problem: str = "", student_answer: str = "") -> None:
        self.consecutive_wrong += 1
        self.profile_store.record_mistake(problem, student_answer)

    def record_correct_answer(self, problem: str = "") -> None:
        self.consecutive_wrong = 0
        self.profile_store.record_correct(problem)

    def end_session(self, eb_dir_override: Optional[Path] = None) -> None:
        """Called when USB is removed, server is shutting down, or session
        has been idle past timeout.

        If the caller already knows the USB has gone (e.g. watchdog detected
        the unplug), it should pass eb_dir_override with the LAST-KNOWN
        eb_dir so we can still flush buffered messages and queue the session
        summary against that dying directory.
        """
        # Phase 1: flush in-memory buffer. Use override if profile_store has
        # already been told the USB is gone.
        flushed = self.history.flush_now(eb_dir_override=eb_dir_override)

        if self.summarizer is None:
            return

        # Phase 2: enqueue the session-end summary against the right dir.
        eb = eb_dir_override or self.profile_store.eb_dir
        if eb is None or not eb.exists():
            return
        today_msgs = self._read_today_messages(eb)
        if today_msgs:
            # Stats may already be stale by removal time; snapshot what we can.
            stats = self.profile_store.stats_snapshot()
            topic = self.profile_store.current_topic_label()
            self.summarizer.enqueue_session_end(today_msgs, stats, topic)

    # ---- chat turn ---------------------------------------------------------

    def build_turn(self, user_message: str) -> dict:
        # 1. Update IDK counter for this incoming message FIRST so the 3rd
        #    consecutive IDK itself triggers review.
        if is_idk(user_message):
            self.consecutive_idk += 1
        else:
            self.consecutive_idk = 0

        # 2. Detect triggers.
        trig = detect_trigger(
            user_message=user_message,
            consecutive_idk=self.consecutive_idk,
            consecutive_wrong=self.consecutive_wrong,
            current_topic=self.topic,
            reviewed_prereqs=self.reviewed_prereqs,
        )

        # 3. Append user message to history (buffered, may flush on batch).
        # We do NOT add to history until after the model succeeds — we keep
        # a pending variable to commit on finish_turn.
        # Actually it's simpler to commit now and roll back on failure.
        self.history.append("user", user_message, mode="")

        # 4. Read live context.
        eb = self.profile_store.eb_dir
        rolling = read_rolling(eb) if eb else ""
        recent_for_pack = self.history.recent_messages()
        # Don't include the just-appended message in recent (it goes as the
        # "user" turn separately in the packer).
        recent_for_pack = recent_for_pack[:-1] if recent_for_pack else []

        # 5. Pack prompt by mode.
        if trig.fired and trig.reason == "recall_request":
            mode = "recall"
            system_prompt = build_recall_prompt()
            sessions = read_sessions(eb) if eb else []
            messages = pack_recall(system_prompt, rolling, sessions,
                                   recent_for_pack, user_message)
            payload = self._payload(messages, mode)
        elif trig.fired:
            mode = "review"
            system_prompt = build_review_prompt(trig)
            messages = pack_review(system_prompt, rolling, user_message)
            payload = self._payload(messages, mode)
        else:
            mode = "socratic"
            messages = pack_socratic(SOCRATIC_PROMPT, rolling,
                                     recent_for_pack, user_message)
            payload = self._payload(messages, mode)

        # 6. If the next turn's packing would overflow, eagerly schedule
        #    a rolling-summary upgrade with the oldest popped messages.
        self._maybe_schedule_summary(rolling)

        return {"payload": payload, "mode": mode, "trigger": trig}

    def finish_turn(self, mode: str, trig: TriggerResult,
                    assistant_reply: str) -> None:
        self.history.append("assistant", assistant_reply, mode=mode)

        if mode == "review":
            # Only persist as a weak_point if we have a real concept name.
            # Empty concept_name happens when extraction couldn't find a
            # legitimate concept (e.g., "what is the answer?") — recording
            # it would just pollute the weak_points list.
            if trig.concept_name:
                self.profile_store.record_weak_point(
                    concept=trig.concept_name,
                    trigger_reason=trig.reason,
                    phrase=trig.user_phrase,
                )
                self.profile_store.mark_reviewed(trig.concept_name)

            if trig.reason == "idk_loop":
                self.consecutive_idk = 0
            if trig.reason == "prereq_gap":
                self.consecutive_wrong = 0
                if trig.concept_name:
                    self.reviewed_prereqs.add(trig.concept_name)
            if trig.reason == "concept_question" and trig.concept_name:
                self.reviewed_prereqs.add(trig.concept_name)

        # Update the rule-based rolling summary immediately so the *next*
        # turn always sees fresh context, even if the AI upgrader is busy.
        eb = self.profile_store.eb_dir
        if eb is not None:
            current = read_rolling(eb)
            rule = rule_update_rolling(current, [], self.profile_store.profile)
            if rule and rule != current:
                write_rolling(eb, rule)

            # Write a rule-based DRAFT today-session entry so that even an
            # ungraceful unplug leaves SOME summary on disk. AI summarizer
            # will overwrite this on graceful end_session. We use in-memory
            # recent_cache (not on-disk daily log) so the draft is current
            # even within the first few unflushed turns.
            try:
                msgs = self.history.recent_messages()
                if msgs:
                    draft = make_rule_session_entry(
                        msgs,
                        self.profile_store.stats_snapshot(),
                        self.profile_store.current_topic_label(),
                        ai_upgraded=False,
                    )
                    upsert_today_session(eb, draft)
            except Exception:
                # Never fail a chat turn over a summary write.
                pass

    def rollback_turn(self) -> None:
        # Remove the just-appended user message on model failure.
        # HistoryStore doesn't expose a pop, so we leave it — losing one
        # message in failure cases is acceptable.
        pass

    # ---- internal helpers --------------------------------------------------

    def _payload(self, messages: list[dict], mode: str) -> dict:
        if mode == "review":
            reserve = RESERVE_REVIEW
        elif mode == "recall":
            reserve = RESERVE_RECALL
        else:
            reserve = RESERVE_SOCRATIC
        return {
            "model": "gemma-4-e2b",
            "messages": messages,
            "temperature": 0.7 if mode == "socratic" else 0.6,
            "max_tokens": reserve,
            "stream": False,
            "chat_template_kwargs": {
                "enable_thinking": (mode == "review"),
            },
        }

    def _maybe_schedule_summary(self, current_rolling: str) -> None:
        """If history is filling up, pop a batch and queue AI upgrade."""
        if self.summarizer is None:
            return
        msgs = self.history.recent_messages()
        if len(msgs) < 16:    # leave headroom before recent.jsonl cap of 20
            return
        popped = self.history.pop_oldest_for_summary(POP_BATCH_ON_OVERFLOW)
        if popped:
            self.summarizer.enqueue_rolling_upgrade(popped)

    def _read_today_messages(self, eb_dir: Path) -> list[dict]:
        from datetime import datetime as _dt
        f = eb_dir / "history" / f"{_dt.now().date().isoformat()}.jsonl"
        if not f.exists():
            return []
        out = []
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    out.append({"role": d.get("role", "user"),
                                "content": d.get("content", "")})
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass
        return out
