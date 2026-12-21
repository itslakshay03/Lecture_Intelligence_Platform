"""Writing and checking the multiple-choice questions.

utils/quiz_plan.py decides what to ask about; this module asks a model to write
the question, then checks the result before it can reach a student:

- the stem must not name the section, or the answer is given away;
- the correct option must be supported by the lecture's own text;
- a distractor must NOT be supported by it: a wrong option the lecture actually
  says is worse than a weak one;
- the options must be four, distinct, and not give themselves away by length;
- the explanation must say why the others are wrong, not only why the right one
  is right.

Every failure is a defect, and a deck with a defect is not published.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

PROMPT_VERSION = "QUIZ_WRITER_v1_0"

_BANNED = ("all of the above", "none of the above", "both a and b")
# Words that only appear when the model is thinking to itself. If one of these is
# in the explanation, the question is not published: an answer key is read by a
# student, and deliberation in it destroys trust in every other line.
_DELIBERATION = (
    "let's", "let us", "wait", "re-evaluate", "reevaluate", "reassess",
    "per instructions", "per the instructions", "rule 4a", "rule 4", "rule 5",
    "the instructions", "as instructed", "to ensure exact compliance",
    "i need to", "i will", "i should", "okay,", "actually, let", "hmm",
    "let me", "going with", "final answer:", "the prompt",
)
_STOP = {
    "the", "and", "for", "with", "that", "this", "these", "those", "from", "into",
    "about", "their", "there", "then", "than", "they", "them", "when", "where",
    "have", "has", "had", "does", "doing", "your", "will", "would", "should",
    "could", "being", "been", "also", "very", "much", "many", "some", "such",
    "only", "just", "like", "made", "make", "used", "using", "each", "every",
    "other", "another", "same", "more", "most", "which", "while", "what", "who",
    "because", "before", "after", "between", "under", "over", "through",
    "without", "within", "means", "mean", "called", "known", "actually",
    "level", "levels", "type", "types", "step", "steps", "thing", "things",
    "point", "points", "part", "parts", "way", "ways", "case", "cases", "kind",
    "kinds", "form", "forms", "give", "gives", "given", "take", "takes",
    "come", "comes", "goes", "going", "keep", "keeps", "held", "hold", "holds",
    "show", "shows", "shown", "say", "says", "said", "tell", "tells", "told",
    "know", "knows", "want", "wants", "need", "needs", "able", "whether",
    "however", "therefore", "instead", "always", "never", "often", "sometimes",
    "usually", "really", "quite", "rather", "used", "use", "uses", "using",
}

WRITER_PROMPT = r"""You write exam-style multiple-choice questions from a student's own lecture notes.
The notes below are the whole source. Nothing outside them exists for this quiz.

<the_one_rule>
Every fact in every question - the correct answer and every wrong answer - must come from the
notes. A question that needs outside knowledge is wrong. A distractor that is actually true
according to the notes is worse than a weak distractor: it makes the question unanswerable.
</the_one_rule>

<writing_rules>
1. THE STEM NEVER NAMES THE SECTION. "Which statement about Resource Provisioning is true?" gives
   the answer away, and so does "Which of these is false about the three levels of schema
   architecture?" - that is the section's own name. Ask about the thing itself: "What does the
   cloud system do immediately after a resource request is received?", "Which of these is NOT a
   level of database abstraction?". If the section name is "External Schema", never write
   "external schema" in the stem; write "the level that decides what the user sees".
2. ONE question per item in the plan, of the kind the plan asks for:
   - definition: what does X mean, or which statement defines X.
   - which_is_wrong: three statements are true and one is false.
   - purpose: why is X used, what does it achieve, what happens next.
   - example: built on the lecturer's own example, with its details.
3. FOUR options, exactly one correct. Spread the correct letter across the deck: over eight
   questions A, B, C and D should each come up about twice, never four times on one letter.
4. DISTRACTORS come from the same part of the lecture as the answer and are near-misses: a
   neighbouring concept, the same idea with one detail changed, a plausible mix-up a student
   would actually make (static against dynamic provisioning, resource discovery against resource
   selection). Never a statement about a different topic, and never something the notes say
   about the same thing as the answer.

4a. FOR A "WHICH IS FALSE" QUESTION, THE FALSE OPTION IS A REAL FACT WITH ONE PIECE SWAPPED.
   Never invent a phrase like "the architectural schema", and never write an absurd option
   ("the company permanently deletes all its databases"). The plan gives you `swap_with`: a
   second fact from the same section. Build the false option by swapping one piece between the
   two facts - give it the wrong subject, the wrong role, or attach the right definition to the
   wrong term:
     - give one level another level's job: "The physical level decides how data is shown to the
       user" (that is the external level's job);
     - attach the right definition to the wrong term: "Data independence means the user works
       with data without knowing where it is stored" (that is data abstraction);
     - swap two items of a list the lecturer gave: "the steps are resource discovery, resource
       request, resource selection".
   The student must be able to rule it out only by knowing which thing does what, never by
   noticing an unfamiliar word.
5. A DISTRACTOR MUST BE BELIEVABLE. Something a student who half-studied would actually
   consider: a neighbouring fact, a swapped role, a definition attached to the wrong term. Never
   absurd ("faculty act as database administrators", "students check hard disk file sizes"), and
   never a statement no one would make. If you would not hesitate between it and the answer for a
   second, it is not a distractor.
5a. ALL FOUR OPTIONS MUST HAVE THE SAME SHAPE. If three of them read "X forms one part of the
   three levels", the fourth reads the same way. An option that is the only one of its shape is
   the answer without knowing anything.
6. OPTIONS MUST LOOK ALIKE. Similar length, similar grammar, no option that is longer and more
   specific than the rest, because that tells the student which one is right.
6. Never "all of the above" or "none of the above". Never "both A and B".
7. The explanation is two sentences: why the correct option is right, and why each wrong one is
   wrong. Refer to them by letter.
8. No invented numbers, names or examples. If the notes do not give a number, do not ask for one.
</writing_rules>

<plan>
{plan}
</plan>

<notes>
{notes}
</notes>

<output>
Return JSON only:
{"questions": [{"id": "q-1", "kind": "definition", "difficulty": "easy", "section": "<section name>",
  "stem": "...", "options": ["...", "...", "...", "..."], "correct_index": 0,
  "explanation": "A is right because ... B is wrong because ... C ... D ..."}]}
</output>
"""


def _content_words(text: str) -> List[str]:
    words = re.findall(r"[a-z0-9][a-z0-9'\-]*", text.casefold().replace("-", " "))
    return [word for word in words if len(word) > 3 and word not in _STOP]


def _supported(option: str, source: str, threshold: float = 0.6) -> bool:
    """True when most of the option's content words are in the source text."""
    words = _content_words(option)
    if not words:
        return True
    hits = sum(1 for word in words if word in source)
    return hits / len(words) >= threshold


def _signature(option: str) -> str:
    """A rough shape for an option: opening word class and length band."""
    words = option.split()
    if not words:
        return "empty"
    first = words[0].lower().strip(",")
    if first in {"to", "the", "a", "an", "it", "they", "both", "all"}:
        opener = first
    elif first.endswith("ing"):
        opener = "ing"
    elif first.endswith("s") and len(words) > 2:
        opener = "verb-s"
    else:
        opener = "noun"
    band = "short" if len(words) <= 5 else ("mid" if len(words) <= 12 else "long")
    return f"{opener}:{band}"


def _overlap(left: str, right: str) -> float:
    a = set(_content_words(left))
    b = set(_content_words(right))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


_DANGLING = {"to", "and", "or", "the", "a", "an", "of", "with", "for", "in", "on", "by", "as"}


def audit_questions(
    questions: List[Dict[str, Any]],
    section_text: Dict[str, str],
    section_facts: Optional[Dict[str, List[str]]] = None,
    planned_facts: Optional[Dict[str, str]] = None,
    duration_hint: str = "",
) -> Dict[str, Any]:
    """Checks a written deck the way a marker would, and reports every defect."""
    defects: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    for question in questions or []:
        stem = str(question.get("stem") or "").strip()
        options = [str(option).strip() for option in question.get("options") or []]
        section = str(question.get("section") or "").strip()
        correct = question.get("correct_index")
        kind = str(question.get("kind") or "")
        source = " ".join(section_text.values()).casefold()
        # A distractor is only "accidentally true" when the lecture says that
        # same thing about the same subject: its own section's facts. A true
        # statement about a different section is a legitimate wrong answer.
        own = " ".join(
            (section_facts or {}).get(section, section_text.get(section, ""))
        ).casefold()

        if len(options) != 4:
            defects.append({"id": question.get("id"), "kind": "option_count", "detail": f"{len(options)} options"})
            continue
        if not isinstance(correct, int) or not 0 <= correct < 4:
            defects.append({"id": question.get("id"), "kind": "no_answer", "detail": "correct_index is missing"})
            continue
        if kind == "which_is_wrong" and any(
            _overlap(options[correct], fact) >= 0.9
            for fact in (section_facts or {}).get(section, [])
        ):
            defects.append({
                "id": question.get("id"),
                "kind": "false_option_is_true",
                "detail": options[correct][:100],
            })
        if len({option.casefold() for option in options}) != 4:
            defects.append({"id": question.get("id"), "kind": "duplicate_options", "detail": "two options are the same"})

        for left in range(4):
            for right in range(left + 1, 4):
                if _overlap(options[left], options[right]) >= 0.6:
                    defects.append({
                        "id": question.get("id"),
                        "kind": "options_are_synonyms",
                        "detail": f"{options[left][:40]} / {options[right][:40]}",
                    })

        # The tell is three options sharing a shape and the answer alone in another.
        shapes = [_signature(option) for option in options]
        others_shapes = [shape for index, shape in enumerate(shapes) if index != correct]
        if len(set(others_shapes)) == 1 and shapes[correct] != others_shapes[0]:
            defects.append({
                "id": question.get("id"),
                "kind": "answer_shape_is_unique",
                "detail": f"{shapes[correct]} vs {shapes}",
            })

        # The stem must not name the section it is testing. One shared word is
        # fine ("schema" in a question about what a schema is); the whole section
        # name in the stem is the giveaway.
        section_words = [word for word in re.findall(r"[a-z]{4,}", section.casefold()) if word not in _STOP]
        # The giveaway is the section's own name in the stem, not a shared word.
        section_phrase = " ".join(re.findall(r"[a-z0-9]+", section.casefold())).strip()
        named = bool(section_phrase) and section_phrase in " ".join(
            re.findall(r"[a-z0-9]+", stem.casefold())
        )
        attribution = bool(re.match(r"(?i)^(which|what)\b.*\babout\b", stem))
        if named and attribution:
            defects.append({"id": question.get("id"), "kind": "stem_names_section", "detail": section})

        for index, option in enumerate(options):
            words = option.split()
            if words and words[-1].casefold().strip(".,") in _DANGLING:
                defects.append({
                    "id": question.get("id"),
                    "kind": "option_truncated",
                    "detail": option[-40:],
                })
                break

        fact = (planned_facts or {}).get(str(question.get("id")), "")
        if fact and kind != "which_is_wrong":
            scores = [_overlap(option, fact) for option in options]
            best = max(range(4), key=lambda index: scores[index])
            if best != correct and scores[best] > scores[correct] + 0.15:
                defects.append({
                    "id": question.get("id"),
                    "kind": "answer_is_not_the_fact",
                    "detail": f"marked {chr(65 + correct)} ({scores[correct]:.2f}) but "
                    f"{chr(65 + best)} matches the fact better ({scores[best]:.2f})",
                })

        # The right answer must be in the lecture; a wrong answer must not be.
        if not _supported(options[correct], source, 0.5):
            defects.append({
                "id": question.get("id"),
                "kind": "answer_not_in_lecture",
                "detail": options[correct][:100],
            })
        for index, option in enumerate(options):
            if index == correct:
                continue
            # In a "which statement is wrong" question the wrong options are
            # meant to be true; everywhere else a true distractor is a defect.
            # Only a claim can be "accidentally true": a one-word option that
            # names a concept is a wrong answer to this question, not a defect.
            if (
                kind != "which_is_wrong"
                and len(option.split()) >= 6
                and any(
                    _overlap(option, fact) >= 0.85
                    for fact in (section_facts or {}).get(section, [])
                )
            ):
                defects.append({
                    "id": question.get("id"),
                    "kind": "distractor_is_true",
                    "detail": option[:100],
                })
            if any(phrase in option.casefold() for phrase in _BANNED):
                defects.append({"id": question.get("id"), "kind": "banned_option", "detail": option[:60]})

        # Length tell: the longest option being the answer is the giveaway.
        lengths = [len(option.split()) for option in options]
        others = [length for index, length in enumerate(lengths) if index != correct]
        if (
            lengths[correct] > 1.4 * (sum(others) / len(others))
            and lengths[correct] - max(others) >= 3
        ):
            defects.append({
                "id": question.get("id"),
                "kind": "length_tell",
                "detail": f"answer {lengths[correct]} words vs others {others}",
            })
        if max(lengths) > 3 * max(1, min(lengths)):
            defects.append({"id": question.get("id"), "kind": "uneven_options", "detail": str(lengths)})

        explanation = str(question.get("explanation") or "")
        lowered_explanation = explanation.casefold()
        leaked = [phrase for phrase in _DELIBERATION if phrase in lowered_explanation]
        if leaked:
            defects.append({
                "id": question.get("id"),
                "kind": "explanation_is_deliberation",
                "detail": ", ".join(leaked[:3]),
            })
        named = re.search(r"\b([A-D])\b\s+is\s+(?:right|correct)", explanation)
        if named and ord(named.group(1)) - 65 != correct:
            defects.append({
                "id": question.get("id"),
                "kind": "explanation_disagrees",
                "detail": f"explanation names {named.group(1)}, answer is {chr(65 + correct)}",
            })
        # The marked letter must not also turn up in the list of wrong options:
        # "D is right because ... A, B and D are wrong" is what a deck looks like
        # when the letters did not travel with the options.
        marked_letter = chr(65 + correct)
        if len(re.findall(rf"\b{marked_letter}\b", explanation)) > 1:
            defects.append({
                "id": question.get("id"),
                "kind": "marked_letter_listed_as_wrong",
                "detail": explanation[:160],
            })
        # A which-is-wrong answer has to be contradicted by the lecture, not just
        # off-topic: its explanation has to talk about it, or the claim has to
        # carry the wording that makes a statement false.
        if kind == "which_is_wrong":
            first = re.split(r"(?<=\.)\s+", explanation.strip())[0]
            claim = options[correct]
            falsity = re.search(
                r"\b(?:not|never|cannot|can't|always|only|must|every|permanently|completely)\b",
                claim,
                re.IGNORECASE,
            )
            if not falsity and _overlap(claim, first) <= 0.05:
                defects.append({
                    "id": question.get("id"),
                    "kind": "false_option_not_contradicted",
                    "detail": claim[:120],
                })
        # Every wrong option has to be accounted for in the reasoning.
        named_letters = set(re.findall(r"\b([A-D])\b", explanation))
        for position in range(4):
            if position != correct and chr(65 + position) not in named_letters:
                defects.append({
                    "id": question.get("id"),
                    "kind": "explanation_skips_option",
                    "detail": f"option {chr(65 + position)} is never accounted for",
                })
        if len(explanation.split()) < 12:
            defects.append({"id": question.get("id"), "kind": "thin_explanation", "detail": explanation[:60]})

    constructions: List[str] = []
    for question in questions or []:
        options = question.get("options") or []
        correct = question.get("correct_index")
        if not isinstance(correct, int) or not 0 <= correct < len(options):
            continue
        signature = str(options[correct])
        if any(_overlap(signature, other) >= 0.7 for other in constructions):
            defects.append({
                "id": question.get("id"),
                "kind": "repeated_construction",
                "detail": signature[:80],
            })
        constructions.append(signature)

    # The answer letter must not always be the same one.
    letters = [question.get("correct_index") for question in questions or []]
    if len(letters) >= 4:
        commonest = max(set(letters), key=letters.count)
        if letters.count(commonest) > len(letters) * 0.5:
            # Presentation, not correctness: the answer is still right, it just
            # sits on the same letter often. Reported, never a reason to drop.
            warnings.append({
                "id": "deck",
                "kind": "answer_letter_clustering",
                "detail": f"{letters.count(commonest)} of {len(letters)} answers are option {chr(65 + commonest)}",
            })

    return {
        "questions": len(questions or []),
        "defects": defects,
        "warnings": warnings,
        "defect_count": len(defects),
        "ok": not defects,
    }


def parse_questions(text: str) -> List[Dict[str, Any]]:
    """Reads the writer's JSON answer, tolerating a fence around it."""
    text = re.sub(r"^```[a-z]*\s*", "", (text or "").strip())
    text = re.sub(r"\s*```$", "", text)
    data = json.loads(text)
    questions = data.get("questions") if isinstance(data, dict) else data
    return [question for question in questions or [] if isinstance(question, dict)]


REPAIR_PROMPT = r"""You are fixing specific defects in multiple-choice questions written from a lecture.

Fix ONLY the questions listed below, and only the defect named for each. Keep every other
question exactly as it is. Same rules as before: the stem must not name the section, options
must be four and alike in length, the correct answer must be in the notes, a distractor must
not be something the notes say about the same subject, and a "which is false" question must
build its false option by swapping a real fact (wrong subject, wrong role, or the right
definition attached to the wrong term), never by inventing a phrase.

<defects>
{defects}
</defects>

<questions>
{questions}
</questions>

<notes>
{notes}
</notes>

<output>
Return JSON only, in the same shape: {"questions": [...]} with one entry per question you fixed,
keeping its id.
</output>
"""


def _plan_block(items: List[Dict[str, Any]]) -> str:
    return json.dumps(
        [
            {
                "id": f"q-{index + 1}",
                "section": item["section"],
                "kind": item["kind"],
                "difficulty": item["difficulty"],
                "fact": item["fact"],
                "swap_with": item.get("swap_with", ""),
            }
            for index, item in enumerate(items)
        ],
        indent=1,
        ensure_ascii=False,
    )


def _notes_block(sections: List[Dict[str, Any]]) -> str:
    return "\n\n".join(
        f"## {section['name']}\n"
        + "\n".join(f"- {point}" for point in section.get("points") or [])
        for section in sections
    )


_LETTER_REF_RE = re.compile(
    r"(\b[Oo]ptions?\s+)([A-D])\b"
    r"|\b([A-D])\b(?=\s*(?:,|and\b|is\b|are\b|was\b|were\b|:|\)|\u2014|-|"
    r"mention|refer|describe|list|use|uses|wrong|false|true|right|correct|instead|"
    r"says|state|states|mix|mixes|define|defines|belong|belongs|come|comes))",
    re.IGNORECASE,
)


def _remap_letters(explanation: str, shift: int) -> str:
    """Moves the option letters in an explanation along with the options.

    Rotating ``options[shift:] + options[:shift]`` moves the option that was at
    index i to index i - shift, so a letter in the explanation has to move back
    by the same amount.
    """
    def _move(match):
        if match.group(2):
            return match.group(1) + chr(65 + (ord(match.group(2)) - 65 - shift) % 4)
        letter = match.group(3).upper()
        return chr(65 + (ord(letter) - 65 - shift) % 4)

    moved = _LETTER_REF_RE.sub(_move, explanation)
    return re.sub(
        r"\b[A-D]\b(?:\s*,?\s*(?:and\s+)?[A-D]\b)+",
        lambda match: _dedupe_list(match.group(0)),
        moved,
    )


def _dedupe_list(fragment: str) -> str:
    letters = re.findall(r"\b[A-D]\b", fragment)
    seen: List[str] = []
    for letter in letters:
        if letter not in seen:
            seen.append(letter)
    if len(seen) == 1:
        return seen[0]
    return ", ".join(seen[:-1]) + " and " + seen[-1]


def balance_letters(questions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rotates options so the correct answer is not always in the same place.

    The explanation is rotated with the options: an answer marked B explained by
    "C is correct" is the tell that makes a generated quiz feel fake.
    """
    for index, question in enumerate(questions or []):
        options = question.get("options")
        correct = question.get("correct_index")
        if not isinstance(options, list) or len(options) != 4 or not isinstance(correct, int):
            continue
        if not 0 <= correct < 4:
            continue
        # Rotate from the question as written, never from its rotated self: the
        # repair pass calls this again and a second rotation would double-shift
        # the answer letter away from its option.
        if "_base_options" not in question:
            question["_base_options"] = list(options)
            question["_base_correct"] = correct
            question["_base_explanation"] = question.get("explanation") or ""
        base = question["_base_options"]
        base_correct = question["_base_correct"]
        shift = (index % 4) - base_correct
        rotated = base[shift:] + base[:shift]
        question["options"] = rotated
        answer = base[base_correct]
        if rotated.count(answer) == 1:
            question["correct_index"] = rotated.index(answer)
        else:
            question["correct_index"] = (base_correct - shift) % 4
        explanation = question.get("_base_explanation") or ""
        if explanation:
            question["explanation"] = _remap_letters(explanation, shift)
    return questions


_FALSE_STEM_RE = re.compile(
    r"\b(?:is|are)\s+(?:false|incorrect|wrong)\b"
    r"|\bincorrectly\b"
    r"|\bwrongly\b"
    r"|\bwhich of the following is not\b",
    re.IGNORECASE,
)
# The writer capitalises the "NOT" in "which of the following is NOT a ...".
_FALSE_STEM_NOT_RE = re.compile(r"\bNOT\b")


def align_kind(question: Dict[str, Any]) -> Dict[str, Any]:
    """Makes the badge on a question match what the question actually asks.

    The plan decides the kind, but the writer sometimes asks for the right set
    where a "which is wrong" was planned. The stem is the truth; the badge has to
    follow it, or a student reads "which is wrong" over a question that is not.
    """
    stem = str(question.get("stem") or "")
    asks_for_false = bool(_FALSE_STEM_RE.search(stem) or _FALSE_STEM_NOT_RE.search(stem))
    kind = str(question.get("kind") or "")
    if asks_for_false and kind != "which_is_wrong":
        question["kind"] = "which_is_wrong"
    elif not asks_for_false and kind == "which_is_wrong":
        question["kind"] = "purpose" if stem.strip().lower().startswith("why") else "definition"
    return question


def _coverage(text: str, source: str) -> float:
    """The share of an option's content words that this section actually uses."""
    words = _content_words(text)
    if not words:
        return 1.0
    return sum(1 for word in words if word in source) / len(words)


_RECALL_STEM_RE = re.compile(
    r"\bwhat does\b[^.?]{0,40}?\b(?:stand for|mean)\b"
    r"|\bfull form\b"
    r"|\bstands for\b",
    re.IGNORECASE,
)


def align_difficulty(question: Dict[str, Any]) -> Dict[str, Any]:
    """Keeps "hard" off a question that only asks you to remember a name.

    The plan raises the difficulty of the last third of the deck, which put a
    "what does IAM stand for" under a hard badge. Recall is not hard.
    """
    stem = str(question.get("stem") or "")
    kind = str(question.get("kind") or "")
    if _RECALL_STEM_RE.search(stem):
        question["difficulty"] = "easy"
    elif kind == "definition" and str(question.get("difficulty") or "") == "hard":
        question["difficulty"] = "medium"
    return question


def write_quiz(
    items: List[Dict[str, Any]],
    sections: List[Dict[str, Any]],
    generate,
    *,
    metadata: Optional[Dict[str, Any]] = None,
    repair: bool = True,
) -> Dict[str, Any]:
    """Writes the deck from a plan, checks it, and repairs it once if needed."""
    if not items:
        return {"questions": [], "audit": {"questions": 0, "defects": [], "defect_count": 0, "ok": True}}

    section_text = {section["name"]: " ".join(section.get("points") or []) for section in sections}
    section_facts = {section["name"]: list(section.get("points") or []) for section in sections}
    planned_facts = {f"q-{index + 1}": item["fact"] for index, item in enumerate(items)}
    notes = _notes_block(sections)

    prompt = WRITER_PROMPT.replace("{plan}", _plan_block(items)).replace("{notes}", notes)
    planned_section = {f"q-{index + 1}": item["section"] for index, item in enumerate(items)}
    questions = [align_difficulty(align_kind(question)) for question in balance_letters(parse_questions(generate(prompt, metadata=metadata)))]
    # The model sometimes renames a section; the plan knows which one it is.
    for question in questions:
        section = planned_section.get(str(question.get("id")))
        if section:
            question["section"] = section
    audit = audit_questions(questions, section_text, section_facts, planned_facts)

    attempts = 3 if repair else 0
    for _attempt in range(attempts):
        if not audit["defect_count"]:
            break
        flagged_ids = {defect["id"] for defect in audit["defects"]}
        flagged = [question for question in questions if question.get("id") in flagged_ids]
        if not flagged:
            break
        repair_prompt = (
            REPAIR_PROMPT
            .replace("{defects}", json.dumps(
                [d for d in audit["defects"] if d["id"] in flagged_ids], indent=1, ensure_ascii=False))
            .replace("{questions}", json.dumps(flagged, indent=1, ensure_ascii=False))
            .replace("{notes}", notes)
        )
        try:
            fixed = parse_questions(generate(repair_prompt))
        except Exception:  # noqa: BLE001 - a failed repair leaves the defects visible
            fixed = []
        if not fixed:
            break
        by_id = {question.get("id"): question for question in fixed}
        questions = balance_letters(
            [by_id.get(question.get("id"), question) for question in questions]
        )
        audit = audit_questions(questions, section_text, section_facts, planned_facts)
        audit["repaired"] = audit.get("repaired", 0) + len(by_id)

    # A question that still has a defect is dropped, not shipped: a quiz the
    # pipeline cannot stand behind is worse than a shorter quiz.
    total_dropped = 0
    reasons: List[Dict[str, Any]] = []
    for _ in range(3):
        remaining = {defect["id"] for defect in audit["defects"]}
        reasons.extend(dict(defect) for defect in audit["defects"])
        if not remaining:
            break
        kept = [question for question in questions if question.get("id") not in remaining]
        if len(kept) == len(questions):
            break
        total_dropped += len(questions) - len(kept)
        questions = kept
        audit = audit_questions(questions, section_text, section_facts, planned_facts)
        audit["dropped"] = total_dropped

    audit = audit_questions(questions, section_text, section_facts, planned_facts)
    if audit["defect_count"]:
        bad = {defect["id"] for defect in audit["defects"]}
        kept = [question for question in questions if question.get("id") not in bad]
        total_dropped += len(questions) - len(kept)
        questions = kept
        audit = audit_questions(questions, section_text, section_facts, planned_facts)
    audit["dropped"] = total_dropped
    audit["drop_reasons"] = reasons
    for question in questions:
        align_difficulty(align_kind(question))
    for question in questions:
        for key in ("_base_options", "_base_correct", "_base_explanation"):
            question.pop(key, None)
    return {"questions": questions, "audit": audit}


def build_written_quiz(study_pack: Dict[str, Any], generate, **kwargs) -> Dict[str, Any]:
    """Replaces a study pack's quiz with the written one, when the flag is on.

    The old deterministic builder stays in place and stays the default: it never
    invents anything, it just asks weak questions. Set QUIZ_WRITER=1 (or pass
    --written-quiz) to use this one.
    """
    from utils.quiz_plan import plan

    sections = [
        {"name": topic.get("title", ""), "points": list(topic.get("key_points") or [])}
        for topic in study_pack.get("topics") or []
    ]
    items = plan(sections, float(study_pack.get("video_duration") or 0.0))
    result = write_quiz(items, sections, generate, **kwargs)
    if result["questions"]:
        study_pack["quiz"] = result["questions"]
        study_pack["quiz_audit"] = result["audit"]
        study_pack["quiz_mode"] = "written"
    return result
