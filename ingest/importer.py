"""Public entry point: import_node().

Trigger-agnostic. Whatever decides WHEN to import (a Kolibri-folder watcher,
or an in-app "Import" button) just calls import_node() with a channel path
and a node id at ANY granularity (whole unit, one lesson, or a single
exercise). It parses every exercise underneath, writes one problems file,
and returns a report.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .kolibri import Channel
from .perseus import read_items
from .to_problem import build_problem


@dataclass
class ImportReport:
    node_id: str
    node_title: str
    channel: str
    exercises: int = 0
    items: int = 0
    problems: int = 0
    stepcheck: int = 0
    ai: int = 0
    with_visual: int = 0
    missing_files: int = 0
    widget_types: dict = field(default_factory=dict)
    out_file: Optional[str] = None

    def as_dict(self) -> dict:
        return self.__dict__


def import_node(channel_path, node_id: str,
                out_dir="courses/problems") -> ImportReport:
    """Parse all exercises under node_id into one problems JSON file."""
    ch = Channel(Path(channel_path))
    node = ch.node(node_id)
    rep = ImportReport(node_id=node_id,
                       node_title=(node or {}).get("title", "?"),
                       channel=ch.name)

    problems = []
    for ex in ch.exercises_under(node_id):
        rep.exercises += 1
        ppath = ch.perseus_path(ex)
        if ppath is None:
            rep.missing_files += 1
            continue
        lesson = ch.lesson_of(ex["id"])
        lesson_id = lesson["id"] if lesson else None
        ex_ctx = {"id": ex["id"], "kolibri_id": ex["id"], "title": ex.get("title"),
                  "checksum": ex.get("checksum")}
        for rec in read_items(ppath):
            rep.items += 1
            prob = build_problem(rec, ex_ctx, lesson_id, ch.name)
            problems.append(prob)
            rep.widget_types[prob["widget_type"]] = \
                rep.widget_types.get(prob["widget_type"], 0) + 1
            if prob["engine"] == "stepcheck":
                rep.stepcheck += 1
            else:
                rep.ai += 1
            if prob["has_visual"]:
                rep.with_visual += 1
    rep.problems = len(problems)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{node_id}.json"
    out_file.write_text(json.dumps({
        "node_id": node_id,
        "node_title": rep.node_title,
        "source": ch.name,
        "problems": problems,
    }, indent=2, ensure_ascii=False))
    rep.out_file = str(out_file)
    return rep
