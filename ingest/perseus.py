"""Parse a Perseus exercise (.perseus zip) into AI-readable item records.

A .perseus is a zip containing exercise.json (a container listing item ids)
plus one <item_id>.json per assessment item, plus images/. Each item is a
Khan/Perseus question: question.content (markdown+LaTeX with widget
placeholders), question.widgets (answers), and hints[] (step-by-step solution).

Two output channels per item:
  - FOR THE STUDENT: stem_render / choices keep image references so the UI can
    show the figure (served from the zip as SVG).
  - FOR THE AI: stem_plain (images stripped) + hints + figure_text (numbers
    pulled out of the figure's graphie -data.json) — all text the model reads.
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

# Perseus widget placeholder, e.g. [[☃ radio 1]]
_WIDGET_RE = re.compile(r"\[\[\s*☃\s*([a-z0-9\- ]+?)\s*\]\]", re.IGNORECASE)
# Markdown image: ![alt](url)   url may be web+graphie:..., http..., etc.
_IMG_MD_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")


def graphie_hash(url: str) -> str | None:
    """Pull the content hash out of a Perseus image url.
    web+graphie:${☣ LOCALPATH}/images/<hash>  ->  <hash>
    .../images/<hash>.png                      ->  <hash>"""
    if not url:
        return None
    m = re.search(r"/images/([0-9a-f]{20,})", url)
    if m:
        return m.group(1)
    m = re.search(r"([0-9a-f]{30,})", url)
    return m.group(1) if m else None


def _img_hashes(md: str) -> list[str]:
    out = []
    for _alt, url in _IMG_MD_RE.findall(md or ""):
        h = graphie_hash(url)
        if h:
            out.append(h)
    return out


def clean_text(md: str) -> str:
    """AI/plain text: drop images, turn input placeholders into a blank,
    drop other widget placeholders. Keep LaTeX ($...$)."""
    if not md:
        return ""
    s = _IMG_MD_RE.sub("", md)
    s = _WIDGET_RE.sub(lambda m: "____" if re.search(
        r"input|dropdown|expression", m.group(1), re.I) else "", s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def render_html(md: str, widgets: dict) -> str:
    """Student-facing: convert image refs to <img data-img="hash"> markers the
    UI resolves to the image endpoint. Resolve [[☃ image N]] widgets to their
    background image. Keep LaTeX for KaTeX. Input placeholders -> ____."""
    if not md:
        return ""
    s = _IMG_MD_RE.sub(
        lambda m: (lambda h: f'<img data-img="{h}" alt="{m.group(1)}">' if h else "")(
            graphie_hash(m.group(2))), md)

    def widget(m):
        raw = m.group(1)
        name = raw.lower()
        if "image" in name:
            w = widgets.get(raw) or widgets.get(name) or {}
            url = ((w.get("options") or {}).get("backgroundImage") or {}).get("url", "")
            h = graphie_hash(url)
            return f'<img data-img="{h}">' if h else ""
        if re.search(r"radio|dropdown|matcher|categorizer|sorter|orderer", name):
            # Leave an anchor so the UI can drop the rendered sub-question
            # (e.g. the choice list) exactly where it appears in the stem.
            return f'<span data-widget="{raw.strip()}"></span>'
        if re.search(r"input|expression", name):
            return "____"
        return ""
    s = _WIDGET_RE.sub(widget, s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _answer_for_widget(wtype: str, opts: dict) -> dict:
    if wtype in ("numeric-input", "input-number"):
        ans = [a.get("value") for a in (opts.get("answers") or [])
               if a.get("status", "correct") == "correct"]
        if not ans and "value" in opts:
            ans = [opts.get("value")]
        return {"answer": ans}
    if wtype in ("radio", "dropdown"):
        raw = opts.get("choices") or []
        choices = [{"text": clean_text(c.get("content", "")),
                    "img": (_img_hashes(c.get("content", "")) or [None])[0],
                    "correct": bool(c.get("correct"))} for c in raw]
        # answer = correct INDICES (image choices have no text to compare)
        return {"choices": choices,
                "answer": [i for i, c in enumerate(choices) if c["correct"]]}
    if wtype == "expression":
        return {"answer": [f.get("value") for f in (opts.get("answerForms") or [])
                           if f.get("considered", "correct") == "correct"]}
    if wtype == "matcher":
        return {"answer": {"left": opts.get("left"), "right": opts.get("right")}}
    if wtype in ("interactive-graph", "number-line", "plotter", "grapher"):
        return {"visual": True}
    return {}


def parse_item(data: dict) -> dict:
    q = data.get("question", {}) or {}
    content = q.get("content", "") or ""
    widgets = q.get("widgets", {}) or {}

    visual = False
    images = list(_img_hashes(content))

    def _placeholder_pos(name: str) -> int:
        """Where this widget's [[☃ name]] sits in the stem, for ordering the
        sub-questions the way the student reads them."""
        m = re.search(r"\[\[\s*☃\s*" + re.escape(name) + r"\s*\]\]", content)
        return m.start() if m else 1 << 30

    # Capture EVERY answer-bearing widget as a part (a sub-question), in stem
    # order. A single problem can carry several (e.g. a radio "write the
    # equation" + a numeric "find x"); keeping only one silently dropped the
    # other's choices/answer.
    parts = []
    for name in sorted(widgets.keys(), key=_placeholder_pos):
        w = widgets[name]
        wtype = w.get("type", "")
        opts = w.get("options", {}) or {}
        if wtype == "image":
            visual = True
            h = graphie_hash((opts.get("backgroundImage") or {}).get("url", ""))
            if h:
                images.append(h)
            continue
        if wtype == "definition":
            continue
        info = _answer_for_widget(wtype, opts)
        if info.get("visual"):
            visual = True
        if "answer" in info or "choices" in info:
            ch = info.get("choices")
            for c in (ch or []):
                if c.get("img"):
                    images.append(c["img"]); visual = True
            parts.append({"name": name, "type": wtype,
                          "answer": info.get("answer"), "choices": ch})

    primary = parts[0] if parts else None

    hints = [clean_text(h.get("content", "")) for h in (data.get("hints") or [])]
    hints = [h for h in hints if h]

    return {
        "widget_type": (primary["type"] if primary else (next(iter(
            [w.get("type") for w in widgets.values()]), None) if widgets else None)),
        "stem": content,
        "stem_plain": clean_text(content),
        "stem_render": render_html(content, widgets),
        "answer": primary["answer"] if primary else None,
        "choices": primary["choices"] if primary else None,
        "parts": parts,                          # all sub-questions, in stem order
        "hints": hints,
        "images": list(dict.fromkeys(images)),   # de-dup, keep order
        "has_visual": visual or bool(images),
    }


def _figure_text(z: zipfile.ZipFile, img_hash: str) -> str:
    """Pull the labels (numbers/text drawn on a figure) out of its graphie
    -data.json so the text-only AI knows the figure's quantities."""
    name = f"images/{img_hash}-data.json"
    try:
        raw = z.read(name).decode("utf-8", "replace")
    except KeyError:
        return ""
    m = re.search(r"\((\{.*\})\)\s*;?\s*$", raw.strip(), re.DOTALL)  # svgData<hash>({...})
    if not m:
        return ""
    try:
        d = json.loads(m.group(1))
    except Exception:
        return ""
    labels = [str(l.get("content", "")).strip() for l in (d.get("labels") or [])]
    labels = [re.sub(r"\\[a-zA-Z]+|[${}]", "", l).strip() for l in labels if l]
    return ", ".join([l for l in labels if l])


def read_items(perseus_path: Path) -> list[dict]:
    out = []
    with zipfile.ZipFile(perseus_path) as z:
        names = [n for n in z.namelist()
                 if n.endswith(".json") and n != "exercise.json"
                 and not n.startswith("images/")]
        for name in names:
            try:
                data = json.loads(z.read(name).decode("utf-8"))
            except Exception:
                continue
            rec = parse_item(data)
            rec["item_id"] = Path(name).stem
            # figure labels (numbers on the figure) -> text for the AI
            figs = [_figure_text(z, h) for h in rec.get("images", [])]
            rec["figure_text"] = "; ".join([f for f in figs if f])
            out.append(rec)
    return out
