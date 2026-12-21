"""The quiz must cover the whole lecture, not its first two sections."""

from utils.quiz_plan import MAX_QUESTIONS, MIN_QUESTIONS, plan, question_count


def _sections(count, points_each=10):
    return [
        {
            "name": f"Section {index}",
            "points": [
                f"point {index}-{n} about the topic in enough words to count"
                for n in range(points_each)
            ],
        }
        for index in range(count)
    ]


def test_a_long_lecture_gets_questions_from_every_section():
    sections = _sections(12)

    planned = plan(sections, duration_seconds=47 * 60)

    assert len({item["section"] for item in planned}) == 12
    assert MIN_QUESTIONS <= len(planned) <= MAX_QUESTIONS


def test_the_count_scales_with_the_lecture():
    short = question_count(_sections(4), duration_seconds=15 * 60)
    long = question_count(_sections(12), duration_seconds=47 * 60)

    assert MIN_QUESTIONS <= short < long <= MAX_QUESTIONS


def test_no_fact_is_asked_twice():
    planned = plan(_sections(12), duration_seconds=47 * 60)

    facts = [item["fact"] for item in planned]
    assert len(facts) == len(set(facts))


def test_kinds_and_difficulty_are_mixed():
    planned = plan(_sections(12), duration_seconds=47 * 60)

    assert len({item["kind"] for item in planned}) >= 3
    assert len({item["difficulty"] for item in planned}) >= 2


def test_an_empty_lecture_gets_no_quiz():
    assert plan([], duration_seconds=600) == []
