"""Presentation layer for study notes.

Everything here is presentation: the same bullets, the same words, the same cue
times. It only decides how they look on the page - a cover block, numbered topic
bands, highlighted definitions and exam points, cue chips, and a quick-revision
page at the end. Nothing in this module may add, remove, rewrite or retime a
sentence; tests assert that the words and cues survive untouched.
"""

import html as html_module
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

_CUE_RE = re.compile(r"\[(\d{1,2}:\d{2}(?::\d{2})?)\]")
_HEADING_RE = re.compile(r"<h2[^>]*>(.*?)</h2>", re.DOTALL)
_LI_RE = re.compile(r"<li[^>]*>(.*?)</li>", re.DOTALL)
_STRONG_RE = re.compile(r"<strong>.*?</strong>", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_LEADING_EMOJI_RE = re.compile(r"^[^\w\[]*\s*")

# Sentences where the lecturer defines something: his own phrasing, not a guess
# about importance.
_DEFINITION_RE = re.compile(
    r"(?i)(?:^|[.!?]\s)[^.!?]{0,80}\b(means|is called|are called|we call it|"
    r"is known as|are known as|refers to|is nothing but|is actually known as)\b"
)
# Sentences where the lecturer himself flags something as important to remember.
_EXAM_RE = re.compile(
    r"(?i)\b(most important|very important|important point|remember|note that|"
    r"keep in mind|biggest trick|students get|students gets|exam|asked in|"
    r"don't forget|do not forget|main motive|main concept)\b"
)
_ACRONYM_RE = re.compile(r"\b([A-Z]{2,6})\b")
# One small marker per kind of point, the same in every section. The emoji
# carries meaning (a definition, an example, a trap, an exam point), never
# decoration for its own sake.
POINT_MARKERS = {
    "plain": "&#128313;",            # blue diamond: a normal point
    "def": "&#128204;",              # pushpin: the definition or key term
    "example": "&#129513;",          # puzzle piece: an example
    "confusion": "&#9888;&#65039;",  # warning: where students get confused
    "exam": "&#9989;",               # check: an exam point
}
_CONFUSION_RE = re.compile(
    r"(?i)\b(students? (?:get|gets|usually get|often get) (?:very )?confus\w*|"
    r"most of the students|confusing|confused|doubt|mistake)\b"
)
# Written notes say what a line is instead of leaving it to be guessed: a
# definition opens with its term, an example with "Example", an exam point with
# the lecturer's own flag.
_DEFINITION_LEAD_RE = re.compile(
    r"^\s*<strong[^>]*>[^<]{1,70}?</strong>\s*[:\u2014-]", re.DOTALL
)
_EXAMPLE_LEAD_RE = re.compile(
    r"(?i)^\s*<strong[^>]*>\s*example\s*</strong>\s*[:\u2014-]?"
)
_EXAM_LEAD_RE = re.compile(
    r"(?i)^\s*<strong[^>]*>\s*(exam point|exam|remember|important|note)\s*</strong>"
)

# Words that are structure, not vocabulary: bolding them tells a student nothing.
_STOPWORDS = {
    "what", "which", "that", "this", "these", "those", "with", "from", "into",
    "about", "their", "there", "then", "than", "they", "them", "when", "where",
    "have", "has", "had", "does", "doing", "your", "yours", "will", "would",
    "should", "could", "being", "been", "also", "very", "much", "many", "some",
    "such", "only", "just", "like", "made", "make", "used", "using", "used",
    "levels", "level", "types", "type", "steps", "step", "things", "thing",
    "means", "mean", "called", "call", "known", "actually", "basically",
}


def _emoji(glyph: str) -> str:
    """An emoji that keeps its own weight.

    Colour-emoji fonts ship one weight. When the surrounding text is bold, the
    browser asks for a bold face the emoji font does not have and prints an empty
    glyph instead, so every emoji is wrapped and pinned to normal weight.
    """
    glyph = (glyph or "").strip()
    if not glyph:
        return ""
    return f'<span class="emo">{glyph}</span>'


def _plain(fragment: str) -> str:
    """Visible text of an HTML fragment."""
    return _TAG_RE.sub("", fragment).strip()


_DEFINED_VERB = (
    r"(?:means|is called|are called|is known as|are known as|refers to|"
    r"is nothing but|call(?:ed|ing)? it|is defined as|defines)"
)


def _defined_terms(study_pack: Optional[Dict[str, Any]]) -> str:
    """The transcript text, for checking that a term really is being defined."""
    if not study_pack:
        return ""
    parts = [
        str(segment.get("text") or "")
        for segment in study_pack.get("transcript_segments") or []
        if isinstance(segment, dict)
    ]
    return " ".join(re.findall(r"[a-z0-9]+", " ".join(parts).casefold()))


def _is_defined(term: str, corpus: str) -> bool:
    """True when the lecture defines this term, not merely uses it.

    "schema means structure" and "we are calling it data abstraction" pass.
    "Web applications" and "Schema architecture" do not: they are a phrase the
    notes bolded, not a term the lecturer defined.
    """
    if not corpus:
        return True
    words = re.findall(r"[a-z0-9]+", term.casefold())
    if not words:
        return False
    pattern = r"\b" + r"\W+".join(re.escape(word) for word in words) + r"\b"
    forward = re.search(pattern + r"\W{0,40}" + _DEFINED_VERB, corpus)
    backward = re.search(_DEFINED_VERB + r"\W{0,40}" + pattern, corpus)
    return bool(forward or backward)


def _topic_name(heading_html: str) -> Tuple[str, str]:
    """Splits a heading into (icon, name)."""
    text = _plain(heading_html)
    icon = ""
    name = text
    stripped = _LEADING_EMOJI_RE.sub("", text)
    if stripped != text:
        icon = text[: len(text) - len(stripped)].strip()
        name = stripped.strip()
    # A model that copied the template's brackets writes "## 📖 [Topic]".
    name = name.strip().strip("[]").strip()
    return icon, name


def _count_points(section_html: str) -> int:
    return len(_LI_RE.findall(section_html))


def _section_start(section_html: str) -> Optional[str]:
    match = _CUE_RE.search(section_html)
    return match.group(1) if match else None


def _bold_terms(fragment: str, terms: List[str], used: List[str]) -> str:
    """Bolds a few key terms inside a bullet, leaving existing markup alone."""
    pieces = _STRONG_RE.split(fragment)
    strongs = _STRONG_RE.findall(fragment)
    rebuilt: List[str] = []
    for index, piece in enumerate(pieces):
        for term in terms:
            if len(used) >= 2:
                break
            if term in used:
                continue
            pattern = re.compile(
                r"(?<![>\w])" + re.escape(term) + r"(?![\w<])", re.IGNORECASE
            )
            found = pattern.search(piece)
            if found:
                original = found.group(0)
                piece = (
                    piece[: found.start()]
                    + f'<strong class="term">{original}</strong>'
                    + piece[found.end():]
                )
                used.append(term)
        rebuilt.append(piece)
        if index < len(strongs):
            rebuilt.append(strongs[index])
    return "".join(rebuilt)


def _highlight_first_term(body: str) -> Tuple[str, bool]:
    """Wraps the first emphasised phrase in a marker-pen highlight."""
    match = re.search(r"<strong[^>]*>(.*?)</strong>", body, re.DOTALL)
    if not match:
        return body, False
    visible = _plain(match.group(0)).strip()
    if not visible or len(visible) > 60:
        return body, False
    return (
        body[: match.start()] + f'<mark class="hl">{match.group(0)}</mark>' + body[match.end():],
        True,
    )


def _section_terms(name: str, section_html: str) -> List[str]:
    """Terms worth bolding: the topic's own vocabulary, plus the acronyms it uses."""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", name)]
    terms = [w for w in words if len(w) > 3 and w.casefold() not in _STOPWORDS]
    terms.extend(sorted(set(_ACRONYM_RE.findall(_plain(section_html)))))
    seen: List[str] = []
    for term in terms:
        if term.casefold() not in [s.casefold() for s in seen]:
            seen.append(term)
    return seen


def _decorate_bullet(
    item_html: str,
    terms: List[str],
    budget: Dict[str, int],
    defined_corpus: str = "",
) -> Tuple[str, Optional[str], str, str]:
    """Cue chip, definition and exam tags, and a couple of bolded terms.

    `budget` caps the tags per section: a page where every line is a "definition"
    is a page where nothing stands out.
    """
    body = item_html
    plain = _plain(body)
    tags: List[str] = []
    kind: Optional[str] = None
    # What the writer declared wins over what the wording suggests; the budget
    # only limits tags guessed from the sentence.
    if _EXAM_LEAD_RE.search(body) and budget.get("exam", 0) > 0:
        kind = "exam"
        budget["exam"] -= 1
        body = _EXAM_LEAD_RE.sub("", body, count=1).lstrip(" :\u2014-")
    elif _EXAMPLE_LEAD_RE.search(body):
        kind = "example"
        body = _EXAMPLE_LEAD_RE.sub("", body, count=1).lstrip(" :\u2014-")
    elif _DEFINITION_LEAD_RE.search(body) and budget.get("def", 0) > 0:
        lead = re.match(r"^\s*<strong[^>]*>(.*?)</strong>", body, re.DOTALL)
        lead_text = _plain(lead.group(1)) if lead else ""
        if lead_text and _is_defined(lead_text, defined_corpus):
            kind = "def"
            budget["def"] -= 1
    elif budget.get("def", 0) > 0 and len(plain) > 40 and _DEFINITION_RE.search(plain):
        kind = "def"
        budget["def"] -= 1
    elif budget.get("exam", 0) > 0 and _EXAM_RE.search(plain):
        kind = "exam"
        budget["exam"] -= 1
    if kind is None and _CONFUSION_RE.search(plain):
        kind = "confusion"
    if kind == "def":
        tags.append('<span class="tag tag-def">Definition</span>')
    elif kind == "exam":
        tags.append('<span class="tag tag-exam">Exam point</span>')
    elif kind == "example":
        tags.append('<span class="tag tag-ex">Example</span>')

    cue_match = _CUE_RE.search(body)
    cue = cue_match.group(1) if cue_match else ""
    if cue_match:
        body = _CUE_RE.sub("", body, count=1)
    body = body.rstrip()
    body = _bold_terms(body, terms, [])
    # One phrase per point, at most two points per section, gets the marker-pen
    # highlight: the key term the student should carry away.
    if budget.get("hl", 0) > 0:
        highlighted, done = _highlight_first_term(body)
        if done:
            body = highlighted
            budget["hl"] -= 1
    # The cue stays in the notes source as the grounding anchor; it is not shown
    # on the page.
    chip = ""
    plain_out = _plain(body).strip()
    css_class = {
        "def": "li-def", "exam": "li-exam", "example": "li-example",
        "confusion": "li-warn",
    }.get(kind or "", "li-plain")
    marker = f'<span class="pm">{_emoji(POINT_MARKERS.get(kind or "plain", POINT_MARKERS["plain"]))}</span>'
    return (
        f'<li class="{css_class} li-marker">{marker}{"".join(tags)}{body} {chip}</li>',
        kind,
        plain_out,
        cue,
    )


def _cover(title: str, icon: str, pack: Optional[Dict[str, Any]], sections: int, points: int) -> str:
    subject = ""
    duration = ""
    channel = ""
    if pack:
        subject = str(pack.get("subject") or "")
        duration = str(pack.get("video_duration_formatted") or "")
        identity = pack.get("lecture_identity") or {}
        channel = str(identity.get("channel") or pack.get("channel") or "")
    chips = []
    if subject:
        chips.append(f'<span class="chip">{_emoji("&#127891;")} {html_module.escape(subject)}</span>')
    if channel:
        chips.append(f'<span class="chip">{_emoji("&#127909;")} {html_module.escape(channel)}</span>')
    # A lecture whose length is unknown shows no duration at all rather than 00:00.
    if duration and duration not in {"00:00", "0:00"}:
        chips.append(f'<span class="chip">{_emoji("&#9201;")} {html_module.escape(duration)}</span>')
    chips.append(f'<span class="chip">{_emoji("&#128218;")} {sections} sections</span>')
    chips.append(f'<span class="chip">{_emoji("&#9999;&#65039;")} {points} points</span>')
    chips.append(f'<span class="chip">{_emoji("&#128197;")} {date.today().strftime("%d %b %Y")}</span>')
    heading = (
        f'<span class="cover-icon">{_emoji(icon)}</span> {html_module.escape(title)}'
        if icon
        else html_module.escape(title)
    )
    written = str((pack or {}).get("notes_mode") or "") == "written"
    hint = (
        "Notes written from the lecture, in the lecturer&rsquo;s own order."
        if written
        else "Every point is the lecturer&rsquo;s own words."
    )
    return (
        '<section class="cover">'
        '<div class="cover-kicker">Study notes &middot; made from the lecture</div>'
        f'<h1 class="cover-title">{heading}</h1>'
        f'<div class="cover-chips">{"".join(chips)}</div>'
        f'<div class="cover-hint">{hint}</div>'
        '</section>'
    )


def _figure_target(study_pack: Optional[Dict[str, Any]], sections: List[Dict[str, Any]]) -> str:
    """Which section the lecture's figure belongs under.

    The section that names the most of the figure's parts wins, because that is
    where the lecturer laid the structure out. The heading the model wrote the
    block under is only a tie-breaker.
    """
    if not study_pack:
        return ""
    spec = study_pack.get("lecture_diagram")
    if not isinstance(spec, dict):
        return ""
    labels = [str(box).casefold() for box in spec.get("boxes") or [] if str(box).strip()]
    if not labels:
        return ""
    best_name = ""
    best_score = 0
    for section in sections:
        content = section.get("content", "").casefold()
        score = sum(1 for label in labels if label in content)
        if score > best_score:
            best_score = score
            best_name = section["name"]
    if best_score == 0:
        return str(spec.get("section") or "")
    return best_name


def _figure_for_section(study_pack: Optional[Dict[str, Any]], section: str, target: str) -> str:
    """The drawn figure for this section, when the lecture gave one."""
    if not study_pack or not target:
        return ""
    spec = study_pack.get("lecture_diagram")
    if not isinstance(spec, dict):
        return ""
    if target.strip().casefold() != section.strip().casefold():
        return ""
    from utils.lecture_diagram import figure_for_spec

    return figure_for_spec(spec, study_pack)


def _revision_list(title: str, items: List[Dict[str, str]]) -> str:
    if not items:
        return ""
    rows = "".join(
        f'<li><span class="rv-where">{html_module.escape(item["section"])}</span>'
        f'{html_module.escape(item["text"])} <span class="cue">&#9201; {item["cue"]}</span></li>'
        for item in items[:5]
    )
    return f'<div class="rv-block"><div class="rv-block-title">{title}</div><ul>{rows}</ul></div>'


def _revision_page(
    sections: List[Dict[str, Any]],
    definitions: Optional[List[Dict[str, str]]] = None,
    exam_points: Optional[List[Dict[str, str]]] = None,
) -> str:
    if not sections:
        return ""
    rows = []
    for section in sections:
        cues = " &middot; ".join(section["cues"]) or "&mdash;"
        rows.append(
            "<tr>"
            f'<td class="rv-sec">{section["icon"]} {html_module.escape(section["name"])}</td>'
            f'<td class="rv-time">{section["start"] or "&mdash;"}</td>'
            f'<td class="rv-count">{section["points"]}</td>'
            f'<td class="rv-cues">{cues}</td>'
            "</tr>"
        )
    return (
        '<section class="revision">'
        '<div class="revision-kicker">One page before the exam</div>'
        '<h2 class="revision-title">' + _emoji("&#9889;") + ' Quick Revision</h2>'
        '<table class="revision-table"><thead><tr>'
        "<th>Section</th><th>Starts</th><th>Points</th><th>Every timestamp in it</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
        '<div class="revision-note">Times are the seconds the sentence starts in the lecture. '
        "Nothing on this page is a new sentence: it is an index of the notes above.</div>"
        + '<div class="rv-columns">'
        + _revision_list("&#128218; Definitions to say out loud", definitions or [])
        + _revision_list("&#127919; Lines the lecturer flagged", exam_points or [])
        + "</div></section>"
    )


def style_notes_html(notes_html: str, study_pack: Optional[Dict[str, Any]] = None) -> str:
    """Adds the cover, topic bands, tags, cue chips and the revision page."""
    if not notes_html or not notes_html.strip():
        return notes_html

    from utils.lecture_diagram import render_diagram_blocks

    notes_html = render_diagram_blocks(notes_html, study_pack)

    title_match = re.search(r"<h1[^>]*>(.*?)</h1>", notes_html, re.DOTALL)
    title_html = title_match.group(1) if title_match else "Lecture Notes"
    icon, title = _topic_name(title_html)
    body = notes_html.replace(title_match.group(0), "", 1) if title_match else notes_html

    pieces = _HEADING_RE.split(body)
    preamble = pieces[0]
    sections: List[Dict[str, Any]] = []

    # The overview blockquote becomes a labelled card, and its own heading goes:
    # the card already says what it is.
    preamble = re.sub(r"<h3[^>]*>[^<]*Overview[^<]*</h3>\s*", "", preamble, flags=re.IGNORECASE)
    def _overview_card(inner: str) -> str:
        return (
            '<div class="overview-card"><div class="overview-label">'
            "&#128204; In the lecturer&rsquo;s words</div>"
            f'<div class="overview-body">{inner.strip()}</div></div>'
        )

    if "<blockquote" in preamble:
        preamble = re.sub(
            r"<blockquote[^>]*>(.*?)</blockquote>",
            lambda m: _overview_card(m.group(1)),
            preamble,
            flags=re.DOTALL,
        )
    else:
        # Some runs write the overview as a plain paragraph rather than a quote.
        preamble = re.sub(
            r"<p>(.*?)</p>",
            lambda m: _overview_card(m.group(1)),
            preamble,
            count=1,
            flags=re.DOTALL,
        )

    out: List[str] = [preamble]
    defined_corpus = _defined_terms(study_pack)
    definitions: List[Dict[str, str]] = []
    exam_points: List[Dict[str, str]] = []

    raw_sections: List[Dict[str, Any]] = []
    for index in range(1, len(pieces), 2):
        heading_html = pieces[index]
        content = pieces[index + 1] if index + 1 < len(pieces) else ""
        sec_icon, sec_name = _topic_name(heading_html)
        raw_sections.append({"icon": sec_icon, "name": sec_name, "content": content})
    figure_target = _figure_target(study_pack, raw_sections)

    for index in range(1, len(pieces), 2):
        heading_html = pieces[index]
        content = pieces[index + 1] if index + 1 < len(pieces) else ""
        sec_icon, sec_name = _topic_name(heading_html)
        terms = _section_terms(sec_name, content)
        cues = _CUE_RE.findall(content)
        budget = {"def": 3, "exam": 3, "hl": 2}
        collected: List[Dict[str, str]] = []

        def _decorate(match: "re.Match[str]") -> str:
            html, kind, plain, cue = _decorate_bullet(
                match.group(1), terms, budget, defined_corpus
            )
            if kind and cue:
                entry = {"section": sec_name, "text": plain, "cue": cue}
                collected.append(entry)
                if kind == "def":
                    definitions.append(entry)
                elif kind == "exam":
                    exam_points.append(entry)
            return html

        decorated = _LI_RE.sub(_decorate, content)
        sections.append({
            "icon": sec_icon,
            "name": sec_name,
            "start": cues[0] if cues else None,
            "points": len(cues),
            "cues": cues,
        })
        figure = _figure_for_section(study_pack, sec_name, figure_target)
        out.append(
            f'<section class="topic-card">'
            f'<div class="topic-band">'
            f'<span class="topic-num">{index // 2 + 1:02d}</span>'
            f'<span class="topic-name">{_emoji(sec_icon)} {html_module.escape(sec_name)}</span>'
            + "</div>"
            + decorated
            + figure
            + "</section>"
        )

    total_points = sum(section["points"] for section in sections)
    cover = _cover(title, icon, study_pack, len(sections), total_points)
    # The notes end after the last section: no summary page, no timestamp list.
    return cover + "".join(out)
