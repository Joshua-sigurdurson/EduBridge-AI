"""CLI: build a unit's knowledge map (lessons -> videos + exercises).

Usage:
    python -m tools.import_unit_map <unit_id> [--channel NAME]

Default channel is the grade-6 Khan/IM-aligned one.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ingest.unit_map import build_unit_map

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content" / "kolibri"
DEFAULT_CHANNEL = "khan_us_grade_6_math_im_aligned"


def main() -> None:
    ap = argparse.ArgumentParser(description="Build a unit knowledge map.")
    ap.add_argument("unit_id", help="Kolibri node id of the unit (topic).")
    ap.add_argument("--channel", default=DEFAULT_CHANNEL)
    args = ap.parse_args()

    channel_path = CONTENT / args.channel
    rep = build_unit_map(
        channel_path,
        args.unit_id,
        problems_dir=str(ROOT / "courses" / "problems"),
        out_dir=str(ROOT / "courses" / "maps"),
    )
    print(json.dumps(rep.as_dict(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
