"""Written notes: the summary must be the lecture's, checked point by point."""

import pytest

from prompts.written import PROMPT_VERSION, WRITTEN_NOTES_PROMPT
from utils.notes_grounding import audit_written_notes

TRANSCRIPT = "\n".join([
    "[⏱ 00:00] Hello friends, welcome to Gate Smashers. The topic is three level of abstraction in DBMS.",
    "[⏱ 00:35] schema means structure, structure means the data we are storing.",
    "[⏱ 00:44] that data is of any student's data, faculty's data, or Flipkart, Amazon is saving our data.",
    "[⏱ 01:15] i put it in a table, table means put it in a 2 dimensional table where i have columns, roll number, name and age.",
    "[⏱ 01:31] here is my row means we are talking about relational database, where we store data in table form.",
    "[⏱ 01:52] roll number is an integer, 2 byte, 4 byte.",
    "[⏱ 02:06] Now here are 3 levels external schema, conceptual level, physical level which we also called internal level.",
    "[⏱ 02:21] this concept came in 1970, the main motive is data independence.",
    "[⏱ 02:41] the user should not know where the data is stored.",
    "[⏱ 03:02] we are hiding this thing from the user.",
    "[⏱ 03:16] Gmail stores our mails and photos, nobody knows the exact location.",
])

GOOD_NOTES = """# 📘 Three level of abstraction in DBMS

### 📌 Overview
> "Hello friends, welcome to Gate Smashers. The topic is three level of abstraction in DBMS." [00:00]

## 🗂️ Meaning of schema
- **Schema**: the structure of the data being stored. [00:35]
- **Table**: a two-dimensional grid with columns like roll number, name and age. [01:15]
- **Example**: Flipkart and Amazon save our data in this structure. [00:44]
- A roll number is an integer that takes two or four bytes. [01:52]

## 🏗️ Three schema architecture
- The three levels are external schema, conceptual level and physical level, also called internal level. [02:06]
- The concept came in 1970 with the main motive of data independence. [02:21]
- **Data abstraction**: the user does not know where the data is stored. [02:41]
- **Example**: Gmail stores mails and photos without telling the user the exact location. [03:16]
"""


def test_the_prompt_asks_for_written_notes_grounded_in_the_lecture():
    assert PROMPT_VERSION.startswith("WRITTEN_NOTES_v")
    assert "ONE IDEA PER POINT" in WRITTEN_NOTES_PROMPT
    assert "If the lecture skipped something" in WRITTEN_NOTES_PROMPT
    assert "{transcript}" in WRITTEN_NOTES_PROMPT
    assert "{target_pages}" in WRITTEN_NOTES_PROMPT
    # The old extractive brief must not leak into the written one.
    assert "KEEP THE LECTURER'S SENTENCES" not in WRITTEN_NOTES_PROMPT


def test_a_faithful_set_of_notes_passes_the_grounding_check():
    audit = audit_written_notes(GOOD_NOTES, TRANSCRIPT)

    assert audit["ok"] is True, audit["defects"]
    assert audit["points_total"] == 8
    assert audit["points_grounded"] == 8


def test_an_invented_definition_is_a_defect_not_a_warning():
    notes = GOOD_NOTES + "- **Two-phase commit**: a protocol that guarantees atomic transactions across servers. [02:41]\n"

    audit = audit_written_notes(notes, TRANSCRIPT)

    assert audit["ok"] is False
    kinds = {defect["kind"] for defect in audit["defects"]}
    assert "term_not_in_lecture" in kinds


def test_an_invented_number_is_a_defect():
    notes = GOOD_NOTES.replace(
        "A roll number is an integer that takes two or four bytes.",
        "A roll number is an integer that takes 16 bytes.",
    )

    audit = audit_written_notes(notes, TRANSCRIPT)

    assert audit["ok"] is False
    assert any(defect["kind"] == "number_not_in_lecture" for defect in audit["defects"])


def test_a_point_the_lecture_does_not_support_is_reported_as_drifting():
    notes = GOOD_NOTES + (
        "- Normalisation removes redundancy by splitting tables into third normal form. [03:02]\n"
    )

    audit = audit_written_notes(notes, TRANSCRIPT)

    assert audit["ok"] is False
    assert any(defect["kind"] == "drifts_from_lecture" for defect in audit["defects"])


def test_a_point_without_a_cue_is_a_defect():
    notes = GOOD_NOTES + "- The lecture ends here.\n"

    audit = audit_written_notes(notes, TRANSCRIPT)

    assert audit["ok"] is False
    assert any(defect["kind"] == "no_cue" for defect in audit["defects"])


def test_extractive_mode_is_still_available_behind_the_flag(monkeypatch):
    from services import ai

    captured = {}

    def fake_generate(prompt, metadata=None, **kwargs):
        captured["prompt"] = prompt
        return "# 📘 T\n\n## 🗂️ A\n- a line [00:01]\n"

    monkeypatch.setattr(ai, "_generate_with_fallback", fake_generate)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    ai.generate_notes(TRANSCRIPT, "2-4 pages", metadata={}, mode="extractive")
    assert "<extractive_writing_rules>" in captured["prompt"]

    ai.generate_notes(TRANSCRIPT, "2-4 pages", metadata={}, mode="written")
    assert "<writing_rules>" in captured["prompt"]
    assert "<extractive_writing_rules>" not in captured["prompt"]


def test_written_mode_runs_the_grounding_audit_and_reports_it(monkeypatch):
    from services import ai

    def fake_generate(prompt, metadata=None, **kwargs):
        return GOOD_NOTES + "- **Two-phase commit**: a protocol for atomic transactions. [02:41]\n"

    monkeypatch.setattr(ai, "_generate_with_fallback", fake_generate)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    metadata = {}
    ai.generate_notes(TRANSCRIPT, "2-4 pages", metadata=metadata, mode="written")

    assert metadata["notes_mode"] == "written"
    assert metadata["grounding_ok"] is False
    assert metadata["grounding_audit"]["defect_count"] >= 1
