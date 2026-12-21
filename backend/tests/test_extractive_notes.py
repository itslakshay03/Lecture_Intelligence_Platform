"""Tests for the extractive (mirror-the-lecture) notes contract.

These lock in three promises:
  1. the notes prompt asks for extraction, not rewriting;
  2. a failed model call produces a visibly degraded pack, never a normal one;
  3. quiz and interview artifacts contain only statements the lecture made.
"""

import re

import services.ai as ai_service
from prompts.smart import PROMPT_VERSION, SMART_PROMPT
from utils.study_pack import (
    _build_interview_questions,
    _build_quiz_questions,
    parse_notes_to_study_pack,
)

TRANSCRIPT = (
    "So a stack is a linear data structure in which insertion and deletion happen at one end. "
    "The last element inserted is the first element removed. "
    "For example, pressing control Z in an editor removes the most recent change first. "
    "A queue is a linear data structure in which insertion happens at the rear and deletion at the front. "
    "The first element inserted is the first element removed, like a line at a ticket counter."
)

TOPICS = [
    {
        "title": "Stack",
        "key_points": [
            "A stack is a linear data structure in which insertion and deletion happen at one end [00:40].",
            "The last element inserted is the first element removed [01:20].",
        ],
    },
    {
        "title": "Queue",
        "key_points": [
            "A queue is a linear data structure in which insertion happens at the rear and deletion at the front [04:05].",
            "The first element inserted is the first element removed, like a line at a ticket counter [05:30].",
        ],
    },
    {
        "title": "Control Z example",
        "key_points": [
            "Pressing control Z in an editor removes the most recent change first [02:35].",
        ],
    },
]


def _normalize(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.lower()))


def test_prompt_is_extractive_not_rewriting():
    assert PROMPT_VERSION.startswith("SMART_PROMPT_v3")
    assert "If it is not in the transcript, it does not appear in the notes." in SMART_PROMPT
    # The old prompt's instruction to rewrite/simplify must be gone.
    assert "REWRITE LECTURE KNOWLEDGE" not in SMART_PROMPT
    assert "CHATGPT-STYLE CLARITY" not in SMART_PROMPT
    assert "{transcript}" in SMART_PROMPT
    assert "Do not output Mermaid code" in SMART_PROMPT


def test_model_failure_produces_a_visibly_degraded_pack(monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("quota exhausted")

    monkeypatch.setattr(ai_service, "_generate_with_fallback", explode)

    metadata = {}
    notes = ai_service.generate_notes(TRANSCRIPT, "2-4 pages", metadata=metadata)

    assert metadata["generation_method"] == "offline_fallback"
    assert metadata["degraded"] is True
    assert "quota exhausted" in metadata["degraded_reason"]
    assert "Degraded notes" in notes

    # The banner must survive into the study pack and the PDF-rendered markdown.
    pack = parse_notes_to_study_pack(notes, "abcdefghijk")
    assert pack["notes_markdown"].startswith("> ⚠️")
    assert "Degraded notes" in pack["notes_markdown"]


def test_successful_generation_is_not_marked_degraded(monkeypatch):
    monkeypatch.setattr(
        ai_service,
        "_generate_with_fallback",
        lambda *args, **kwargs: "# 📘 Stacks\n\n### 📌 Overview\nStack basics.\n\n## ⚙️ Stack\n\n- A stack is linear [00:40].",
    )

    metadata = {}
    notes = ai_service.generate_notes(TRANSCRIPT, "2-4 pages", metadata=metadata)

    assert metadata["generation_method"] == "gemini"
    assert "degraded" not in metadata
    assert "Degraded notes" not in notes


def test_quiz_options_are_only_lecture_statements():
    quiz = _build_quiz_questions("", TOPICS)
    assert quiz, "a lecture with several facts must produce questions"

    lecture = _normalize(" ".join(point for topic in TOPICS for point in topic["key_points"]))
    for question in quiz:
        assert 3 <= len(question["options"]) <= 4
        assert 0 <= question["correct_index"] < len(question["options"])
        for option in question["options"]:
            assert _normalize(option) in lecture, f"invented option: {option!r}"
        assert len({_normalize(option) for option in question["options"]}) == len(question["options"])


def test_quiz_never_invents_a_fallback_question():
    # A single-fact lecture has no other lecture statement to use as a distractor.
    quiz = _build_quiz_questions("", [{"title": "Stack", "key_points": ["A stack is last in first out [00:10]."]}])
    assert quiz == []


def test_interview_questions_are_grounded_and_neutral():
    questions = _build_interview_questions("", TOPICS)
    assert sum(len(bucket) for bucket in questions.values()) == len(TOPICS)

    for bucket in questions.values():
        for item in bucket:
            stem = item["question"].lower()
            assert "resource allocation" not in stem
            assert "architectural trade-offs" not in stem
            assert "performance pitfalls" not in stem
            assert item["answer"].strip()


def test_degraded_flag_helper():
    from main import is_degraded_task

    assert is_degraded_task({"generation_method": "offline_fallback"}) is True
    assert is_degraded_task({"generation_method": "gemini"}) is False
    assert is_degraded_task({}) is False
    assert is_degraded_task(None) is False


# ---------------------------------------------------------------------------
# Timestamp grounding: times come from cue markers, never from title matching.
# ---------------------------------------------------------------------------

SEGMENTS = [
    {"start_seconds": 0.0, "text": "Welcome to the operating systems lecture"},
    {"start_seconds": 127.4, "text": "multiprogramming keeps the cpu busy with several processes"},
    {"start_seconds": 188.0, "text": "multitasking gives every process a time slice"},
    {"start_seconds": 311.6, "text": "round robin is the scheduling algorithm used here"},
]

CUE_NOTES = """# 📘 Operating Systems

### 📌 Overview
The lecture compares two execution models.

## ⚙️ Multiprogramming
<!-- lectra-start: 02:07 -->
- Multiprogramming keeps the CPU busy with several processes [02:07].

## ⚙️ Multitasking
<!-- lectra-start: 03:08 -->
- Multitasking gives every process a time slice [03:08].
"""


def _pack(notes, strict=True):
    return parse_notes_to_study_pack(
        notes,
        "abcdefghijk",
        duration=393,
        transcript_segments=SEGMENTS,
        strict_timestamps=strict,
    )


def test_model_cue_is_snapped_to_the_real_caption_boundary():
    pack = _pack(CUE_NOTES)
    times = [item["start_seconds"] for item in pack["timestamps"]]
    # 02:07 (127s) is 0.4s before the real caption at 127.4s -> snapped to 127.
    assert 127 in times
    assert 188 in times
    assert pack["timestamp_mode"] == "generation_cue"
    assert pack["timestamp_audit"]["ungrounded_topics"] == []


def test_a_cue_that_is_not_a_real_boundary_is_not_guessed():
    notes = CUE_NOTES.replace("<!-- lectra-start: 03:08 -->", "<!-- lectra-start: 03:45 -->")
    pack = _pack(notes)

    # 03:45 (225s) is nowhere near a caption, so that topic must stay untimed.
    assert 225 not in [item["start_seconds"] for item in pack["timestamps"]]
    assert "Multitasking" in pack["timestamp_audit"]["ungrounded_topics"]


def test_title_keyword_matching_is_disabled_in_strict_mode():
    # No cue markers anywhere, but the titles do appear in the transcript.
    notes = """# 📘 Operating Systems

## ⚙️ Multiprogramming
- It keeps the CPU busy.

## ⚙️ Multitasking
- It gives every process a time slice.
"""
    strict = _pack(notes, strict=True)
    assert [item["start_seconds"] for item in strict["timestamps"]] == [0]  # intro row only
    assert strict["timestamp_audit"]["ungrounded_topics"] == ["Multiprogramming", "Multitasking"]
    assert strict["timestamp_audit"]["points_without_cue"] == 2

    legacy = _pack(notes, strict=False)
    assert len(legacy["timestamps"]) > 1
    assert legacy["timestamp_mode"] == "keyword"


def test_rebuild_keeps_strict_grounding():
    from utils.study_pack import rebuild_study_pack_content_map

    pack = _pack(CUE_NOTES)
    rebuilt = rebuild_study_pack_content_map(pack)
    assert 225 not in [item["start_seconds"] for item in rebuilt["timestamps"]]
    assert [item["start_seconds"] for item in rebuilt["timestamps"]] == [
        item["start_seconds"] for item in pack["timestamps"]
    ]


MARKED_TRANSCRIPT = (
    "[⏱ 00:00] Today we look at process scheduling. "
    "[⏱ 00:40] Multiprogramming keeps the CPU busy with several processes in memory. "
    "[⏱ 01:05] A process runs until it asks for input output. "
    "[⏱ 02:07] Multitasking gives every process a fixed time slice. "
    "[⏱ 03:12] The scheduler picks the next process from the ready queue."
)


def test_degraded_notes_keep_their_timestamps(monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("no key")

    monkeypatch.setattr(ai_service, "_generate_with_fallback", explode)

    metadata = {}
    notes = ai_service.generate_notes(MARKED_TRANSCRIPT, "2-4 pages", metadata=metadata)
    assert metadata["degraded"] is True

    # Every bullet keeps the cue it came from, so a degraded pack is still timed.
    assert "[00:40]" in notes
    assert "[02:07]" in notes
    assert "<!-- lectra-start:" in notes

    segments = [
        {"start_seconds": 0.0, "text": "Today we look at process scheduling"},
        {"start_seconds": 40.0, "text": "Multiprogramming keeps the CPU busy with several processes in memory"},
        {"start_seconds": 65.0, "text": "A process runs until it asks for input output"},
        {"start_seconds": 127.0, "text": "Multitasking gives every process a fixed time slice"},
        {"start_seconds": 192.0, "text": "The scheduler picks the next process from the ready queue"},
    ]
    pack = parse_notes_to_study_pack(
        notes, "abcdefghijk", duration=240, transcript_segments=segments, strict_timestamps=True
    )

    assert pack["timestamp_audit"]["points_without_cue"] == 0
    assert pack["timestamp_audit"]["ungrounded_topics"] == []
    # Every section the fallback writes is grounded on a real caption boundary:
    # each lectra-start cue must appear in the pack's timestamps.
    cues = {
        int(minutes) * 60 + int(seconds)
        for minutes, seconds in re.findall(r"lectra-start:\s*(\d{1,2}):(\d{2})", notes)
    }
    grounded = {item["start_seconds"] for item in pack["timestamps"]}
    assert cues <= grounded
    assert len(grounded) >= 2
    assert "The scheduler picks the next process from the ready queue" in notes


def test_quoted_bullets_do_not_leak_a_closing_quote_into_the_quiz():
    """The notes quote the lecturer, so every bullet ends with a quote mark."""
    from utils import study_pack

    topics = [{
        "title": "Scheduling",
        "key_points": [
            '"Scheduling is just the operating system deciding which runnable process gets the CPU next."',
            '"And that switch is not free, it costs actual time, so you cannot switch too often."',
        ],
    }, {
        "title": "Paging",
        "key_points": [
            '"Memory is split into fixed size frames."',
            '"The TLB caches recent translations, and on a TLB miss you walk the page table."',
        ],
    }]

    quiz = study_pack._build_quiz_questions("", topics)
    assert quiz
    for question in quiz:
        for option in question["options"]:
            assert not option.endswith('"'), option
        assert not question["explanation"].endswith('"'), question["explanation"]


def test_bullet_cleanup_drops_quotes_plugs_and_repeats():
    """What a student notices: stray quote marks, a subscribe plea, a repeated line."""
    from services import ai as ai_service

    notes = (
        "# 📘 Schema\n\n## 🏗️ Three Schema\n"
        '- "First sentence about the schema." [00:10]\n'
        '- "please subscribe my channel and press the bell button" [00:12]\n'
        '- "We are hiding this thing from the user." [03:10]\n'
        '- "We are hiding this thing from the user." [03:10]\n'
        '- "A different sentence about views." [04:00]\n'
    )

    cleaned = ai_service._clean_note_bullets(notes)

    assert '"' not in cleaned
    assert "subscribe" not in cleaned
    assert cleaned.count("We are hiding this thing") == 1
    assert "A different sentence about views. [04:00]" in cleaned
    assert "First sentence about the schema. [00:10]" in cleaned


def test_audit_counts_the_bullets_the_student_sees():
    from utils import study_pack

    notes = "## 🏗️ Topic\n- one two three [00:10]\n- four five six [00:20]\n- a line with no cue\n"
    audit = study_pack._audit_timestamp_grounding([{"title": "Topic"}], [], None, notes)

    assert audit["points_total"] == 3
    assert audit["points_with_cue"] == 2
    assert audit["points_without_cue"] == 1


def test_a_mistyped_cue_is_put_back_on_the_caption_its_words_are_on():
    """A long lecture makes the model mistype a cue; the words are the authority."""
    from utils import study_pack

    segments = [
        {"start_seconds": 72.0, "text": "age is 20, i am taking it just for an example."},
        {"start_seconds": 83.0, "text": "put it in a 2 dimensional table where i have columns"},
    ]
    notes = "- age is 20, i am taking it just for an example. [00:12]\n"

    fixed = study_pack.resnap_note_cues(notes, segments)

    assert fixed.strip() == "- age is 20, i am taking it just for an example. [01:12]"


def test_a_bullet_with_no_matching_caption_keeps_its_cue():
    from utils import study_pack

    segments = [{"start_seconds": 12.0, "text": "completely unrelated words about networks"}]
    notes = "- nothing here matches the captions at all [00:12]\n"

    assert study_pack.resnap_note_cues(notes, segments) == notes
