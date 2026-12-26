#!/usr/bin/env python3
"""Build courses/index.json — the re-organized grade-6 curriculum, mirroring
the Khan/IM Kolibri channel 1:1 (units → lessons → exercises).

This is a PLANNING artifact: it captures the full 8-unit structure plus the
kolibri node ids + .perseus checksums needed for the parser to later fill in
real problems. It does NOT touch the running app (new file, app still reads
the old course files until you switch over).

Output schema (courses/index.json):
{
  units: [
    { id, order, title, kolibri_id, status,           # status: build_target|skeleton
      lessons: [
        { id, title, kolibri_id, engine,              # engine: stepcheck|ai
          exercises: [ {kolibri_id, title, checksum} ] }
      ] }
  ]
}
"""
from __future__ import annotations
import json
from pathlib import Path

CHANNEL = Path(__file__).parent.parent / "content/kolibri/khan_us_grade_6_math_im_aligned"
OUT = Path(__file__).parent.parent / "courses/index.json"

# Unit 6 is the build target (matches the deterministic step engine's scope).
BUILD_TARGET_UNIT = "Expressions and equations"

# Within a built unit, lessons whose title signals a single-variable equation
# that the deterministic engine can step-check. Everything else => "ai".
STEPCHECK_HINTS = ("equation", "balance", "solving equations", "truth")


def slug(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")[:40]


def main() -> None:
    man = json.loads((CHANNEL / "manifest.json").read_text())
    items = man["items"]
    by_id = {i["id"]: i for i in items}
    kids: dict = {}
    for i in items:
        kids.setdefault(i.get("parent_id"), []).append(i)
    for v in kids.values():
        v.sort(key=lambda x: x.get("lft", 0))

    root = next(i for i in items if i.get("parent_id") not in by_id)
    units_out = []

    for uorder, unit in enumerate(kids.get(root["id"], []), 1):
        is_target = unit["title"].strip() == BUILD_TARGET_UNIT
        lessons_out = []
        for lesson in kids.get(unit["id"], []):
            if lesson.get("kind") != "topic":
                continue
            exercises = [c for c in kids.get(lesson["id"], [])
                         if c.get("kind") == "exercise"]
            if not exercises:
                continue
            title_l = lesson["title"].lower()
            engine = ("stepcheck" if is_target
                      and any(h in title_l for h in STEPCHECK_HINTS) else "ai")
            lessons_out.append({
                "id": f"u{uorder}-{slug(lesson['title'])}",
                "title": lesson["title"],
                "kolibri_id": lesson["id"],
                "engine": engine,
                "exercises": [{
                    "kolibri_id": ex["id"],
                    "title": ex["title"],
                    "checksum": ex.get("checksum"),
                } for ex in exercises],
            })
        units_out.append({
            "id": f"u{uorder}",
            "order": uorder,
            "title": unit["title"],
            "kolibri_id": unit["id"],
            "status": "build_target" if is_target else "skeleton",
            "lessons": lessons_out,
        })

    doc = {
        "curriculum_id": "khan-g6-im",
        "title": man.get("channel") or "6th grade math (Illustrative Math-aligned)",
        "grade": 6,
        "standard_family": "6.* (CCSS) · Illustrative Mathematics sequence",
        "source": "Khan Academy / Illustrative Mathematics",
        "kolibri_channel": CHANNEL.name,
        "units": units_out,
    }
    OUT.write_text(json.dumps(doc, indent=2, ensure_ascii=False))

    # ---- report ----
    nl = sum(len(u["lessons"]) for u in units_out)
    nex = sum(len(l["exercises"]) for u in units_out for l in u["lessons"])
    nstep = sum(1 for u in units_out for l in u["lessons"] if l["engine"] == "stepcheck")
    print(f"wrote {OUT.relative_to(OUT.parent.parent)}")
    print(f"  units={len(units_out)}  lessons={nl}  exercises={nex}")
    print(f"  stepcheck-tagged lessons (Unit 6): {nstep}")
    print()
    for u in units_out:
        flag = "★ BUILD" if u["status"] == "build_target" else "  skel "
        print(f"{flag}  U{u['order']} {u['title'][:38]:38s} "
              f"lessons={len(u['lessons']):2d} "
              f"exercises={sum(len(l['exercises']) for l in u['lessons']):2d}")
    print("\nUnit 6 lessons & engine tags:")
    u6 = next(u for u in units_out if u["status"] == "build_target")
    for l in u6["lessons"]:
        mark = "⚙ stepcheck" if l["engine"] == "stepcheck" else "  ai"
        print(f"   {mark:12s} {l['title'][:46]:46s} ({len(l['exercises'])} ex)")


if __name__ == "__main__":
    main()
