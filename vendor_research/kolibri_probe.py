#!/usr/bin/env python3
"""STANDALONE Kolibri verification probe — does NOT touch the main program.

Goal: prove the pipeline is feasible, end to end, against a real Kolibri home:
  1. open the channel DB
  2. walk the topic tree (so we can map it to course nodes later)
  3. resolve each exercise's .perseus file path by checksum
  4. unzip the .perseus and parse the Perseus item JSON
  5. extract stem (question markdown) + the CORRECT ANSWER

Nothing here imports controller/ or writes into courses/. It only reads.
Run:  python3 vendor_research/kolibri_probe.py [KOLIBRI_HOME] [--subtree Math]
Default KOLIBRI_HOME = ~/KolibriContent
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sqlite3
import zipfile
from pathlib import Path

DEFAULT_HOME = Path.home() / "KolibriContent"


# --------------------------------------------------------------------------- DB
def find_channel_db(home: Path) -> Path:
    dbs = sorted((home / "content" / "databases").glob("*.sqlite3"))
    if not dbs:
        raise SystemExit(f"No channel DB under {home}/content/databases")
    return dbs[0]


def channel_meta(con: sqlite3.Connection) -> dict:
    row = con.execute(
        "SELECT name, version, root_id FROM content_channelmetadata LIMIT 1"
    ).fetchone()
    return {"name": row[0], "version": row[1], "root_id": row[2]}


def storage_path(home: Path, checksum: str, ext: str) -> Path:
    """Kolibri stores files at content/storage/<c0>/<c1>/<checksum>.<ext>."""
    return home / "content" / "storage" / checksum[0] / checksum[1] / f"{checksum}.{ext}"


def subtree_exercises(con: sqlite3.Connection, subtree_title: str | None):
    """Yield exercise nodes (optionally only under a topic whose title matches)."""
    lft = rght = None
    if subtree_title:
        r = con.execute(
            "SELECT lft, rght, tree_id FROM content_contentnode "
            "WHERE kind='topic' AND title=? ORDER BY level LIMIT 1",
            (subtree_title,),
        ).fetchone()
        if r:
            lft, rght, _tree = r
    q = ("SELECT n.id, n.title, f.local_file_id "
         "FROM content_contentnode n "
         "JOIN content_file f ON f.contentnode_id = n.id "
         "WHERE n.kind='exercise' AND f.preset='exercise' AND f.extension='perseus'")
    args: list = []
    if lft is not None:
        q += " AND n.lft >= ? AND n.rght <= ?"
        args += [lft, rght]
    q += " ORDER BY n.lft"
    for nid, title, checksum in con.execute(q, args):
        yield {"id": nid, "title": title, "checksum": checksum}


def assessment_ids(con: sqlite3.Connection, node_id: str) -> list[str]:
    r = con.execute(
        "SELECT assessment_item_ids FROM content_assessmentmetadata WHERE contentnode_id=?",
        (node_id,),
    ).fetchone()
    return json.loads(r[0]) if r and r[0] else []


# --------------------------------------------------------------------- Perseus
def read_perseus_items(perseus_path: Path) -> dict[str, dict]:
    """A .perseus is a zip. Return {item_id_or_filename: item_json}.

    Layout is validated against the first REAL file we see (see main()).
    We accept any *.json inside the zip and key it by its stem.
    """
    items: dict[str, dict] = {}
    with zipfile.ZipFile(perseus_path) as z:
        for name in z.namelist():
            if not name.endswith(".json"):
                continue
            try:
                data = json.loads(z.read(name).decode("utf-8"))
            except Exception:
                continue
            items[Path(name).stem] = data
    return items


def _hint_widget_answers(h: dict) -> list:
    """Some hints embed the answer inside their own widgets; surface them."""
    vals = []
    for w in (h.get("widgets") or {}).values():
        opts = w.get("options", {}) or {}
        for a in opts.get("answers") or []:
            if a.get("status", "correct") == "correct":
                vals.append(a.get("value"))
    return vals


def extract_item(item: dict) -> dict:
    """Pull everything the AI needs from one Perseus item:
        stem, answer(s), and the STEP-BY-STEP worked solution (hints).

    The `hints` array is the official step-by-step explanation — each hint is
    typically one step of the solution, the last revealing the answer. This is
    exactly what lets the AI judge which step a student missed without guessing.
    """
    q = item.get("question", {})
    widgets = q.get("widgets", {}) or {}
    out: dict = {"stem": q.get("content", ""), "widgets": [], "hints": []}

    for wname, w in widgets.items():
        wtype = w.get("type", "")
        opts = w.get("options", {}) or {}
        entry: dict = {"name": wname, "type": wtype}
        if wtype in ("numeric-input", "input-number"):
            answers = opts.get("answers") or []
            entry["answer"] = [a.get("value") for a in answers
                               if a.get("status", "correct") == "correct"]
        elif wtype == "radio":
            choices = opts.get("choices") or []
            entry["choices"] = [c.get("content") for c in choices]
            entry["answer"] = [c.get("content") for c in choices if c.get("correct")]
        elif wtype == "expression":
            forms = opts.get("answerForms") or []
            entry["answer"] = [f.get("value") for f in forms
                               if f.get("considered", "correct") == "correct"]
        out["widgets"].append(entry)

    # Step-by-step worked solution. Each hint = one step (markdown).
    for h in item.get("hints") or []:
        out["hints"].append({
            "text": (h.get("content") or "").strip(),
            "answers_in_step": _hint_widget_answers(h),
        })
    return out


# ------------------------------------------------------------------------ main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("home", nargs="?", default=str(DEFAULT_HOME))
    ap.add_argument("--subtree", default=None, help="only under this topic title")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--dump-first", action="store_true",
                    help="print raw JSON of the first real perseus item found")
    args = ap.parse_args()

    home = Path(args.home).expanduser()
    db = find_channel_db(home)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)

    meta = channel_meta(con)
    print(f"channel: {meta['name']} v{meta['version']}  db={db.name}")

    storage_root = home / "content" / "storage"
    have_files = storage_root.exists()
    print(f"storage/ present: {have_files}  ({storage_root})")
    print(f"subtree filter: {args.subtree or '(whole channel)'}\n")

    total = with_file = parsed_ok = answers_found = with_steps = 0
    widget_tally: dict[str, int] = {}
    dumped = False

    for ex in subtree_exercises(con, args.subtree):
        total += 1
        p = storage_path(home, ex["checksum"], "perseus")
        n_items = len(assessment_ids(con, ex["id"]))
        if not p.exists():
            if total <= args.limit:
                print(f"· {ex['title'][:50]:50s} items={n_items} file=MISSING")
            continue
        with_file += 1
        try:
            items = read_perseus_items(p)
            parsed_ok += 1
        except Exception as e:
            print(f"! {ex['title'][:50]:50s} parse-fail: {e}")
            continue

        if args.dump_first and not dumped and items:
            first = next(iter(items.values()))
            print("\n===== RAW FIRST PERSEUS ITEM =====")
            print(json.dumps(first, indent=2, ensure_ascii=False)[:3000])
            print("===== END =====\n")
            dumped = True

        for iid, it in items.items():
            info = extract_item(it)
            for w in info["widgets"]:
                widget_tally[w["type"]] = widget_tally.get(w["type"], 0) + 1
                if w.get("answer"):
                    answers_found += 1
            if info["hints"]:
                with_steps += 1
            if with_file <= args.limit:
                stem = (info["stem"] or "").replace("\n", " ")[:46]
                ans = [w.get("answer") for w in info["widgets"] if w.get("answer")]
                print(f"✓ {ex['title'][:30]:30s} | {stem:46s} | ans={ans} "
                      f"| steps={len(info['hints'])}")
                # Show the actual worked steps for the very first item.
                if with_file == 1:
                    for i, h in enumerate(info["hints"], 1):
                        t = h["text"].replace("\n", " ")[:90]
                        print(f"      step {i}: {t}")

    print("\n---------------- SUMMARY ----------------")
    print(f"exercises seen:        {total}")
    print(f"  with perseus on disk:{with_file}")
    print(f"  parsed ok:           {parsed_ok}")
    print(f"answers extracted:     {answers_found}")
    print(f"items with step-by-step hints: {with_steps}")
    print(f"widget types:          {dict(sorted(widget_tally.items(), key=lambda kv:-kv[1]))}")


if __name__ == "__main__":
    main()
