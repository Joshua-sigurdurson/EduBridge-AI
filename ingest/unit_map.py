"""Build a unit 'knowledge map' that ties each lesson to its videos and
exercises.

The exercise pipeline (importer.import_node) already parses every exercise
under a unit into courses/problems/<unit>.json. That file is flat (a bag of
problems) — it loses the lesson structure and ignores videos entirely.

This module produces the missing structural layer: an ordered list of
lessons (knowledge points), each carrying

  - its videos (title + a playable file reference, with presence checked), and
  - its exercises (linked back to the already-parsed problems by counting how
    many problems carry that exercise's kolibri id).

Nothing here re-parses Perseus; it reuses the existing problems file so the
two stay in sync. Output goes to courses/maps/<unit_id>.json.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .kolibri import Channel


def _video_entry(ch: Channel, v: dict) -> dict:
    path = ch.video_path(v)
    return {
        "id": v["id"],
        "title": v.get("title"),
        "checksum": v.get("checksum"),
        "ext": v.get("extension") or "mp4",
        "file_size": v.get("file_size"),
        "present": path is not None,
        # Relative to the channel root, so the app/server can resolve it
        # regardless of where the channel lives on disk or USB.
        "file_rel": (str(path.relative_to(ch.root)) if path is not None else None),
    }


@dataclass
class UnitMapReport:
    unit_id: str
    unit_title: str
    channel: str
    lessons: int = 0
    videos: int = 0
    videos_present: int = 0
    exercises: int = 0
    problems_linked: int = 0
    out_file: Optional[str] = None

    def as_dict(self) -> dict:
        return self.__dict__


def build_unit_map(channel_path, unit_id: str,
                   problems_dir="courses/problems",
                   out_dir="courses/maps") -> UnitMapReport:
    """Assemble the lesson->(videos, exercises) map for one unit."""
    ch = Channel(Path(channel_path))
    unit = ch.node(unit_id)
    if unit is None:
        raise ValueError(f"unknown node id {unit_id!r} in channel {ch.name!r}")

    rep = UnitMapReport(unit_id=unit_id,
                        unit_title=unit.get("title", "?"),
                        channel=ch.root.name)

    # Count already-parsed problems per (lesson_id, exercise_id) so the map
    # links to real, importable practice rather than re-parsing Perseus.
    prob_by_lesson: Counter = Counter()
    prob_by_exercise: Counter = Counter()
    pfile = Path(problems_dir) / f"{unit_id}.json"
    if pfile.exists():
        doc = json.loads(pfile.read_text(encoding="utf-8"))
        for p in doc.get("problems", []):
            prob_by_lesson[p.get("lesson_kolibri_id")] += 1
            prob_by_exercise[p.get("kolibri_exercise_id")] += 1

    lessons_out = []
    for order, lesson in enumerate(ch.lessons_under(unit_id), start=1):
        lid = lesson["id"]

        videos = [_video_entry(ch, v) for v in ch.videos_under(lid)]
        rep.videos += len(videos)
        rep.videos_present += sum(1 for v in videos if v["present"])

        exercises = []
        for ex in ch.exercises_under(lid):
            n = prob_by_exercise.get(ex["id"], 0)
            exercises.append({
                "kolibri_id": ex["id"],
                "title": ex.get("title"),
                "checksum": ex.get("checksum"),
                "problem_count": n,
            })
            rep.exercises += 1
            rep.problems_linked += n

        lessons_out.append({
            "lesson_id": lid,
            "title": lesson.get("title"),
            "order": order,
            "description": lesson.get("description") or "",
            "videos": videos,
            "exercises": exercises,
            "problem_count": prob_by_lesson.get(lid, 0),
        })

    rep.lessons = len(lessons_out)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{unit_id}.json"
    out_file.write_text(json.dumps({
        "unit_id": unit_id,
        "unit_title": rep.unit_title,
        "channel": rep.channel,
        "source": ch.name,
        "problems_file": (str(pfile) if pfile.exists() else None),
        "lessons": lessons_out,
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    rep.out_file = str(out_file)
    return rep
