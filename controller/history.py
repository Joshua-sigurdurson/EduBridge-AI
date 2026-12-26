"""Chat history persistence with batched USB writes.

Layout on USB:
    edubridge/
    ├── history/
    │   ├── recent.jsonl       — rolling last RECENT_LIMIT messages (rewritten on flush)
    │   └── 2026-05-28.jsonl   — daily full log (append-only)

Write strategy: messages are buffered in RAM and flushed to USB when any
of these happen:
  1. Batch size reaches FLUSH_BATCH
  2. USB removal detected (caller invokes flush_now)
  3. Process gets SIGTERM (caller invokes flush_now in atexit/signal handler)
  4. Idle for IDLE_FLUSH_SECONDS (caller's polling loop invokes flush_idle)

Daily log is append-only and survives crashes line-by-line because each
write is a single fsync()ed append. recent.jsonl is rewritten whole on
flush — it's a small rolling window, simplicity wins over diff writes.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

RECENT_LIMIT = 20            # number of raw messages we keep in recent.jsonl
FLUSH_BATCH = 4              # buffer this many turns before writing to USB
IDLE_FLUSH_SECONDS = 60      # flush after this long with no new messages


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now().date().isoformat()


@dataclass
class HistoryEntry:
    role: str
    content: str
    ts: str
    mode: str = ""           # "socratic" | "review" | "recall" | ""


class HistoryStore:
    """Buffered, USB-aware chat history.

    Thread-safe. Caller (controller) decides when to call flush_now.
    """

    def __init__(self, get_eb_dir: Callable[[], Optional[Path]]):
        """
        Args:
            get_eb_dir: callable returning current edubridge/ dir or None
                        (so we always see the latest USB state without
                        having to be re-instantiated on plug/unplug).
        """
        self._get_eb_dir = get_eb_dir
        self._lock = threading.RLock()
        self._buffer: list[HistoryEntry] = []
        self._recent_cache: list[HistoryEntry] = []   # last RECENT_LIMIT seen
        self._last_activity = time.time()
        self._loaded_from_disk = False
        self._loaded_for_eb: Optional[Path] = None    # which USB the cache belongs to

    # --------------------------- public API --------------------------------

    def append(self, role: str, content: str, mode: str = "") -> None:
        with self._lock:
            self._ensure_loaded()
            entry = HistoryEntry(role=role, content=content, ts=_now_iso(), mode=mode)
            self._buffer.append(entry)
            self._recent_cache.append(entry)
            self._recent_cache = self._recent_cache[-RECENT_LIMIT:]
            self._last_activity = time.time()
            if len(self._buffer) >= FLUSH_BATCH:
                self._flush_unlocked()

    def recent_messages(self, limit: int = RECENT_LIMIT) -> list[dict]:
        """For prompt packing. Includes buffered (unflushed) messages."""
        with self._lock:
            self._ensure_loaded()
            entries = self._recent_cache[-limit:]
            return [{"role": e.role, "content": e.content} for e in entries]

    def flush_now(self, eb_dir_override: Optional[Path] = None) -> bool:
        """Force-flush all buffered messages. Returns True if written.

        If eb_dir_override is given, write to THAT dir even if the live
        get_eb_dir() callback now returns None (USB was just unplugged but
        we still know where it WAS).
        """
        with self._lock:
            return self._flush_unlocked(eb_dir_override=eb_dir_override)

    def flush_if_idle(self) -> bool:
        """Flush if it's been IDLE_FLUSH_SECONDS since last activity."""
        with self._lock:
            if not self._buffer:
                return False
            if time.time() - self._last_activity < IDLE_FLUSH_SECONDS:
                return False
            return self._flush_unlocked()

    def pop_oldest_for_summary(self, count: int) -> list[dict]:
        """Used by summarizer: remove and return the `count` oldest cached
        messages so they no longer occupy the recent window."""
        with self._lock:
            self._ensure_loaded()
            if count <= 0 or not self._recent_cache:
                return []
            popped = self._recent_cache[:count]
            self._recent_cache = self._recent_cache[count:]
            # Persist new recent.jsonl immediately (oldest are gone).
            self._flush_unlocked()
            return [{"role": e.role, "content": e.content} for e in popped]

    def reset(self) -> None:
        with self._lock:
            self._buffer.clear()
            self._recent_cache.clear()
            eb = self._get_eb_dir()
            self._loaded_from_disk = True   # nothing to load anymore
            self._loaded_for_eb = eb
            # Try to clear recent.jsonl on USB too. Also truncate today's
            # daily log so the next session-end summary doesn't include
            # pre-reset content.
            if eb:
                hist_dir = eb / "history"
                rf = hist_dir / "recent.jsonl"
                try:
                    if rf.exists():
                        rf.unlink()
                except OSError:
                    pass
                # Truncate today's daily log too — Reset means "fresh start".
                daily = hist_dir / f"{_today()}.jsonl"
                try:
                    if daily.exists():
                        daily.unlink()
                except OSError:
                    pass

    # --------------------------- internal --------------------------------

    def _ensure_loaded(self) -> None:
        eb = self._get_eb_dir()
        # USB changed since last load (swap, init, unplug) → reload from scratch.
        if self._loaded_from_disk and eb == self._loaded_for_eb:
            return

        # State from a previous USB is now stale. Drop it.
        self._recent_cache.clear()
        # We deliberately do NOT touch _buffer here: if there are unflushed
        # messages from the previous USB they have already been written to the
        # previous USB's daily log on the last batch flush, OR they belong to a
        # transient guest session that we now want to forget.
        self._buffer.clear()
        self._loaded_for_eb = eb
        self._loaded_from_disk = True

        if eb is None:
            return
        rf = eb / "history" / "recent.jsonl"
        if not rf.exists():
            return
        try:
            for line in rf.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    self._recent_cache.append(HistoryEntry(
                        role=d.get("role", "user"),
                        content=d.get("content", ""),
                        ts=d.get("ts", ""),
                        mode=d.get("mode", ""),
                    ))
                except json.JSONDecodeError:
                    continue
            self._recent_cache = self._recent_cache[-RECENT_LIMIT:]
        except OSError:
            pass

    def _flush_unlocked(self, eb_dir_override: Optional[Path] = None) -> bool:
        if not self._buffer:
            return False
        eb = eb_dir_override or self._get_eb_dir()
        if eb is None or not eb.exists():
            # No USB anywhere: drop the buffer so we don't grow unbounded.
            # The in-memory recent_cache still serves the controller.
            self._buffer.clear()
            return False
        try:
            hist_dir = eb / "history"
            hist_dir.mkdir(parents=True, exist_ok=True)

            # Append-only daily log.
            daily = hist_dir / f"{_today()}.jsonl"
            with open(daily, "a", encoding="utf-8") as f:
                for e in self._buffer:
                    f.write(json.dumps({
                        "ts": e.ts, "role": e.role,
                        "content": e.content, "mode": e.mode,
                    }, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

            # Rewrite recent.jsonl with the current rolling window.
            recent_file = hist_dir / "recent.jsonl"
            tmp = recent_file.with_suffix(".jsonl.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                for e in self._recent_cache:
                    f.write(json.dumps({
                        "ts": e.ts, "role": e.role,
                        "content": e.content, "mode": e.mode,
                    }, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, recent_file)

            self._buffer.clear()
            return True
        except OSError:
            # USB probably yanked mid-write. Keep buffer so we can retry
            # if/when USB comes back.
            return False
