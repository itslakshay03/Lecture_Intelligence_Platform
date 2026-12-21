"""A written quiz must survive its own audit before it is published."""

import json

from utils.quiz_writer import (
    align_kind,
    audit_questions,
    balance_letters,
    parse_questions,
)


SECTION_TEXT = {
    "External Schema": "external schema means the view level that shows data to the user",
    "Physical Schema": "physical schema means where the data is stored on hard disks",
}
SECTION_FACTS = {
    "External Schema": ["external schema means the view level that shows data to the user"],
    "Physical Schema": ["physical schema means where the data is stored on hard disks"],
}


def _question(**overrides):
    question = {
        "id": "q-1",
        "kind": "definition",
        "section": "External Schema",
        "stem": "What decides how data is shown to the user?",
        "options": [
            "The view level",
            "The storage layer",
            "The network layer",
            "The security layer",
        ],
        "correct_index": 0,
        "explanation": "A is right because the view level shows data. B, C and D describe other layers.",
    }
    question.update(overrides)
    return question


def test_a_question_whose_explanation_names_letters_is_not_rotated():
    question = _question(explanation="A is right because the view level shows data. B, C and D are other layers.")

    balanced = balance_letters([question])

    assert balanced[0]["options"][0] == "The view level"
    assert balanced[0]["correct_index"] == 0


def test_a_clean_question_passes():
    audit = audit_questions([_question()], SECTION_TEXT, SECTION_FACTS)

    assert audit["ok"] is True, audit["defects"]


def test_a_distractor_the_lecture_states_about_the_same_thing_is_a_defect():
    question = _question(options=[
        "The view level",
        "External schema means the view level that shows data to the user",
        "The network layer",
        "The security layer",
    ])

    audit = audit_questions([question], SECTION_TEXT, SECTION_FACTS)

    assert audit["ok"] is False
    assert any(defect["kind"] == "distractor_is_true" for defect in audit["defects"])


def test_a_stem_that_names_the_section_as_the_subject_is_a_defect():
    question = _question(stem="Which of these statements about External Schema is true?")

    audit = audit_questions([question], SECTION_TEXT, SECTION_FACTS)

    assert any(defect["kind"] == "stem_names_section" for defect in audit["defects"])


def test_an_answer_that_towers_over_the_others_is_a_defect():
    question = _question(options=[
        "The view level that decides exactly how every piece of data is shown to every user of the system",
        "The storage layer",
        "The network layer",
        "The security layer",
    ])

    audit = audit_questions([question], SECTION_TEXT, SECTION_FACTS)

    assert any(defect["kind"] in {"length_tell", "uneven_options"} for defect in audit["defects"])


def test_answer_letters_are_spread_across_the_deck():
    questions = [
        _question(id=f"q-{index}", explanation="This is the reason the answer is what it is, stated plainly.")
        for index in range(8)
    ]

    balanced = balance_letters(questions)

    assert sorted({question["correct_index"] for question in balanced}) == [0, 1, 2, 3]


def test_the_writer_reads_json_inside_a_fence():
    payload = {"questions": [_question()]}
    text = "```json\n" + json.dumps(payload) + "\n```"

    assert parse_questions(text)[0]["id"] == "q-1"


def test_the_answer_letter_travels_with_its_option_when_the_deck_is_rotated():
    options = ["Alpha fact", "Bravo fact", "Charlie fact", "Delta fact"]
    questions = [
        {
            "id": f"q-{index}",
            "kind": "definition",
            "section": "S",
            "stem": "Which one?",
            "options": list(options),
            "correct_index": 1,
            "explanation": "B is right because bravo fact holds. A, C and D are other things entirely.",
        }
        for index in range(4)
    ]

    balanced = balance_letters(questions)

    for index, question in enumerate(balanced):
        marked = question["options"][question["correct_index"]]
        assert marked == "Bravo fact", f"q-{index} lost its answer in the rotation"
        letter = chr(65 + question["correct_index"])
        assert f"{letter} is right" in question["explanation"]
        assert question["explanation"].count(letter) == 1


def test_rotating_twice_changes_nothing():
    questions = [
        {
            "id": f"q-{index}",
            "kind": "definition",
            "section": "S",
            "stem": "Which one?",
            "options": ["Alpha fact", "Bravo fact", "Charlie fact", "Delta fact"],
            "correct_index": 2,
            "explanation": "C is right because charlie fact holds. A, B and D are other things entirely.",
        }
        for index in range(4)
    ]

    once = balance_letters([dict(question) for question in questions])
    twice = balance_letters(once)

    assert [question["options"] for question in once] == [question["options"] for question in twice]
    assert [question["correct_index"] for question in once] == [question["correct_index"] for question in twice]


def test_an_explanation_that_lists_its_own_answer_as_wrong_is_a_defect():
    question = _question(explanation=(
        "D is right because the notes call the three goals the CIA Triad. "
        "A, B and D mention other governance terms."
    ), correct_index=3)

    audit = audit_questions([question], SECTION_TEXT, SECTION_FACTS)

    assert any(defect["kind"] == "marked_letter_listed_as_wrong" for defect in audit["defects"])


def test_a_which_is_wrong_badge_never_sits_on_a_question_that_asks_for_the_right_one():
    question = {
        "id": "q-1",
        "kind": "which_is_wrong",
        "section": "S",
        "stem": "Which core functions belong to the NIST Cybersecurity framework?",
        "options": ["Identify, protect, detect, respond, recover", "Other", "Other two", "Other three"],
        "correct_index": 0,
        "explanation": "A is right because the framework names those five. B, C and D are other lists.",
    }

    assert align_kind(question)["kind"] == "definition"


def test_a_question_that_asks_for_the_false_statement_is_badged_as_one():
    question = {
        "id": "q-1",
        "kind": "definition",
        "section": "S",
        "stem": "Which statement about IAM is incorrect?",
        "options": ["A true one", "Another", "Another one", "The false one"],
        "correct_index": 3,
        "explanation": "D is false because it swaps two roles. A, B and C are true.",
    }

    assert align_kind(question)["kind"] == "which_is_wrong"
