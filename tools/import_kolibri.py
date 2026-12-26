#!/usr/bin/env python3
"""CLI for the generic content importer (test / manual trigger).

  python3 tools/import_kolibri.py <channel_path> <node_id> [--out courses/problems]
  python3 tools/import_kolibri.py <channel_path> --list-units

Works at any granularity: pass a unit, lesson, or single-exercise node id.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from ingest.kolibri import Channel
from ingest.importer import import_node


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("channel")
    ap.add_argument("node_id", nargs="?")
    ap.add_argument("--out", default="courses/problems")
    ap.add_argument("--list-units", action="store_true")
    args = ap.parse_args()

    ch = Channel(Path(args.channel))
    if args.list_units or not args.node_id:
        root = ch.roots()[0]
        print(f"channel: {ch.name}")
        for u in ch.children(root["id"]):
            nex = len(ch.exercises_under(u["id"]))
            print(f"  {u['id']}  [{u.get('kind')}] {u.get('title','')[:44]:44s} ex={nex}")
        return

    rep = import_node(args.channel, args.node_id, args.out)
    print(f"node: {rep.node_title}  ({rep.node_id})")
    print(f"  exercises={rep.exercises} (missing files={rep.missing_files})")
    print(f"  items/problems={rep.problems}")
    print(f"  engine: stepcheck={rep.stepcheck}  ai={rep.ai}")
    print(f"  with visual (image/graph): {rep.with_visual}")
    print(f"  widget types: {dict(sorted(rep.widget_types.items(), key=lambda kv:-kv[1]))}")
    print(f"  -> {rep.out_file}")


if __name__ == "__main__":
    main()
