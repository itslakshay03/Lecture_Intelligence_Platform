"""The practice test, rendered as a page in the notes' own style.

Two parts: the questions a student can attempt, then an answer key they can
check against. The questions never show the answer, and the key repeats the
option text so the page can be read without scrolling back.
"""

from __future__ import annotations

import html as html_module
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.pdf import html_to_pdf

BASE_DIR = Path(__file__).resolve().parent.parent
_TEMPLATE = BASE_DIR / "templates" / "notes_template.html"

DIFFICULTY_EMOJI = {"easy": "&#128994;", "medium": "&#128993;", "hard": "&#128308;"}


def _emoji(glyph: str) -> str:
    return f'<span class="emo">{glyph}</span>'


def _lecture_title(study_pack: Dict[str, Any]) -> str:
    """The lecture's real title, never a file slug."""
    import re as _re

    notes = str(study_pack.get("notes_markdown") or "")
    match = _re.search(r"^#\s*\U0001F4D8?\s*(.+)$", notes, _re.MULTILINE)
    if match:
        return match.group(1).strip()
    title = str(study_pack.get("title") or "").strip()
    if title and not _re.fullmatch(r"[a-z0-9\-]+", title):
        return title
    return "Practice test"


def _cover(title: str, questions: int, sections: int, subject: str) -> str:
    chips = []
    if subject:
        chips.append(f'<span class="chip">{_emoji("&#127891;")} {html_module.escape(subject)}</span>')
    chips.append(f'<span class="chip">{_emoji("&#10067;")} {questions} questions</span>')
    chips.append(f'<span class="chip">{_emoji("&#128218;")} {sections} sections</span>')
    return (
        '<section class="cover">'
        '<div class="cover-kicker">Practice test &middot; made from the lecture</div>'
        f'<h1 class="cover-title">{_emoji("&#9999;&#65039;")} {html_module.escape(title)}</h1>'
        f'<div class="cover-chips">{"".join(chips)}</div>'
        '<div class="cover-hint">Attempt every question first. The answers and the reasoning are '
        'in the key at the end.</div>'
        "</section>"
    )


def _question_card(index: int, question: Dict[str, Any]) -> str:
    difficulty = str(question.get("difficulty") or "medium")
    kind = str(question.get("kind") or "").replace("_", " ")
    options = "".join(
        f'<li class="li-marker"><span class="opt-letter">{chr(65 + position)}</span>'
        f"{html_module.escape(str(option))}</li>"
        for position, option in enumerate(question.get("options") or [])
    )
    return (
        '<section class="topic-card">'
        '<div class="topic-band">'
        f'<span class="topic-num">{index:02d}</span>'
        f'<span class="topic-name">{_emoji(DIFFICULTY_EMOJI.get(difficulty, "&#128993;"))} '
        f'{html_module.escape(difficulty)} &middot; {html_module.escape(kind)}</span>'
        "</div>"
        f'<p class="q-stem">{html_module.escape(str(question.get("stem") or ""))}</p>'
        f'<ul class="q-options">{options}</ul>'
        "</section>"
    )


def _answer_key(questions: List[Dict[str, Any]]) -> str:
    rows = []
    for index, question in enumerate(questions, 1):
        correct = question.get("correct_index")
        options = question.get("options") or []
        answer = options[correct] if isinstance(correct, int) and 0 <= correct < len(options) else ""
        rows.append(
            '<li class="li-marker li-def">'
            f'<span class="tag tag-def">Q{index:02d} &middot; {chr(65 + correct) if isinstance(correct, int) else "?"}</span>'
            f'<strong>{html_module.escape(str(answer))}</strong><br>'
            f'<span class="key-why">{html_module.escape(str(question.get("explanation") or ""))}</span>'
            "</li>"
        )
    return (
        '<section class="revision">'
        '<div class="revision-kicker">Check yourself</div>'
        f'<h2 class="revision-title">{_emoji("&#9989;")} Answer key</h2>'
        f'<ul class="q-key">{"".join(rows)}</ul>'
        "</section>"
    )


def quiz_html(study_pack: Dict[str, Any], questions: List[Dict[str, Any]]) -> str:
    """The practice test as HTML, in the notes' template."""
    title = _lecture_title(study_pack)
    subject = str(study_pack.get("subject") or "")
    sections = {str(question.get("section") or "") for question in questions if question.get("section")}
    body = _cover(title, len(questions), len(sections), subject)
    body += "".join(
        _question_card(index, question) for index, question in enumerate(questions, 1)
    )
    if questions:
        body += _answer_key(questions)
    return body


def generate_quiz_pdf(
    study_pack: Dict[str, Any],
    questions: List[Dict[str, Any]],
    output_path: str,
) -> Optional[str]:
    """Writes the practice test PDF and returns its path."""
    if not questions:
        return None
    with open(_TEMPLATE, "r", encoding="utf-8") as handle:
        template = handle.read()
    final_html = template.replace("{{content}}", quiz_html(study_pack, questions))
    directory = os.path.dirname(output_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    html_to_pdf(final_html, output_path)
    return output_path
