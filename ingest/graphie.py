"""Bake graphie figure labels into the bare SVG.

Khan/Perseus 'graphie' figures store the drawing (box/line paths) in a
<hash>.svg that contains NO text, and the labels (the numbers/letters drawn on
the figure) separately in <hash>-data.json as a JSONP payload:

    svgData<hash>({"range":[[xmin,xmax],[ymin,ymax]],
                   "labels":[{"content":"a","coordinates":[gx,gy],...}, ...]});

At runtime Khan's JS overlays those labels onto the SVG. We have no such JS in
the offline station, so the served SVG shows empty boxes. This module maps each
label's graphie coordinate to an SVG pixel position (using the data.json range
and the SVG's pixel size) and injects <text> elements, so the figure renders
with its labels — fully static, no client JS.
"""
from __future__ import annotations

import json
import re

_DIM_RE = re.compile(rb'<svg[^>]*?width="([\d.]+)"[^>]*?height="([\d.]+)"')


def _parse_jsonp(data_bytes: bytes) -> dict | None:
    """svgData<hash>( {...} ); -> the {...} object."""
    if not data_bytes:
        return None
    s = data_bytes.decode("utf-8", "replace")
    i, j = s.find("("), s.rfind(")")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(s[i + 1:j])
    except Exception:
        return None


def _label_to_text(content: str) -> str:
    """Best-effort LaTeX -> plain text for an SVG <text> node. Labels are
    mostly numbers and single letters; handle the few common commands."""
    t = content.strip()
    t = re.sub(r"\\d?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\1/\2", t)
    t = (t.replace("\\times", "×").replace("\\cdot", "·").replace("\\div", "÷")
          .replace("^\\circ", "°").replace("\\degree", "°")
          .replace("\\pi", "π").replace("\\,", " "))
    t = re.sub(r"\\[a-zA-Z]+", "", t)          # drop remaining commands
    t = t.replace("$", "").replace("{", "").replace("}", "").strip()
    return t


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def overlay_labels(svg_bytes: bytes, data_bytes: bytes | None) -> bytes:
    """Return the SVG with graphie labels injected. No-op (returns input) when
    the SVG already has text, there is no label data, or anything looks off."""
    if not svg_bytes or b"<text" in svg_bytes or b"<foreignObject" in svg_bytes:
        return svg_bytes
    d = _parse_jsonp(data_bytes) if data_bytes else None
    if not d:
        return svg_bytes
    labels = d.get("labels") or []
    rng = d.get("range") or []
    if not labels or len(rng) < 2:
        return svg_bytes
    dim = _DIM_RE.search(svg_bytes)
    if not dim:
        return svg_bytes
    W, H = float(dim.group(1)), float(dim.group(2))
    try:
        (xmin, xmax), (ymin, ymax) = rng[0], rng[1]
    except (ValueError, TypeError):
        return svg_bytes
    if xmax == xmin or ymax == ymin:
        return svg_bytes

    texts = []
    for lab in labels:
        content = str(lab.get("content", "")).strip()
        coords = lab.get("coordinates")
        if not content or not coords or len(coords) < 2:
            continue
        try:
            gx, gy = float(coords[0]), float(coords[1])
        except (ValueError, TypeError):
            continue
        px = (gx - xmin) / (xmax - xmin) * W
        py = H - (gy - ymin) / (ymax - ymin) * H      # graphie y is up; SVG y is down
        color = (lab.get("style") or {}).get("color") or "#000"
        txt = _xml_escape(_label_to_text(content))
        if not txt:
            continue
        texts.append(
            f'<text x="{px:.2f}" y="{py:.2f}" text-anchor="middle" '
            f'dominant-baseline="central" font-family="KaTeX_Main, '
            f'\'Times New Roman\', serif" font-size="16" fill="{color}">{txt}</text>'
        )
    if not texts:
        return svg_bytes
    idx = svg_bytes.rfind(b"</svg>")
    if idx < 0:
        return svg_bytes
    return svg_bytes[:idx] + "".join(texts).encode("utf-8") + svg_bytes[idx:]
