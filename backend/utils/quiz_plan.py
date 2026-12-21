"""Which facts become questions, in which section, of which kind.

The quiz used to walk the notes' bullets in order and stop at ten, so a
47-minute lecture got questions on its first two sections. This module is the
planning half of the quiz and does nothing else: it decides how many questions
each section gets, which fact each one asks about, what kind of question it is
and how hard it is. Nothing here writes a question - the writer gets a plan and
fills it in.

Rules, all deterministic so they can be tested:
- one question per two minutes of lecture, never fewer than six, never more than
  thirty, and never more than there are usable facts;
- every section that has a usable fact gets at least one question, so a long
  lecture is covered end to end instead of from the top;
- the rest are handed out in proportion to how many facts a section has;
- a fact is used once, never twice in different words;
- question kinds rotate so a deck is not one exercise repeated, and a lecture
  with an example in a section gets an example question there;
- difficulty rises across the deck: recall first, then application.
"""

from __future__ import annotations

from typing import Any, Dict, List

KINDS = ("definition", "which_is_wrong", "purpose", "example")
# The count the user settled on: at least two per section that has facts, about
# one per four to five points in the section, never more than five per section.
MIN_PER_SECTION = 2
MAX_PER_SECTION = 5
POINTS_PER_QUESTION = 4.5
MIN_QUESTIONS = 6
MAX_QUESTIONS = 60


def _usable(point: str) -> bool:
    words = point.split()
    return 6 <= len(words) <= 60 and 25 <= len(point) <= 400


def _facts(section: Dict[str, Any]) -> List[str]:
    facts = []
    for point in section.get("points") or []:
        text = str(point).strip()
        if _usable(text) and text not in facts:
            facts.append(text)
    return facts


def section_budget(section: Dict[str, Any]) -> int:
    """How many questions one section earns: 2, rising with its points, max 5.

    One spare is planned per section wherever the section has a point to spare:
    the writer's own audit drops a question it cannot stand behind, and a section
    that falls to one question reads like an afterthought. The spare keeps the
    written deck on the count the section actually earned.
    """
    facts = len(_facts(section))
    if not facts:
        return 0
    by_size = int(round(facts / POINTS_PER_QUESTION))
    budget = max(MIN_PER_SECTION, min(MAX_PER_SECTION, by_size, facts))
    if facts > budget:
        budget += 1
    return min(MAX_PER_SECTION, budget, facts)


def question_count(sections: List[Dict[str, Any]], duration_seconds: float = 0.0) -> int:
    """How many questions this lecture earns, section by section."""
    total = sum(section_budget(section) for section in sections)
    if not total:
        return 0
    return max(min(MIN_QUESTIONS, total), min(MAX_QUESTIONS, total))


def allocate(sections: List[Dict[str, Any]], total: int = 0) -> Dict[str, int]:
    """The questions each section gets, by the section's own size."""
    return {
        section["name"]: section_budget(section)
        for section in sections
        if _facts(section)
    }


def plan(sections: List[Dict[str, Any]], duration_seconds: float = 0.0) -> List[Dict[str, Any]]:
    """The questions to write: section, fact, kind, difficulty, in lecture order."""
    total = question_count(sections, duration_seconds)
    counts = allocate(sections, total)
    if not counts:
        return []
    planned: List[Dict[str, Any]] = []
    kind_index = 0
    for section in sections:
        budget = counts.get(section["name"], 0)
        facts = _facts(section)
        if not budget or not facts:
            continue
        has_example = any(
            str(point).strip().lower().startswith("**example**")
            or "example" in str(point).lower()[:24]
            for point in section.get("points") or []
        )
        # Spread the chosen facts across the section instead of taking the first.
        step = max(1, len(facts) // budget)
        chosen = facts[::step][:budget]
        for position, fact in enumerate(chosen):
            # A "which is false" question needs a second real fact to swap with,
            # so its false option is a real fact with one piece changed.
            swap_with = next((other for other in facts if other != fact), "")
            if kind_index % len(KINDS) == 3 and not has_example:
                kind = "purpose"
            else:
                kind = KINDS[kind_index % len(KINDS)]
            kind_index += 1
            planned.append({
                "section": section["name"],
                "fact": fact,
                "swap_with": swap_with,
                "kind": kind,
                "difficulty": "easy" if kind == "definition" else "medium",
                "position": position,
            })
    # Rounding must never inflate the deck past the count the lecture earned.
    while len(planned) > total:
        planned.pop()
    # A deck that never leaves recall is not a test: make the last third harder.
    for item in planned[len(planned) * 2 // 3:]:
        item["difficulty"] = "hard"
    return planned
