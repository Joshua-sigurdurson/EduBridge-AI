"""USB-backed student profile storage.

Design rules:
- All student data lives on the USB stick. The computer must keep zero
  student data on its system disk.
- Writes are atomic (tmp + fsync + rename) so an unexpected USB removal
  cannot leave a half-written profile.
- A small backups/ folder on the USB itself protects against single-file
  corruption. No backup is written to the system disk.
- A dev-only override env var EDUBRIDGE_PROFILE_PATH can point at a
  regular folder so we can work without a real USB plugged in.

A "valid EduBridge USB" is any mount point with a directory named
'edubridge/' that contains a marker file '.edubridge_id'.
"""

from __future__ import annotations

import glob
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

MARKER = ".edubridge_id"
PROFILE_FILE = "profile.json"
BACKUPS_DIR = "backups"
CHAT_DIR = "chat_history"
KEEP_BACKUPS_DAYS = 7
MAX_RECENT_MISTAKES = 20
MAX_EVIDENCE_PER_WEAK_POINT = 10

# Leitner-style spaced review: a weak concept becomes "due" this many days after
# it was last seen/reviewed, growing as the student reinforces it. Index =
# reviewed_count. After enough successful reviews it resolves.
REVIEW_INTERVALS_DAYS = [0, 1, 3, 7, 16, 35]
REVIEWS_TO_RESOLVE = 4

# A safe anonymous student ID: lowercase letters/digits/underscore/hyphen,
# 2-32 chars. Rejects anything that looks like a real name or email.
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,31}$")


# ----------------------------- USB detection --------------------------------

def _candidate_roots() -> list[Path]:
    """Mount points to scan for an EduBridge USB."""
    system = platform.system()
    roots: list[Path] = []
    if system == "Darwin":
        roots += [Path(p) for p in glob.glob("/Volumes/*")]
    elif system == "Linux":
        user = os.environ.get("USER", "")
        if user:
            roots += [Path(p) for p in glob.glob(f"/media/{user}/*")]
        roots += [Path(p) for p in glob.glob("/media/*/*")]
        roots += [Path(p) for p in glob.glob("/mnt/*")]
    return [r for r in roots if r.is_dir()]


def detect_usb() -> Optional[Path]:
    """Return the edubridge/ directory on the first valid USB found.

    Honors EDUBRIDGE_PROFILE_PATH override for development.
    """
    override = os.environ.get("EDUBRIDGE_PROFILE_PATH")
    if override:
        p = Path(override).expanduser()
        return p if p.is_dir() else None

    for root in _candidate_roots():
        eb = root / "edubridge"
        if (eb / MARKER).exists():
            return eb

    # Also detect a blank USB (no marker) so caller can offer to initialize.
    return None


def find_blank_usb() -> Optional[Path]:
    """Return a mount point that looks like a writable, empty-ish USB ready to init."""
    if os.environ.get("EDUBRIDGE_PROFILE_PATH"):
        # Dev override path always counts as "ready" — caller will create dir.
        return Path(os.environ["EDUBRIDGE_PROFILE_PATH"]).expanduser().parent
    for root in _candidate_roots():
        eb = root / "edubridge"
        if eb.exists() and (eb / MARKER).exists():
            continue  # already initialized
        # Skip macOS system volumes
        name = root.name
        if name in {"Macintosh HD", "Recovery", "Preboot", "Update", "VM"}:
            continue
        if os.access(root, os.W_OK):
            return root
    return None


# ----------------------------- Atomic file IO -------------------------------

def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ----------------------------- Profile schema -------------------------------

def _blank_profile(student_id: str) -> dict:
    return {
        "schema_version": 1,
        "student_id": student_id,
        "created_at": _now(),
        "current_topic": "algebra_one_step_linear_equations",
        "weak_points": [],
        "recent_mistakes": [],
        "feynman": {},
        "stats": {
            "problems_attempted": 0,
            "problems_correct": 0,
            "review_triggers_total": 0,
        },
    }


def validate_student_id(sid: str) -> Optional[str]:
    """Return None if valid, else an error message."""
    sid = (sid or "").strip().lower()
    if not ID_RE.match(sid):
        return ("ID must be 2-32 chars, lowercase letters, digits, underscore "
                "or hyphen. Use an anonymous label like 'student_a' or 'tutor1' "
                "— never your real name.")
    if "@" in sid or "." in sid:
        return "ID cannot contain '@' or '.' — use anonymous labels only."
    return None


# ----------------------------- Profile store --------------------------------

@dataclass
class UsbStatus:
    state: str                   # "ready" | "blank_usb_present" | "guest" | "removed"
    profile_dir: Optional[str] = None
    student_id: Optional[str] = None
    message: str = ""


class ProfileStore:
    """Thread-safe single-user profile manager."""

    def __init__(self):
        self._lock = threading.RLock()
        self._eb_dir: Optional[Path] = None    # /Volumes/X/edubridge
        self._profile: Optional[dict] = None
        self._last_known_ok: bool = False
        self.refresh()

    # ---------- detection lifecycle ----------

    def refresh(self) -> UsbStatus:
        """Re-scan for USB. Called on startup and by poll endpoint."""
        with self._lock:
            eb = detect_usb()
            if eb is not None:
                if eb != self._eb_dir or self._profile is None:
                    self._eb_dir = eb
                    self._load_from_disk()
                self._last_known_ok = True
                return UsbStatus(
                    state="ready",
                    profile_dir=str(self._eb_dir),
                    student_id=self._profile.get("student_id") if self._profile else None,
                    message=f"Profile loaded for {self._profile.get('student_id')}",
                )

            # No initialized USB found.
            if self._last_known_ok and self._eb_dir is not None:
                # We had one, now it's gone — explicit removal.
                self._eb_dir = None
                self._profile = None
                self._last_known_ok = False
                return UsbStatus(
                    state="removed",
                    message="USB removed. Plug it back in to keep saving progress.",
                )

            blank = find_blank_usb()
            if blank is not None:
                return UsbStatus(
                    state="blank_usb_present",
                    profile_dir=str(blank),
                    message="Blank USB detected. Initialize it as your EduBridge USB?",
                )

            return UsbStatus(
                state="guest",
                message="No USB inserted. Running in Guest mode — progress will NOT be saved.",
            )

    # ---------- initialize a blank USB ----------

    def initialize(self, mount_root: str, student_id: str,
                   force: bool = False) -> UsbStatus:
        err = validate_student_id(student_id)
        if err:
            raise ValueError(err)

        student_id = student_id.strip().lower()
        root = Path(mount_root).expanduser()

        # Dev override: EDUBRIDGE_PROFILE_PATH points directly at the eb dir.
        if os.environ.get("EDUBRIDGE_PROFILE_PATH"):
            eb = Path(os.environ["EDUBRIDGE_PROFILE_PATH"]).expanduser()
        else:
            eb = root / "edubridge"

        # SAFETY: refuse to overwrite an already-initialized USB unless
        # the caller explicitly passes force=True. Without this, a race or
        # UI bug could blow away an existing student's profile.
        if (eb / MARKER).exists() and not force:
            try:
                existing = json.loads((eb / MARKER).read_text())
                existing_id = existing.get("student_id", "(unknown)")
            except Exception:
                existing_id = "(unknown)"
            raise ValueError(
                f"This USB is already initialized for student '{existing_id}'. "
                "Refusing to overwrite. Use a blank USB, or wipe this one manually first."
            )

        # SAFETY: in PRODUCTION (no env override), verify the USB mount
        # point still exists. This catches the race where the user clicked
        # Initialize after the USB was unplugged — without this check we'd
        # silently create a folder on the system disk.
        if not os.environ.get("EDUBRIDGE_PROFILE_PATH"):
            if not eb.parent.exists():
                raise ValueError(
                    "USB no longer detected at " + str(eb.parent) +
                    ". Plug it back in and try again."
                )

        eb.mkdir(parents=True, exist_ok=True)
        (eb / CHAT_DIR).mkdir(exist_ok=True)
        (eb / BACKUPS_DIR).mkdir(exist_ok=True)

        # Marker file
        marker = eb / MARKER
        marker.write_text(json.dumps({
            "edubridge_usb": True,
            "schema_version": 1,
            "initialized_at": _now(),
            "student_id": student_id,
        }, indent=2), encoding="utf-8")

        # Blank profile
        profile = _blank_profile(student_id)
        _atomic_write_json(eb / PROFILE_FILE, profile)

        with self._lock:
            self._eb_dir = eb
            self._profile = profile
            self._last_known_ok = True

        return UsbStatus(
            state="ready",
            profile_dir=str(eb),
            student_id=student_id,
            message=f"Initialized USB for {student_id}.",
        )

    # ---------- load / save ----------

    def _load_from_disk(self) -> None:
        assert self._eb_dir is not None
        f = self._eb_dir / PROFILE_FILE
        if not f.exists():
            # USB has marker but no profile — recreate blank with id from marker.
            try:
                marker = json.loads((self._eb_dir / MARKER).read_text())
                sid = marker.get("student_id", "student_a")
            except Exception:
                sid = "student_a"
            self._profile = _blank_profile(sid)
            _atomic_write_json(f, self._profile)
            return
        try:
            self._profile = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            # Corrupted — try latest backup.
            backups = sorted((self._eb_dir / BACKUPS_DIR).glob("profile-*.json"), reverse=True)
            for b in backups:
                try:
                    self._profile = json.loads(b.read_text(encoding="utf-8"))
                    _atomic_write_json(f, self._profile)
                    return
                except json.JSONDecodeError:
                    continue
            # All bad — start fresh, preserve marker's id.
            try:
                sid = json.loads((self._eb_dir / MARKER).read_text())["student_id"]
            except Exception:
                sid = "student_a"
            self._profile = _blank_profile(sid)
            _atomic_write_json(f, self._profile)

    def _save(self) -> bool:
        """Persist profile to USB. Returns False silently if USB is gone."""
        if self._eb_dir is None or self._profile is None:
            return False
        f = self._eb_dir / PROFILE_FILE
        try:
            _atomic_write_json(f, self._profile)
            self._rotate_backups()
            return True
        except OSError:
            # USB likely yanked. Mark as removed; next refresh() will confirm.
            self._last_known_ok = False
            return False

    def _rotate_backups(self) -> None:
        if self._eb_dir is None:
            return
        backups_dir = self._eb_dir / BACKUPS_DIR
        backups_dir.mkdir(exist_ok=True)
        today = datetime.now().date().isoformat()
        target = backups_dir / f"profile-{today}.json"
        if not target.exists():
            try:
                shutil.copy2(self._eb_dir / PROFILE_FILE, target)
            except OSError:
                return
        # Prune old backups beyond KEEP_BACKUPS_DAYS days.
        cutoff = datetime.now() - timedelta(days=KEEP_BACKUPS_DAYS)
        for b in backups_dir.glob("profile-*.json"):
            try:
                dstr = b.stem.replace("profile-", "")
                if datetime.fromisoformat(dstr) < cutoff:
                    b.unlink()
            except (ValueError, OSError):
                pass

    # ---------- public state queries ----------

    @property
    def is_persistent(self) -> bool:
        with self._lock:
            return self._profile is not None and self._eb_dir is not None

    @property
    def profile(self) -> Optional[dict]:
        with self._lock:
            return self._profile

    @property
    def eb_dir(self) -> Optional[Path]:
        with self._lock:
            return self._eb_dir

    def stats_snapshot(self) -> dict:
        with self._lock:
            if self._profile is None:
                return {}
            return dict(self._profile.get("stats", {}))

    def current_topic_label(self) -> str:
        with self._lock:
            if self._profile is None:
                return ""
            return self._profile.get("current_topic", "")

    # ---------- update operations (no-ops in guest mode) ----------

    def record_weak_point(self, concept: str, trigger_reason: str,
                          phrase: str = "") -> None:
        with self._lock:
            if self._profile is None:
                return
            self._profile["stats"]["review_triggers_total"] += 1
            wps = self._profile["weak_points"]
            existing = next((w for w in wps if w["concept"] == concept), None)
            ev = {"type": trigger_reason, "ts": _now()}
            if phrase:
                ev["phrase"] = phrase[:200]
            if existing is None:
                wps.append({
                    "concept": concept,
                    "first_seen": _now(),
                    "last_seen": _now(),
                    "evidence_count": 1,
                    "evidence": [ev],
                    "reviewed_count": 0,
                    "status": "open",
                })
            else:
                existing["last_seen"] = _now()
                existing["evidence_count"] += 1
                existing["evidence"].append(ev)
                existing["evidence"] = existing["evidence"][-MAX_EVIDENCE_PER_WEAK_POINT:]
                if existing["status"] == "resolved":
                    existing["status"] = "open"
            self._save()

    def mark_reviewed(self, concept: str) -> None:
        with self._lock:
            if self._profile is None:
                return
            w = next((w for w in self._profile["weak_points"]
                      if w["concept"] == concept), None)
            if w is not None:
                w["reviewed_count"] += 1
                w["status"] = "under_review"
                w["last_seen"] = _now()
                self._save()

    def record_mistake(self, problem: str, student_answer: str,
                       concept: str = "", label: str = "", step: str = "") -> None:
        with self._lock:
            if self._profile is None:
                return
            self._profile["stats"]["problems_attempted"] += 1
            entry = {
                "problem": problem,
                "student_answer": student_answer,
                "ts": _now(),
            }
            if concept:
                entry["concept"] = concept
            if label:
                entry["label"] = label[:200]
            if step:
                entry["step"] = step
            self._profile["recent_mistakes"].append(entry)
            self._profile["recent_mistakes"] = \
                self._profile["recent_mistakes"][-MAX_RECENT_MISTAKES:]
            self._save()

    def record_feynman(self, node_id: str, coverage: float,
                       covered_n: int, total: int) -> None:
        """Store the student's best teach-back coverage for a lesson node.

        Coverage is how many of the lesson's key ideas the student named in
        their own words. We keep the BEST attempt — explaining it once is the
        evidence that matters. This feeds the lesson's mastery level (you reach
        "Mastered" only by both DOING the problems and EXPLAINING the idea)."""
        with self._lock:
            if self._profile is None:
                return
            fm = self._profile.setdefault("feynman", {})
            prev = fm.get(node_id, {})
            if coverage >= prev.get("coverage", -1):
                fm[node_id] = {"coverage": coverage, "covered": covered_n,
                               "total": total, "ts": _now()}
                self._save()

    def record_correct(self, problem: str = "") -> None:
        with self._lock:
            if self._profile is None:
                return
            self._profile["stats"]["problems_attempted"] += 1
            self._profile["stats"]["problems_correct"] += 1
            # Promote weak points to "resolved" if not reinforced for a while.
            # MVP: simple — leave as-is, demote on new evidence only.
            self._save()

    # ---------- spaced review ----------

    def _due_at(self, w: dict) -> datetime:
        rc = min(w.get("reviewed_count", 0), len(REVIEW_INTERVALS_DAYS) - 1)
        anchor = w.get("last_seen") or w.get("first_seen") or _now()
        try:
            base = datetime.fromisoformat(anchor)
        except Exception:
            base = datetime.now()
        return base + timedelta(days=REVIEW_INTERVALS_DAYS[rc])

    def due_reviews(self) -> list:
        """Weak concepts due for spaced review now (open/under_review only)."""
        with self._lock:
            if self._profile is None:
                return []
            now = datetime.now()
            out = []
            for w in self._profile["weak_points"]:
                if w.get("status") == "resolved":
                    continue
                due_at = self._due_at(w)
                if now >= due_at:
                    out.append({
                        "concept": w["concept"],
                        "status": w.get("status", "open"),
                        "reviewed_count": w.get("reviewed_count", 0),
                        "evidence_count": w.get("evidence_count", 1),
                        "last_seen": w.get("last_seen"),
                        "overdue_days": (now - due_at).days,
                    })
            out.sort(key=lambda x: -x["overdue_days"])
            return out

    def complete_review(self, concept: str, correct: bool = True) -> None:
        """Advance a concept's spaced schedule after a review attempt."""
        with self._lock:
            if self._profile is None:
                return
            w = next((w for w in self._profile["weak_points"]
                      if w["concept"] == concept), None)
            if w is None:
                return
            w["last_seen"] = _now()
            if correct:
                w["reviewed_count"] = w.get("reviewed_count", 0) + 1
                w["status"] = ("resolved" if w["reviewed_count"] >= REVIEWS_TO_RESOLVE
                               else "under_review")
            else:
                w["reviewed_count"] = 0          # missed it again -> back to box 0
                w["status"] = "open"
            self._save()
