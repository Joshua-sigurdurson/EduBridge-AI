"""Kolibri channel abstraction — navigate the tree, resolve content files.

Supports the ricecooker export layout (manifest.json + files/<a>/<b>/<md5>.ext),
which is what the downloaded Khan/IM grade-6 channel uses. A channel-DB
(.sqlite3) backend can be added later behind the same interface.

Everything here is granularity-agnostic: give it ANY node id (unit, lesson,
or a single exercise) and it returns the exercises under it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator, Optional


class Channel:
    def __init__(self, root: Path):
        self.root = Path(root)
        man_path = self.root / "manifest.json"
        if not man_path.exists():
            raise FileNotFoundError(f"no manifest.json under {self.root}")
        man = json.loads(man_path.read_text())
        self.name: str = man.get("channel") or self.root.name
        self.items: list[dict] = man["items"]
        self._by_id = {i["id"]: i for i in self.items}
        self._kids: dict[Optional[str], list[dict]] = {}
        for i in self.items:
            self._kids.setdefault(i.get("parent_id"), []).append(i)
        for v in self._kids.values():
            v.sort(key=lambda x: x.get("lft", 0))

    # -- tree -----------------------------------------------------------------
    def node(self, node_id: str) -> Optional[dict]:
        return self._by_id.get(node_id)

    def roots(self) -> list[dict]:
        return [i for i in self.items if i.get("parent_id") not in self._by_id]

    def children(self, node_id: str) -> list[dict]:
        return self._kids.get(node_id, [])

    def descendants(self, node_id: str) -> Iterator[dict]:
        for c in self._kids.get(node_id, []):
            yield c
            yield from self.descendants(c["id"])

    def exercises_under(self, node_id: str) -> list[dict]:
        """All exercise nodes under node_id (inclusive if it IS an exercise)."""
        start = self._by_id.get(node_id)
        if start is None:
            return []
        if start.get("kind") == "exercise":
            return [start] if start.get("extension") == "perseus" else []
        return [d for d in self.descendants(node_id)
                if d.get("kind") == "exercise" and d.get("extension") == "perseus"]

    def lesson_of(self, node_id: str) -> Optional[dict]:
        """Nearest topic ancestor (the 'lesson')."""
        n = self._by_id.get(node_id)
        while n is not None:
            p = self._by_id.get(n.get("parent_id"))
            if p is None:
                return None
            if p.get("kind") == "topic":
                return p
            n = p
        return None

    # -- files ----------------------------------------------------------------
    def file_path(self, checksum: str, ext: str) -> Path:
        return self.root / "files" / checksum[0] / checksum[1] / f"{checksum}.{ext}"

    def perseus_path(self, exercise: dict) -> Optional[Path]:
        cs, ext = exercise.get("checksum"), exercise.get("extension")
        if not cs or ext != "perseus":
            return None
        p = self.file_path(cs, "perseus")
        return p if p.exists() else None

    # -- videos ---------------------------------------------------------------
    def videos_under(self, node_id: str) -> list[dict]:
        """All video nodes under node_id (inclusive if it IS a video)."""
        start = self._by_id.get(node_id)
        if start is None:
            return []
        if start.get("kind") == "video":
            return [start]
        return [d for d in self.descendants(node_id) if d.get("kind") == "video"]

    def video_path(self, video: dict) -> Optional[Path]:
        cs = video.get("checksum")
        ext = video.get("extension") or "mp4"
        if not cs:
            return None
        p = self.file_path(cs, ext)
        return p if p.exists() else None

    def lessons_under(self, node_id: str) -> list[dict]:
        """Direct topic children of a unit — the 'lessons' (knowledge points)."""
        return [c for c in self.children(node_id) if c.get("kind") == "topic"]
