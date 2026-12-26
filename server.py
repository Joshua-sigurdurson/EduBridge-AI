"""EduBridge Flask backend (thin HTTP layer)."""

from __future__ import annotations

import atexit
import os
import re
import signal
import threading
import time
from pathlib import Path

import requests
from flask import Flask, jsonify, request, send_file, send_from_directory

from controller.controller import TutorController
from controller.engine import analyze_attempt
from controller.lite import compact_chat, rule_key, select_hint
from ingest.graphie import overlay_labels
from ingest.importer import import_node
from ingest.kolibri import Channel
from controller.history import IDLE_FLUSH_SECONDS
from controller.profile import ProfileStore
from controller.summary import (
    BackgroundSummarizer, SESSION_IDLE_TIMEOUT, read_sessions,
)

WEB_DIR = Path(__file__).parent / "web"
LLAMA_URL = os.environ.get("LLAMA_URL", "http://127.0.0.1:8080")
LITE = os.environ.get("EDUBRIDGE_LITE") == "1"
GUIDED = LITE and os.environ.get("EDUBRIDGE_CHAT") != "1"
LLAMA_TIMEOUT = 45 if LITE else 180

app = Flask(__name__, static_folder=None)
profile_store = ProfileStore()
summarizer = None if LITE else BackgroundSummarizer(
    LLAMA_URL,
    get_eb_dir=lambda: profile_store.eb_dir,
    get_profile=lambda: profile_store.profile,
)
tutor = TutorController(profile_store=profile_store, summarizer=summarizer)

# ---------- session lifecycle watchdog ----------

_last_request_at = time.time()
_session_ended = False
_prev_usb_state: str | None = None


def _watchdog():
    """Background loop: polls USB, flushes idle history, ends idle sessions."""
    global _last_request_at, _session_ended, _prev_usb_state
    while True:
        time.sleep(2)
        try:
            # CRUCIAL: snapshot the current eb_dir BEFORE refresh() mutates it.
            # If the USB was just unplugged, refresh() will null _eb_dir; we
            # need the old value to still flush + summarize.
            eb_before = profile_store.eb_dir

            status = profile_store.refresh()

            # USB pull detection ─────────────────────────────────────────
            if (_prev_usb_state == "ready"
                    and status.state in {"removed", "guest", "blank_usb_present"}):
                try:
                    tutor.end_session(eb_dir_override=eb_before)
                except Exception:
                    pass
                _session_ended = True

            # USB swap / re-plug / fresh init detection ──────────────────
            # If the eb_dir we now see is different (or newly non-None),
            # invalidate any in-memory state from the previous student.
            if (status.state == "ready"
                    and profile_store.eb_dir is not None
                    and profile_store.eb_dir != eb_before):
                try:
                    tutor.on_usb_changed()
                except Exception:
                    pass

            _prev_usb_state = status.state

            # Idle history flush ─────────────────────────────────────────
            try:
                tutor.history.flush_if_idle()
            except Exception:
                pass

            # Idle session-end (fires once per idle period; activity in
            # before_request resets _session_ended).
            if (not _session_ended
                    and status.state == "ready"
                    and time.time() - _last_request_at > SESSION_IDLE_TIMEOUT):
                try:
                    tutor.end_session()
                    _session_ended = True
                except Exception:
                    pass
        except Exception:
            pass


_watchdog_thread = threading.Thread(target=_watchdog, daemon=True, name="EBWatchdog")
_watchdog_thread.start()


def _on_shutdown(*_):
    try:
        tutor.end_session()
    except Exception:
        pass


atexit.register(_on_shutdown)
try:
    signal.signal(signal.SIGTERM, _on_shutdown)
except (ValueError, OSError):
    pass


# Only requests that represent real student interaction reset the idle
# timer. Pure polling/read endpoints would otherwise keep the session
# eternally "active" and defeat the 5-minute idle session-end.
ACTIVITY_PATHS = {
    "/api/chat",
    "/api/answer",
    "/api/usb_init",
    "/api/reset",
    "/api/end_session",
}


@app.before_request
def _touch_activity():
    global _last_request_at, _session_ended
    if request.path in ACTIVITY_PATHS:
        _last_request_at = time.time()
        if _session_ended and profile_store.eb_dir is not None:
            # Reactivate after idle.
            _session_ended = False


# --------------------------------------------------------------------------

SCRATCH_RE = re.compile(r"<scratch>.*?</scratch>", re.IGNORECASE | re.DOTALL)


def _student_visible_reply(raw_reply: str) -> str:
    """Remove model scratchpad content before storing or showing replies."""
    visible = SCRATCH_RE.sub("", raw_reply or "").strip()
    return visible or "Let's take this one small step at a time. What do you notice first?"

@app.route("/")
def index():
    # New "Calm confidence" framework (two worlds + Focus Room). The previous
    # UI is preserved at /old (and on disk as web/app.html.backup).
    return send_from_directory(WEB_DIR, "app-v2.html")


@app.route("/old")
def old_app():
    return send_from_directory(WEB_DIR, "app.html")


@app.route("/classic")
def classic():
    return send_from_directory(WEB_DIR, "learn.html")


@app.route("/web/<path:filename>")
def web_files(filename: str):
    return send_from_directory(WEB_DIR, filename)


@app.route("/api/chat", methods=["POST"])
def api_chat():
    data = request.get_json(silent=True) or {}
    user_message = (data.get("message") or "").strip()
    if not user_message:
        return jsonify({"error": "empty message"}), 400

    fallback = None
    if LITE:
        problem = _curriculum_index().get(data.get("problem_id"))
        if not problem:
            return jsonify({"error": "Open a practice problem first."}), 400
        if len(user_message.encode()) > 560:
            return jsonify({"error": "Please ask one shorter question at a time."}), 400
        if GUIDED or rule_key(data):
            reply, route = select_hint(problem, data, LLAMA_URL)
            return jsonify({"reply": reply, "mode": route})
        fallback, _ = select_hint(problem, data)
        user_message = problem["stem"] + "\n" + user_message
    turn = tutor.build_turn(user_message)
    payload = turn["payload"]
    mode = turn["mode"]
    trig = turn["trigger"]
    if LITE and mode != "recall":
        payload = compact_chat(user_message, fallback, tutor.history.recent_messages()[:-1])

    try:
        resp = requests.post(
            f"{LLAMA_URL}/v1/chat/completions",
            json=payload,
            timeout=LLAMA_TIMEOUT,
        )
        resp.raise_for_status()
    except requests.exceptions.RequestException as exc:
        tutor.rollback_turn()
        if fallback:
            return jsonify({"reply": fallback, "mode": "rule"})
        if isinstance(exc, requests.exceptions.ConnectionError):
            return jsonify({"error": f"Cannot reach llama-server at {LLAMA_URL}."}), 503
        return jsonify({"error": f"llama-server error: {exc}"}), 502

    body = None
    try:
        body = resp.json()
        raw_reply = body["choices"][0]["message"]["content"].strip()
        reply = _student_visible_reply(raw_reply)
        if LITE and (not raw_reply or body["choices"][0].get("finish_reason") == "length"):
            reply = fallback
    except (KeyError, IndexError, AttributeError, TypeError, ValueError):
        tutor.rollback_turn()
        if fallback:
            return jsonify({"reply": fallback, "mode": "rule"})
        return jsonify({"error": "Unexpected response from llama-server", "raw": body}), 502

    tutor.finish_turn(mode=mode, trig=trig, assistant_reply=reply)

    return jsonify({
        "reply": reply,
        "mode": mode,
        "trigger_reason": trig.reason if trig.fired else "",
        "concept": trig.concept_name if trig.fired else "",
    })


COURSES_DIR = Path(__file__).parent / "courses"
_CURRICULUM_INDEX: dict | None = None
_CURRICULUM_LOCK = threading.Lock()


def _curriculum_index() -> dict:
    """Lazy-load all lesson JSONs into a {problem_id: problem} index."""
    global _CURRICULUM_INDEX
    if _CURRICULUM_INDEX is None:
        with _CURRICULUM_LOCK:
            if _CURRICULUM_INDEX is None:   # double-checked under lock
                import json as _json
                idx = {}
                for f in COURSES_DIR.glob("g6-*.json"):
                    try:
                        data = _json.loads(f.read_text(encoding="utf-8"))
                    except Exception:
                        continue
                    for p in data.get("problems", []) + data.get("spaced_retrieval", []):
                        idx[p["id"]] = p
                _CURRICULUM_INDEX = idx
    return _CURRICULUM_INDEX


@app.route("/api/step", methods=["POST"])
def api_step():
    """Deterministic step-by-step analysis (no LLM).

    Body: {"problem_id": "...", "steps": ["8x=56", "x=56/8", ...]}
    Returns per-step validity, the stuck step, and the diagnosed knowledge
    point; records a weak_point into the student profile on error.
    """
    data = request.get_json(silent=True) or {}
    pid = (data.get("problem_id") or "").strip()
    steps = data.get("steps") or []
    problem = _curriculum_index().get(pid)
    if problem is None:
        return jsonify({"error": f"unknown problem_id {pid!r}"}), 404
    if not isinstance(steps, list):
        return jsonify({"error": "steps must be a list"}), 400

    result = analyze_attempt(problem, [str(s) for s in steps])

    # Serialize Fraction values to strings for JSON.
    for s in result["steps"]:
        s["value"] = None if s["value"] is None else str(s["value"])

    # Record the weak point + the mistake (best-effort; only if a profile loaded).
    diag = result.get("diagnosis")
    if diag is not None:
        try:
            tutor.profile_store.record_weak_point(
                concept=diag["kp"],
                trigger_reason="step_error",
                phrase=f"{pid}: {diag['bad_step']} ({diag['reason']})",
            )
            tutor.profile_store.record_mistake(
                problem=problem.get("stem", pid),
                student_answer=diag.get("bad_step", ""),
                concept=diag["kp"],
                label=diag.get("label", ""),
                step=diag.get("bad_step", ""),
            )
        except Exception:
            pass

    return jsonify(result)


@app.route("/api/course")
def api_course():
    """Serve the course manifest (ordered, unlockable nodes -> problem ids)."""
    import json as _json
    f = COURSES_DIR / "course-one-step-equations.json"
    try:
        course = _json.loads(f.read_text(encoding="utf-8"))
        course["lite"] = LITE
        if LITE:
            for node in course["nodes"]:
                for video in node.get("videos", []):
                    video["present"] = False
        return jsonify(course)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


COURSES_MAPS_DIR = Path(__file__).parent / "courses" / "maps"
# Default unit shown on the home/map screen: Expressions and equations (algebra).
DEFAULT_UNIT_ID = "5adf78f2ab115e7eb017bbd01ec966f7"


@app.route("/api/unit_course")
def api_unit_course():
    """Assemble a real unit's knowledge map into the {title, nodes:[...]} shape
    the home/map screen consumes.

    Each node is one lesson (knowledge point) carrying its videos and the real
    problem ids that belong to it (joined from the unit's problems file by
    lesson_kolibri_id). Unlike /api/course this is data-driven from imported
    content, not a hand-written sample.
    """
    import json as _json
    unit_id = (request.args.get("unit_id") or DEFAULT_UNIT_ID).strip()
    if "/" in unit_id or ".." in unit_id:
        return jsonify({"error": "bad unit_id"}), 400

    mapf = COURSES_MAPS_DIR / f"{unit_id}.json"
    if not mapf.exists():
        return jsonify({"error": "unit map not built — run tools.import_unit_map",
                        "unit_id": unit_id}), 404
    mp = _json.loads(mapf.read_text(encoding="utf-8"))

    # Real problem ids grouped by lesson (knowledge point).
    by_lesson: dict[str, list[str]] = {}
    probf = COURSES_DIR / "problems" / f"{unit_id}.json"
    if probf.exists():
        pdoc = _json.loads(probf.read_text(encoding="utf-8"))
        for p in pdoc.get("problems", []):
            by_lesson.setdefault(p.get("lesson_kolibri_id"), []).append(p["id"])

    nodes = []
    for L in mp.get("lessons", []):
        pids = by_lesson.get(L["lesson_id"], [])
        vids = L.get("videos", [])
        parts = []
        if vids:
            parts.append(f"{len(vids)} video" + ("s" if len(vids) != 1 else ""))
        if pids:
            parts.append(f"{len(pids)} problem" + ("s" if len(pids) != 1 else ""))
        nodes.append({
            "lesson_id": L["lesson_id"],
            "title": L["title"],
            "subtitle": " · ".join(parts) or "no content yet",
            "problem_ids": pids,
            "videos": [{"title": v.get("title"), "present": v.get("present"),
                        "checksum": v.get("checksum")} for v in vids],
        })

    return jsonify({
        "unit_id": unit_id,
        "title": mp.get("unit_title"),
        "subtitle": "Grade 6 · Illustrative Mathematics",
        "standard": "6.EE",
        "channel": mp.get("channel") or "khan_us_grade_6_math_im_aligned",
        "open_all": True,          # browse any knowledge point, no gating
        "nodes": nodes,
    })


CONTENT_KOLIBRI_DIR = Path(__file__).parent / "content" / "kolibri"


@app.route("/api/curriculum")
def api_curriculum():
    """Serve the curriculum 'shelf' (index.json), marking which units have
    already been imported (a problems file exists for them)."""
    import json as _json
    f = COURSES_DIR / "index.json"
    if not f.exists():
        return jsonify({"error": "no curriculum index"}), 404
    doc = _json.loads(f.read_text(encoding="utf-8"))
    pdir = COURSES_DIR / "problems"
    for u in doc.get("units", []):
        u["imported"] = (pdir / f"{u.get('kolibri_id')}.json").exists()
        for l in u.get("lessons", []):
            l["imported"] = u["imported"]
    return jsonify(doc)


@app.route("/api/unit_problems")
def api_unit_problems():
    """Serve a unit's imported problems (generated by /api/import_unit).
    Optional ?engine=stepcheck|ai and ?limit=N filter for the renderer."""
    import json as _json
    node_id = (request.args.get("node_id") or "").strip()
    if not node_id or "/" in node_id or ".." in node_id:
        return jsonify({"error": "bad node_id"}), 400
    f = COURSES_DIR / "problems" / f"{node_id}.json"
    if not f.exists():
        return jsonify({"error": "unit not imported yet", "imported": False}), 404
    doc = _json.loads(f.read_text(encoding="utf-8"))
    probs = doc.get("problems", [])
    engine = request.args.get("engine")
    if engine:
        probs = [p for p in probs if p.get("engine") == engine]
    try:
        limit = int(request.args.get("limit", "0"))
    except ValueError:
        limit = 0
    if limit > 0:
        probs = probs[:limit]
    return jsonify({"imported": True, "node_title": doc.get("node_title"),
                    "count": len(probs), "problems": probs})


@app.route("/api/perseus_image")
def api_perseus_image():
    """Serve a figure (SVG) out of a .perseus zip, by exercise checksum + image
    hash. Lets the UI show geometry figures without unpacking content to disk."""
    import io
    import zipfile
    from flask import Response
    channel = (request.args.get("channel") or "khan_us_grade_6_math_im_aligned").strip()
    ex = (request.args.get("ex") or "").strip()
    img = (request.args.get("img") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{20,}", ex) or not re.fullmatch(r"[0-9a-f]{20,}", img) \
            or "/" in channel or ".." in channel:
        return jsonify({"error": "bad params"}), 400
    perseus = CONTENT_KOLIBRI_DIR / channel / "files" / ex[0] / ex[1] / f"{ex}.perseus"
    if not perseus.exists():
        return jsonify({"error": "exercise not found"}), 404
    try:
        with zipfile.ZipFile(perseus) as z:
            data = z.read(f"images/{img}.svg")
            try:
                label_data = z.read(f"images/{img}-data.json")
            except KeyError:
                label_data = None
    except KeyError:
        return jsonify({"error": "image not found"}), 404
    # Graphie figures carry their labels (numbers/letters) in a sibling
    # -data.json; bake them into the otherwise-textless SVG so the figure
    # renders with its labels instead of as empty boxes.
    data = overlay_labels(data, label_data)
    return Response(data, mimetype="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.route("/api/video")
def api_video():
    """Stream a lesson video (mp4) by content checksum. Uses Flask's
    conditional/range support so the player can seek without downloading the
    whole file — important on the low-power offline station."""
    channel = (request.args.get("channel") or "khan_us_grade_6_math_im_aligned").strip()
    cs = (request.args.get("cs") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{20,}", cs) or "/" in channel or ".." in channel:
        return jsonify({"error": "bad params"}), 400
    path = CONTENT_KOLIBRI_DIR / channel / "files" / cs[0] / cs[1] / f"{cs}.mp4"
    if not path.exists():
        return jsonify({"error": "video not found"}), 404
    return send_file(path, mimetype="video/mp4", conditional=True,
                     max_age=86400)


@app.route("/explore")
def explore():
    return send_from_directory(WEB_DIR, "explore.html")


@app.route("/api/import_unit", methods=["POST"])
def api_import_unit():
    """Trigger B (in-app 'Import' button): parse any node (unit/lesson/
    exercise) from a downloaded Kolibri channel into the live curriculum.
    Trigger-agnostic core; a folder watcher could call the same import_node()."""
    data = request.get_json(silent=True) or {}
    node_id = (data.get("node_id") or "").strip()
    channel = (data.get("channel") or "").strip()
    if not node_id or not channel:
        return jsonify({"error": "node_id and channel required"}), 400
    channel_path = CONTENT_KOLIBRI_DIR / channel
    if ".." in channel or not channel_path.exists():
        return jsonify({"error": f"channel not found: {channel}"}), 404
    try:
        rep = import_node(channel_path, node_id, out_dir=str(COURSES_DIR / "problems"))
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500
    return jsonify(rep.as_dict())


@app.route("/api/problems")
def api_problems():
    """List available problems (id, type, stem, var, balance sides) for the UI."""
    items = []
    for p in _curriculum_index().values():
        vp = p.get("visual_params", {})
        items.append({
            "id": p["id"], "type": p.get("type"), "stem": p.get("stem"),
            "lesson_hint": p.get("hint", ""),
            "var": p.get("check", {}).get("var"),
            "left": vp.get("left"), "right": vp.get("right"),
        })
    return jsonify({"problems": items, "count": len(items)})


@app.route("/api/answer", methods=["POST"])
def api_answer():
    data = request.get_json(silent=True) or {}
    correct = bool(data.get("correct"))
    problem = (data.get("problem") or "").strip()
    student_answer = (data.get("student_answer") or "").strip()
    if correct:
        tutor.record_correct_answer(problem)
    else:
        tutor.record_wrong_answer(problem, student_answer)
    return jsonify({
        "ok": True,
        "consecutive_wrong": tutor.consecutive_wrong,
        "persistent": profile_store.is_persistent,
    })


@app.route("/api/usb_status")
def api_usb_status():
    status = profile_store.refresh()
    return jsonify({
        "state": status.state,
        "profile_dir": status.profile_dir,
        "student_id": status.student_id,
        "message": status.message,
    })


@app.route("/api/usb_init", methods=["POST"])
def api_usb_init():
    data = request.get_json(silent=True) or {}
    mount_root = (data.get("mount_root") or "").strip()
    student_id = (data.get("student_id") or "").strip()
    if not mount_root:
        return jsonify({"error": "mount_root required"}), 400
    try:
        status = profile_store.initialize(mount_root, student_id)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    # Fresh init = new profile context; clear all per-session in-memory state.
    tutor.reset()
    tutor.on_usb_changed()
    return jsonify({
        "ok": True,
        "state": status.state,
        "student_id": status.student_id,
        "profile_dir": status.profile_dir,
    })


@app.route("/api/profile")
def api_profile():
    p = profile_store.profile
    if p is None:
        return jsonify({"guest": True})
    order = {"open": 0, "under_review": 1, "resolved": 2}
    wps = sorted(p.get("weak_points", []),
                 key=lambda w: (order.get(w.get("status"), 9), w.get("last_seen", "")))
    return jsonify({
        "guest": False,
        "student_id": p.get("student_id"),
        "current_topic": p.get("current_topic"),
        "weak_points": wps,
        "recent_mistakes": list(reversed(p.get("recent_mistakes", []))),
        "feynman": p.get("feynman", {}),
        "stats": p.get("stats", {}),
    })


@app.route("/api/review")
def api_review():
    """Spaced-review queue: weak concepts due for re-practice now."""
    p = profile_store.profile
    if p is None:
        return jsonify({"guest": True, "due": []})
    due = profile_store.due_reviews()
    # attach a human label per concept from recent_mistakes when available
    lbl = {}
    for m in p.get("recent_mistakes", []):
        if m.get("concept") and m.get("label"):
            lbl[m["concept"]] = m["label"]
    for d in due:
        d["label"] = lbl.get(d["concept"], d["concept"])
    return jsonify({"guest": False, "due": due, "count": len(due)})


@app.route("/api/review_done", methods=["POST"])
def api_review_done():
    data = request.get_json(silent=True) or {}
    concept = (data.get("concept") or "").strip()
    correct = bool(data.get("correct", True))
    if not concept:
        return jsonify({"error": "concept required"}), 400
    profile_store.complete_review(concept, correct)
    return jsonify({"ok": True, "due_remaining": len(profile_store.due_reviews())})


def _course_nodes() -> list:
    """Load the one-step-equations course nodes (each carries its feynman points)."""
    import json as _json
    try:
        return _json.loads(
            (COURSES_DIR / "course-one-step-equations.json").read_text(encoding="utf-8")
        ).get("nodes", [])
    except Exception:
        return []


@app.route("/api/feynman", methods=["POST"])
def api_feynman():
    """Deterministic Feynman / teach-back check.

    The student types, in their own words, what they learned. We do NOT let an
    LLM grade it. Instead each lesson node carries a list of key ideas, each
    with accepted keywords; we check which ideas the explanation actually
    covers. The result tells the student exactly which points they nailed and
    which they left out — and feeds the lesson's mastery level.

    Body: {"node_id": "mult", "text": "you divide both sides..."}
    """
    data = request.get_json(silent=True) or {}
    node_id = (data.get("node_id") or "").strip()
    text = (data.get("text") or "").strip()
    node = next((n for n in _course_nodes() if n.get("id") == node_id), None)
    if node is None:
        return jsonify({"error": f"unknown node_id {node_id!r}"}), 404

    if len(text) < 10:
        return jsonify({"node_id": node_id, "verdict": "too_short",
                        "points": [], "covered": 0, "total": len(node.get("feynman", [])),
                        "coverage": 0.0})

    low = text.lower()
    points, covered_n = [], 0
    for pt in node.get("feynman", []):
        matched = next((k for k in pt.get("keywords", []) if k.lower() in low), None)
        ok = matched is not None
        covered_n += 1 if ok else 0
        points.append({"label": pt.get("label", ""), "covered": ok, "matched": matched})

    total = len(points)
    coverage = (covered_n / total) if total else 0.0
    verdict = ("complete" if total and covered_n == total
               else "partial" if coverage >= 0.5
               else "thin")

    # Persist the best explanation coverage for this node (best-effort, no-op in guest mode).
    try:
        profile_store.record_feynman(node_id, coverage, covered_n, total)
    except Exception:
        pass

    return jsonify({"node_id": node_id, "points": points, "covered": covered_n,
                    "total": total, "coverage": coverage, "verdict": verdict,
                    "word_count": len(text.split())})


@app.route("/api/sessions")
def api_sessions():
    eb = profile_store.eb_dir
    if eb is None:
        return jsonify({"guest": True, "sessions": []})
    sessions = read_sessions(eb)
    return jsonify({
        "guest": False,
        "sessions": list(reversed(sessions))[:50],
        "count": len(sessions),
    })


@app.route("/api/history")
def api_history():
    """Return the in-memory recent window for UI display."""
    return jsonify({
        "messages": tutor.history.recent_messages(),
    })


@app.route("/api/end_session", methods=["POST"])
def api_end_session():
    """Manual session-end trigger (e.g. student logs out)."""
    tutor.end_session()
    return jsonify({"ok": True})


@app.route("/api/reset", methods=["POST"])
def api_reset():
    tutor.reset()
    return jsonify({"ok": True})


@app.route("/api/state")
def api_state():
    return jsonify({
        "topic": tutor.topic.get("title"),
        "history_recent_len": len(tutor.history.recent_messages()),
        "consecutive_idk": tutor.consecutive_idk,
        "consecutive_wrong": tutor.consecutive_wrong,
        "reviewed_prereqs": sorted(tutor.reviewed_prereqs),
    })


@app.route("/api/health")
def api_health():
    if LITE and not LLAMA_URL:
        return jsonify({"llama_server": "disabled", "mode": "rules"})
    try:
        r = requests.get(f"{LLAMA_URL}/health", timeout=3)
        return jsonify({"llama_server": "ok" if r.ok else "error", "status": r.status_code})
    except requests.exceptions.RequestException as exc:
        return jsonify({"llama_server": "unreachable", "detail": str(exc)}), 503


# ---------- auto-import watcher (Trigger A) ----------
# Whatever the student downloads via Kolibri lands as .perseus files; this
# loop notices a unit whose files are present but not yet parsed and imports
# it automatically — no manual click. One unit per tick keeps it light on old
# hardware. The in-app Download button (Trigger B) shares the same core.

_import_lock = threading.Lock()


def _unit_files_present(ch: Channel, unit_id: str) -> bool:
    exs = ch.exercises_under(unit_id)
    return bool(exs) and any(ch.perseus_path(e) is not None for e in exs)


def _auto_import_tick() -> None:
    pdir = COURSES_DIR / "problems"
    if not CONTENT_KOLIBRI_DIR.exists():
        return
    for chan_dir in sorted(CONTENT_KOLIBRI_DIR.glob("*")):
        if not (chan_dir / "manifest.json").exists():
            continue
        try:
            ch = Channel(chan_dir)
            roots = ch.roots()
        except Exception:
            continue
        if not roots:
            continue
        for unit in ch.children(roots[0]["id"]):
            if unit.get("kind") != "topic":
                continue
            out = pdir / f"{unit['id']}.json"
            if out.exists() or not _unit_files_present(ch, unit["id"]):
                continue
            with _import_lock:
                if out.exists():
                    continue
                try:
                    import_node(chan_dir, unit["id"], out_dir=str(pdir))
                except Exception:
                    pass
                return                    # one unit per tick


def _auto_import_loop() -> None:
    while True:
        time.sleep(15)
        try:
            _auto_import_tick()
        except Exception:
            pass


if not LITE:
    threading.Thread(target=_auto_import_loop, daemon=True, name="EBAutoImport").start()


if __name__ == "__main__":
    # debug=False to avoid double-launching the watchdog thread on reloads.
    app.run(host="127.0.0.1", port=5050, debug=False)
