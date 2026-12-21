"""The presentation layer must change how the notes look, never what they say."""

import re

from utils.markdown_to_html import convert_markdown_to_html

NOTES = """# 📘 Process Scheduling

### 📌 Overview
> "Today we look at how a process gets the CPU." [00:00]

## ⚙️ Scheduling

- Scheduling means the operating system decides which runnable process gets the CPU next. [00:06]
- Right, so when it switches, it has to save the registers of the old process. [00:12]
- The most important point is that a switch is not free. [00:18]
- Round robin gives every process one turn in the queue. [00:24]

## 🧩 Paging

- Paging means memory is split into fixed size frames. [01:06]
- The page table maps each virtual page to a real frame. [01:12]
"""

PACK = {
    "subject": "Operating Systems",
    "video_duration_formatted": "12:00",
    "transcript_segments": [
        {"start_seconds": 0.0, "text": "Today we look at how a process gets the CPU."},
        {"start_seconds": 6.0, "text": "Scheduling means the operating system decides which runnable process gets the CPU next."},
        {"start_seconds": 12.0, "text": "Right, so when it switches, it has to save the registers of the old process."},
        {"start_seconds": 18.0, "text": "The most important point is that a switch is not free."},
        {"start_seconds": 24.0, "text": "Round robin gives every process one turn in the queue."},
        {"start_seconds": 66.0, "text": "Paging means memory is split into fixed size frames."},
        {"start_seconds": 72.0, "text": "The page table maps each virtual page to a real frame."},
    ],
}


def _plain(fragment: str) -> str:
    return re.sub(r"<[^>]+>", "", fragment)


def _bullets(html: str):
    """Bullets on the notes pages, not the index lists on the revision page."""
    notes_only = html.split('<section class="revision">')[0]
    return re.findall(r"<li[^>]*>(.*?)</li>", notes_only, re.DOTALL)


def test_every_bullet_keeps_its_words_and_shows_no_timestamp():
    html = convert_markdown_to_html(NOTES, study_pack=PACK)

    bullets = _bullets(html)
    assert len(bullets) == 6
    expected = [
        ("Scheduling means the operating system decides which runnable process gets the CPU next.", "00:06"),
        ("Right, so when it switches, it has to save the registers of the old process.", "00:12"),
        ("The most important point is that a switch is not free.", "00:18"),
        ("Round robin gives every process one turn in the queue.", "00:24"),
        ("Paging means memory is split into fixed size frames.", "01:06"),
        ("The page table maps each virtual page to a real frame.", "01:12"),
    ]
    for bullet_html, (text, cue) in zip(bullets, expected):
        visible = _plain(bullet_html)
        visible = re.sub(r"\s+", " ", visible).strip()
        assert text in visible, visible
        # The cue is the grounding anchor in the notes source; it is not printed.
        assert cue not in visible, visible


def test_the_cover_names_the_lecture_and_its_shape():
    html = convert_markdown_to_html(NOTES, study_pack=PACK)

    assert 'class="cover"' in html
    assert "Process Scheduling" in html
    assert "Operating Systems" in html
    assert "12:00" in html
    assert "2 sections" in html
    assert "6 points" in html


def test_topics_are_numbered_bands_without_a_timestamp():
    html = convert_markdown_to_html(NOTES, study_pack=PACK)

    assert html.count('class="topic-card"') == 2
    assert '<span class="topic-num">01</span>' in html
    assert '<span class="topic-num">02</span>' in html
    assert "topic-time" not in html
    assert "00:06" not in html and "01:06" not in html


def test_tags_are_limited_so_they_mean_something():
    html = convert_markdown_to_html(NOTES, study_pack=PACK)

    assert html.count("tag-def") <= 4
    assert html.count("tag-exam") <= 4
    assert "Definition" in html
    assert "Exam point" in html


def test_the_notes_end_after_the_last_section():
    html = convert_markdown_to_html(NOTES, study_pack=PACK)

    assert 'class="revision"' not in html
    assert "Quick Revision" not in html
    # The last thing on the page is the last section's card.
    assert html.rstrip().endswith("</section>")
    assert html.count('class="topic-card"') == 2


def test_a_grounded_figure_is_drawn():
    notes = NOTES + """
```lectra-diagram
{"title": "Three levels", "boxes": ["user", "external schema", "conceptual schema"], "caption": "the levels between the user and the data"}
```
"""
    pack = dict(PACK)
    pack["transcript_segments"] = PACK["transcript_segments"] + [
        {"start_seconds": 30.0, "text": "there are three levels, external schema and conceptual schema, between the user and the data"},
    ]

    html = convert_markdown_to_html(notes, study_pack=pack)

    assert 'class="lecture-figure"' in html
    assert "external schema" in html
    assert "user" in html


def test_a_figure_with_a_label_the_lecture_never_said_is_dropped():
    notes = NOTES + """
```lectra-diagram
{"title": "Three levels", "boxes": ["user", "external schema", "blockchain layer"]}
```
"""
    html = convert_markdown_to_html(notes, study_pack=PACK)

    assert 'class="lecture-figure"' not in html
    assert "blockchain" not in html
    # The notes themselves are untouched.
    assert "Round robin gives every process one turn in the queue." in html


def test_no_figure_block_means_no_figure():
    html = convert_markdown_to_html(NOTES, study_pack=PACK)
    assert 'class="lecture-figure"' not in html


def test_the_figure_moves_out_of_the_notes_and_into_the_pack():
    from utils.lecture_diagram import extract_diagram_spec

    notes = NOTES + '\n```lectra-diagram\n{"title": "Levels", "boxes": ["user", "external schema"]}\n```\n'

    extracted = extract_diagram_spec(notes)

    assert "lectra-diagram" not in extracted["notes_md"]
    assert extracted["spec"]["section"] == "Paging"
    assert extracted["spec"]["boxes"] == ["user", "external schema"]
    assert "Round robin gives every process one turn in the queue. [00:24]" in extracted["notes_md"]


def test_a_figure_from_the_pack_is_drawn_inside_its_section():
    pack = dict(PACK)
    pack["transcript_segments"] = PACK["transcript_segments"] + [
        {"start_seconds": 30.0, "text": "levels between the user and the external schema"},
    ]
    pack["lecture_diagram"] = {
        "title": "Levels",
        "boxes": ["user", "external schema"],
        "section": "Paging",
    }

    html = convert_markdown_to_html(NOTES, study_pack=pack)

    assert 'class="lecture-figure"' in html
    assert html.find("lecture-figure") > html.rfind("topic-band")


def test_a_figure_for_another_section_is_not_drawn():
    pack = dict(PACK)
    pack["lecture_diagram"] = {
        "title": "Levels",
        "boxes": ["user", "external schema"],
        "section": "Something else entirely",
    }

    html = convert_markdown_to_html(NOTES, study_pack=pack)

    assert 'class="lecture-figure"' not in html


def test_an_unclosed_diagram_block_never_reaches_the_page():
    """The model sometimes opens the fence and forgets to close it.

    The outcome that matters is the page: no fence text, no bare JSON, and the
    figure still drawn from the spec inside the block.
    """
    from utils.lecture_diagram import extract_diagram_spec

    unclosed = NOTES.replace(
        "## 🧩 Paging",
        '```lectra-diagram\n{"title": "Two levels", "boxes": ["paging", "page table"]}\n\n## 🧩 Paging',
    )
    extracted = extract_diagram_spec(unclosed)

    assert extracted["spec"]["boxes"] == ["paging", "page table"]
    assert "lectra-diagram" not in extracted["notes_md"]
    assert "{" not in extracted["notes_md"].split("## 🧩 Paging")[-1]

    pack = dict(PACK)
    pack["lecture_diagram"] = extracted["spec"]
    html = convert_markdown_to_html(extracted["notes_md"], study_pack=pack)

    assert "lectra-diagram" not in html
    assert '"boxes"' not in html
    assert "lecture-figure" in html
    assert "page table" in html


def test_a_figure_whose_labels_are_not_in_the_lecture_is_dropped_not_printed():
    from utils.lecture_diagram import extract_diagram_spec

    notes = NOTES.replace(
        "## 🧩 Paging",
        '```lectra-diagram\n{"title": "Cache", "boxes": ["TLB", "L1 cache", "L2 cache"]}\n```\n\n## 🧩 Paging',
    )
    extracted = extract_diagram_spec(notes)
    pack = dict(PACK)
    pack["lecture_diagram"] = extracted["spec"]
    html = convert_markdown_to_html(extracted["notes_md"], study_pack=pack)

    assert "lecture-figure" not in html
    assert "lectra-diagram" not in html
    assert "L1 cache" not in html
