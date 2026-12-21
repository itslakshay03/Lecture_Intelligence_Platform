"""A figure drawn from the lecture's own words.

The lecturer sometimes spells out a stack of levels, layers or stages ("three
levels: external, conceptual, physical, made between the user and the data").
When the notes carry a `lectra-diagram` block for that, this module turns it into
a drawn figure in the notes' own style.

Nothing is invented here. Every box label must be found in the transcript the
notes were made from; if a label cannot be found, or the block is malformed, the
figure is skipped and the notes are left exactly as they were.
"""

import html as html_module
import json
import re
from typing import Any, Dict, List, Optional

_BLOCK_RE = re.compile(
    r"<pre><code[^>]*class=\"[^\"]*language-lectra-diagram[^\"]*\"[^>]*>(.*?)</code></pre>",
    re.DOTALL,
)
_MAX_BOXES = 8
_MIN_BOXES = 2


def _unescape(fragment: str) -> str:
    return (
        fragment.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&amp;", "&")
    )


def _words(text: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _corpus(study_pack: Optional[Dict[str, Any]]) -> str:
    if not study_pack:
        return ""
    parts: List[str] = []
    for segment in study_pack.get("transcript_segments") or []:
        if isinstance(segment, dict):
            parts.append(str(segment.get("text") or ""))
    if not parts:
        parts.append(str(study_pack.get("notes_markdown") or ""))
    return " ".join(_words(" ".join(parts)))


def _label_is_grounded(label: str, corpus: str) -> bool:
    """A label is grounded when its words appear in the transcript, in order."""
    words = _words(label)
    if not words:
        return False
    pattern = r"\b" + r"\W+".join(re.escape(word) for word in words) + r"\b"
    return re.search(pattern, corpus) is not None


def _figure_html(title: str, boxes: List[str], caption: str) -> str:
    rows: List[str] = []
    for index, label in enumerate(boxes):
        rows.append(
            f'<div class="dg-box"><span class="dg-num">{index + 1}</span>'
            f'<span class="dg-label">{html_module.escape(label)}</span></div>'
        )
        if index < len(boxes) - 1:
            rows.append('<div class="dg-arrow"><span></span></div>')
    caption_html = (
        f'<div class="dg-caption">{html_module.escape(caption)}</div>' if caption else ""
    )
    return (
        '<figure class="lecture-figure">'
        f'<div class="dg-title">{html_module.escape(title)}</div>'
        f'<div class="dg-stack">{"".join(rows)}</div>'
        f"{caption_html}"
        "</figure>"
    )


def figure_for_spec(spec: Dict[str, Any], study_pack: Optional[Dict[str, Any]]) -> str:
    """The figure HTML for a spec, or "" when any label is not in the lecture."""
    boxes = spec.get("boxes")
    if not isinstance(boxes, list):
        return ""
    labels = [str(box).strip() for box in boxes if str(box).strip()]
    if not (_MIN_BOXES <= len(labels) <= _MAX_BOXES):
        return ""
    corpus = _corpus(study_pack)
    if corpus and any(not _label_is_grounded(label, corpus) for label in labels):
        return ""
    title = str(spec.get("title") or "How the lecture laid it out").strip()
    caption = str(spec.get("caption") or "").strip()
    return _figure_html(title, labels, caption)


def render_diagram_blocks(notes_html: str, study_pack: Optional[Dict[str, Any]]) -> str:
    """Replaces each diagram block with a drawn figure, or removes it."""
    if not notes_html or "lectra-diagram" not in notes_html:
        return notes_html

    corpus = _corpus(study_pack)

    def _replace(match: "re.Match[str]") -> str:
        raw = _unescape(match.group(1)).strip()
        try:
            spec = json.loads(raw)
        except (TypeError, ValueError):
            return ""
        if not isinstance(spec, dict):
            return ""
        boxes = spec.get("boxes")
        if not isinstance(boxes, list):
            return ""
        labels = [str(box).strip() for box in boxes if str(box).strip()]
        if not (_MIN_BOXES <= len(labels) <= _MAX_BOXES):
            return ""
        if corpus:
            grounded = [label for label in labels if _label_is_grounded(label, corpus)]
            # A figure with a missing level would be a wrong figure: drop it whole.
            if len(grounded) != len(labels):
                return ""
        title = str(spec.get("title") or "How the lecture laid it out").strip()
        caption = str(spec.get("caption") or "").strip()
        return _figure_html(title, labels, caption)

    notes_html = _BLOCK_RE.sub(_replace, notes_html)
    # A fence the model never closed renders as plain text; it never reaches the
    # page as JSON, whether or not a figure was drawn.
    return _RESIDUAL_BLOCK_RE.sub("", notes_html)

# The closing fence is optional on purpose: a model that opens the block and
# forgets to close it must still have the block taken off the page, not printed.
_MD_BLOCK_RE = re.compile(
    r"```lectra-diagram\s*(\{.*?\})\s*(?:```|(?=\n\s*\n)|\Z)", re.DOTALL
)
# Anything that still looks like the block after conversion is never shown.
_RESIDUAL_BLOCK_RE = re.compile(
    r"`{2,}\s*lectra-diagram\s*\{.*?\}\s*`{0,3}", re.DOTALL
)
_MD_HEADING_RE = re.compile(r"^##\s+(.+)$", re.MULTILINE)


def extract_diagram_spec(notes_md: str) -> Dict[str, Any]:
    """Pulls the figure out of the notes and says which section it belongs to.

    The notes file people read keeps no machine block: the figure spec moves into
    the study pack, together with the heading it was written under.
    """
    result: Dict[str, Any] = {"notes_md": notes_md, "spec": None}
    if not notes_md or "lectra-diagram" not in notes_md:
        return result
    match = _MD_BLOCK_RE.search(notes_md)
    if not match:
        return result
    try:
        spec = json.loads(match.group(1))
    except (TypeError, ValueError):
        spec = None
    headings = list(_MD_HEADING_RE.finditer(notes_md))
    section = ""
    for heading in headings:
        if heading.start() < match.start():
            section = re.sub(r"^[^\w\[]*\s*", "", heading.group(1)).strip()
    cleaned = notes_md[: match.start()].rstrip() + "\n" + notes_md[match.end():].lstrip()
    # Never leave a bare fence line where the block used to be.
    cleaned = re.sub(r"(?m)^\s*`{2,}\s*$\n?", "", cleaned)
    result["notes_md"] = cleaned
    if isinstance(spec, dict):
        spec["section"] = section
        result["spec"] = spec
    return result
