"""Grounding audit for written notes.

Written notes are a summary, so they cannot be checked by comparing sentences.
They are checked by what a summary cannot fake: the technical terms it uses, the
numbers it states, the lists it enumerates and the examples it names. Each of
those must appear in the transcript close to the cue the point carries. A point
that uses a term the lecture never said, or states a number the lecture never
gave, is reported as a defect - not a warning - so a plausible-sounding invented
line can never reach a student's page.

Ordinary English is deliberately not checked word by word: a summary is allowed
to say "grid" for a two-dimensional table. What is checked is the vocabulary a
student would rely on, plus how much of the point the transcript actually
supports (coverage).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_CUE_RE = re.compile(r"\[\s*(?:\u23f1\ufe0f?\s*)?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*\]")
_TRANSCRIPT_CUE_RE = re.compile(
    r"\[\s*(?:\u23f1\ufe0f?\s*)?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*\]"
)
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ACRONYM_RE = re.compile(r"\b([A-Z]{2,6})\b")
_WORD_RE = re.compile(r"[a-z0-9][a-z0-9'\-]*")

# Words a summary may use freely: they carry no subject knowledge.
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "these", "those", "from", "into",
    "about", "their", "there", "then", "than", "they", "them", "when", "where",
    "have", "has", "had", "does", "doing", "your", "yours", "will", "would",
    "should", "could", "being", "been", "also", "very", "much", "many", "some",
    "such", "only", "just", "like", "made", "make", "makes", "made", "used",
    "uses", "use", "using", "each", "every", "other", "another", "same", "both",
    "more", "most", "less", "least", "one", "two", "three", "four", "five",
    "first", "second", "third", "next", "last", "which", "while", "what", "who",
    "whom", "whose", "because", "before", "after", "between", "under", "over",
    "through", "without", "within", "again", "still", "even", "here", "there",
    "means", "mean", "called", "call", "known", "actually", "basically", "only",
    "level", "levels", "type", "types", "step", "steps", "thing", "things",
    "point", "points", "part", "parts", "way", "ways", "case", "cases", "kind",
    "kinds", "sort", "sorts", "form", "forms", "given", "gives", "give", "take",
    "takes", "taken", "come", "comes", "goes", "going", "keep", "keeps", "held",
    "hold", "holds", "show", "shows", "shown", "say", "says", "said", "tell",
    "tells", "told", "think", "know", "knows", "known", "want", "wants", "need",
    "needs", "able", "whether", "however", "therefore", "instead", "always",
    "never", "often", "sometimes", "usually", "really", "quite", "rather",
    "small", "large", "big", "little", "good", "bad", "best", "worse", "better",
    "new", "old", "own", "sure", "clear", "easy", "hard", "different", "similar",
    "possible", "important", "main", "whole", "entire", "single", "multiple",
    "example", "examples", "instance", "note", "notes", "explain", "explains",
    "explained", "understand", "understood", "students", "student", "teacher",
    "lecture", "video", "sir", "guys", "friends", "today", "now", "later",
    "write", "written", "writes", "reading", "read", "reads", "look", "looks",
    "seen", "see", "sees", "come", "coming", "put", "puts", "gets", "getting",
    "got", "add", "adds", "added", "create", "creates", "created", "creating",
    "store", "stores", "stored", "storing", "save", "saves", "saved", "saving",
    "represent", "represents", "represented", "representing", "describe",
    "describes", "described", "describe", "happen", "happens", "happened",
    "allow", "allows", "allowed", "provide", "provides", "provided", "apply",
    "applies", "applied", "contain", "contains", "contained", "include",
    "includes", "included", "require", "requires", "required", "hides", "hidden",
    "hide", "know", "known", "able", "want", "wants", "work", "works", "worked",
    "working", "helps", "help", "helped", "helps", "reduce", "reduces",
    "reduced", "change", "changes", "changed", "depends", "depend", "called",
}

# Counts a summary may state. "one" is excluded: "one row per record" is English,
# not a claim about the lecture.
_NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "twenty": 20, "thirty": 30,
    "hundred": 100, "thousand": 1000,
}

# Speech that a written point must not open with: it is the lecture talking.
_FILLER_OPENERS = (
    "so ", "now ", "here ", "basically ", "this means ", "that means ",
    "i am telling", "i'm telling", "means ", "and ", "but ",
)

# Capitalised words that open a clause rather than name something.
_CLAUSE_WORDS = {
    "this", "that", "these", "those", "there", "then", "they", "their", "them",
    "when", "where", "which", "while", "what", "who", "whose", "so", "and",
    "but", "or", "if", "it", "its", "he", "she", "his", "her", "we", "our",
    "you", "your", "i", "in", "on", "at", "for", "from", "with", "as", "to",
    "however", "because", "although", "each", "every", "after", "before",
    "such", "both", "same", "also", "only", "not", "no", "yes", "note",
}

# Bold markers that are structure, not vocabulary.
_MARKER_TERMS = {"example", "exam point", "definition", "remember", "note"}

MAX_POINT_WORDS = 45
MIN_COVERAGE = 0.40
# How far back from a point's cue its supporting explanation may start.
LOOKBACK_SECONDS = 150


def _clock_to_seconds(hours: str, minutes: str, seconds: Optional[str]) -> int:
    if seconds is None:
        return int(hours) * 60 + int(minutes)
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds)


def _fmt(seconds: int) -> str:
    if seconds >= 3600:
        return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def transcript_index(transcript_text: str) -> List[Tuple[int, str]]:
    """[(seconds, line text)] from a transcript carrying `[⏱ MM:SS]` markers."""
    text = transcript_text or ""
    matches = list(_TRANSCRIPT_CUE_RE.finditer(text))
    if not matches:
        stripped = text.strip()
        return [(0, stripped)] if stripped else []
    index: List[Tuple[int, str]] = []
    lead = text[: matches[0].start()].strip()
    if lead:
        index.append((0, lead))
    for position, match in enumerate(matches):
        end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
        seconds = _clock_to_seconds(match.group(1), match.group(2), match.group(3))
        index.append((seconds, text[match.end():end].strip()))
    return index


def _normalise(text: str) -> str:
    text = text.casefold().replace("-", " ").replace("\u2014", " ")
    text = re.sub(r"[^a-z0-9'\s]", " ", text)
    return " ".join(text.split())


def _word_in(word: str, window: str) -> bool:
    stem = word[:-1] if word.endswith("s") else word
    return re.search(r"\b" + re.escape(stem) + r"(?:s|es)?\b", window) is not None


def _appears(term: str, window: str) -> bool:
    """True when every word of the term is in the window.

    A written note may say "centralized storage" where the lecture said
    "centralized or distributed", so a multi-word term is checked word by word
    rather than as one contiguous phrase.
    """
    term = _normalise(term)
    if not term:
        return True
    if term in window:
        return True
    words = [word for word in term.split() if word]
    if not words:
        return True
    present = [word for word in words if _word_in(word, window)]
    # Half the words is enough: a note may name a concept "centralized storage"
    # where the lecture only said "centralized", and the rest of the sentence is
    # checked by the coverage test.
    return len(present) * 2 >= len(words) and any(len(word) > 3 for word in present)


def _content_words(text: str) -> List[str]:
    words = _WORD_RE.findall(text.casefold())
    return [
        word for word in words
        if len(word) > 3 and word not in STOPWORDS and not word.isdigit()
    ]


def _checkable_terms(body: str) -> List[str]:
    """The terms a student would rely on: bolded, acronyms, named things."""
    terms: List[str] = []
    for bold in _BOLD_RE.findall(body):
        term = bold.strip().strip(":").strip()
        if term.casefold() in _MARKER_TERMS:
            continue
        if 1 <= len(term.split()) <= 4:
            terms.append(term)
    terms.extend(_ACRONYM_RE.findall(body))
    # Named things: capitalised words that are not the first word of the sentence
    # and not ordinary English that happens to open a clause.
    tokens = body.split()
    for position, token in enumerate(tokens):
        if position == 0:
            continue
        word = re.sub(r"^[^\w]+|[^\w]+$", "", token)
        if word.casefold() in STOPWORDS or word.casefold() in _CLAUSE_WORDS:
            continue
        if len(word) > 2 and word[0].isupper() and word[1:].islower():
            terms.append(word)
    seen: List[str] = []
    for term in terms:
        if term.casefold() not in [item.casefold() for item in seen]:
            seen.append(term)
    return seen


def _numbers(body: str) -> List[str]:
    """Numbers the point states, as written, excluding its cue."""
    body = _CUE_RE.sub("", body)
    found = re.findall(r"\b\d+(?:\.\d+)?\b", body)
    for word in _NUMBER_WORDS:
        if re.search(r"\b" + word + r"\b", body, re.IGNORECASE):
            found.append(word)
    return found


def _number_present(number: str, window: str) -> bool:
    """A count is grounded whether the note wrote it as "2" or as "two"."""
    tokens = set(window.split())
    if number.isdigit():
        return number in tokens
    if number in tokens:
        return True
    return str(_NUMBER_WORDS.get(number, number)) in tokens


def _list_items(body: str) -> List[str]:
    """Items of an enumeration the point writes out ("columns (a, b, c)")."""
    body = _CUE_RE.sub("", body)
    candidates: List[str] = []
    for group in re.findall(r"\(([^()]{3,})\)", body):
        if group.count(",") >= 1:
            candidates.extend(part for part in group.split(",") if len(part.strip()) > 2)
    items = []
    for item in candidates:
        cleaned = re.sub(r"^(?:and|or)\s+", "", item.strip())
        cleaned = cleaned.strip(" .")
        if cleaned and 1 <= len(cleaned.split()) <= 4:
            items.append(cleaned)
    return items


def _first_cue_for(term: str, index: List[Tuple[int, str]], after: int) -> int:
    """The nearest cue where the lecture actually says this term."""
    words = [word for word in _normalise(term).split() if word]
    hits = [
        seconds
        for seconds, text in index
        if all(_word_in(word, _normalise(text)) for word in words)
    ]
    if not hits:
        return after
    return min(hits, key=lambda seconds: abs(seconds - after))


def _window_text(index: List[Tuple[int, str]], start: int, end: int) -> str:
    return " ".join(text for seconds, text in index if start <= seconds <= end)


def _points(notes_md: str) -> List[Dict[str, Any]]:
    """Bullets of the notes with the section they sit under and their cue."""
    points: List[Dict[str, Any]] = []
    section = ""
    for line in str(notes_md or "").split("\n"):
        stripped = line.strip()
        if stripped.startswith("## "):
            section = re.sub(r"^##\s*", "", stripped).strip()
            continue
        if not stripped.startswith("- "):
            continue
        body = stripped[2:].strip()
        match = _CUE_RE.search(body)
        cue = match.group(0).strip("[]") if match else ""
        text = _CUE_RE.sub("", body).strip()
        points.append({
            "section": section,
            "body": body,
            "text": text,
            "cue": cue,
            "seconds": _clock_to_seconds(*_cue_parts(cue)) if cue else None,
        })
    return points


def _cue_parts(cue: str) -> Tuple[str, str, Optional[str]]:
    match = re.match(r"(\d{1,2}):(\d{2})(?::(\d{2}))?$", cue.strip())
    if not match:
        return ("0", "0", None)
    return (match.group(1), match.group(2), match.group(3))


def audit_written_notes(
    notes_md: str,
    transcript_text: str,
    *,
    min_coverage: float = MIN_COVERAGE,
    max_point_words: int = MAX_POINT_WORDS,
) -> Dict[str, Any]:
    """Checks every written point against the transcript around its cue.

    Returns a dict with the defect list (grounding failures a student could be
    misled by) and a separate warning list (shape and style problems). Defects
    are what the caller must fail on.
    """
    index = transcript_index(transcript_text)
    boundaries = {seconds for seconds, _ in index}
    # An acronym is lecture-wide vocabulary: "DBMS" said once at 00:02 is still
    # the lecture's own term at 13:34.
    whole_lecture = _normalise(" ".join(text for _, text in index))
    points = _points(notes_md)

    defects: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    defective_points: set = set()

    # Each point covers the transcript from its cue to the next point's cue in
    # the same section, which is the span it claims to summarise.
    for position, point in enumerate(points):
        following = None
        for later in points[position + 1:]:
            if later["section"] != point["section"]:
                break
            if later["seconds"] is not None:
                following = later["seconds"]
                break

        if point["seconds"] is None:
            defective_points.add(position)
            defects.append({
                "kind": "no_cue",
                "cue": "",
                "text": point["text"][:160],
                "detail": "point carries no timestamp",
            })
            continue

        start = point["seconds"]
        # A cue a few seconds off the caption boundary is the caption's own
        # granularity; anything further is a time the model made up. Snapping is
        # reported as a warning here and repaired by the timestamp stage.
        if boundaries and not any(
            abs(start - boundary) <= 6 for boundary in boundaries
        ):
            warnings.append({
                "kind": "cue_off_boundary",
                "cue": _fmt(start),
                "text": point["text"][:120],
                "detail": "timestamp is more than 6s from any caption boundary",
            })

        # A point written out of order must not shrink its own window to nothing.
        if following is None or following <= start:
            end = start + 180
        else:
            end = min(following, start + 240)
        # "Near the cue" is a couple of minutes of lecture: a summary point draws
        # on the explanation that leads up to it, not only on the second it starts.
        window = _normalise(_window_text(index, max(0, start - LOOKBACK_SECONDS), end + 10))
        near = _normalise(_window_text(index, max(0, start - 20), end + 10))

        # 1. Technical terms, acronyms and named things must be in the lecture.
        terms = _checkable_terms(point["text"])
        missing = [
            term for term in terms
            if not _appears(term, window)
            and not (term.isupper() and _appears(term, whole_lecture))
        ]
        # A term that exists in the lecture but only well away from the cue means
        # the cue points at the wrong second, which the student will notice.
        for term in terms:
            if term in missing or _appears(term, near):
                continue
            found_at = _first_cue_for(term, index, start)
            warnings.append({
                "kind": "cue_placement",
                "cue": _fmt(start),
                "text": point["text"][:120],
                "detail": f"'{term}' is said at {_fmt(found_at)}, not at {_fmt(start)}",
            })
        if missing:
            defective_points.add(position)
            defects.append({
                "kind": "term_not_in_lecture",
                "cue": _fmt(start),
                "text": point["text"][:160],
                "detail": "not in the lecture near this cue: " + ", ".join(missing[:6]),
            })

        # 2. Numbers must be numbers the lecture gave.
        bad_numbers = [
            number for number in _numbers(point["text"])
            if not _number_present(number, window)
        ]
        if bad_numbers:
            defective_points.add(position)
            defects.append({
                "kind": "number_not_in_lecture",
                "cue": _fmt(start),
                "text": point["text"][:160],
                "detail": "number(s) the lecture did not give: " + ", ".join(bad_numbers[:6]),
            })

        # 3. A list the point enumerates must be the lecture's list.
        items = _list_items(point["text"])
        if items:
            grounded = [item for item in items if _appears(item, window)]
            if len(grounded) / len(items) < 0.6:
                defective_points.add(position)
                defects.append({
                    "kind": "list_not_in_lecture",
                    "cue": _fmt(start),
                    "text": point["text"][:160],
                    "detail": "items the lecture did not name: "
                    + ", ".join(item for item in items if item not in grounded)[:160],
                })

        # 4. The point must be mostly made of the lecture's own vocabulary.
        # A line recording what the lecturer deferred ("mapping is in the next
        # video") is about the lecture, not about the subject, so it is exempt.
        deferral = bool(
            re.search(r"(?i)\b(next video|next lecture|next part|later video)\b", point["text"])
            and re.search(r"(?i)\bnext video\b", window)
        )
        words = [] if deferral else _content_words(point["text"])
        if words:
            supported = [word for word in words if _appears(word, window)]
            coverage = len(supported) / len(words)
            if coverage < min_coverage:
                defective_points.add(position)
                defects.append({
                    "kind": "drifts_from_lecture",
                    "cue": _fmt(start),
                    "text": point["text"][:160],
                    "detail": f"only {coverage:.0%} of its content words appear near this cue",
                })

        # Style: still the lecture talking, or still a transcript sentence.
        lowered = point["text"].casefold()
        if any(lowered.startswith(opener) for opener in _FILLER_OPENERS):
            warnings.append({
                "kind": "spoken_opener",
                "cue": _fmt(start),
                "text": point["text"][:120],
                "detail": "point opens with speech rather than with its subject",
            })
        if len(point["text"].split()) > max_point_words:
            warnings.append({
                "kind": "too_long",
                "cue": _fmt(start),
                "text": point["text"][:120],
                "detail": f"{len(point['text'].split())} words: still a transcript sentence",
            })

    # A section that starts before the one taught before it means the cue came
    # from the introduction's list of topics, not from where the topic is taught:
    # the student clicks it and lands in the wrong part of the lecture.
    seen_sections: List[str] = []
    previous_start: Optional[int] = None
    for index_of_point, point in enumerate(points):
        if point["seconds"] is None:
            continue
        if point["section"] not in seen_sections:
            if previous_start is not None and point["seconds"] < previous_start:
                warnings.append({
                    "kind": "section_out_of_order",
                    "cue": _fmt(point["seconds"]),
                    "text": point["section"],
                    "detail": (
                        f"this section starts at {_fmt(point['seconds'])}, before the "
                        f"section taught before it ({_fmt(previous_start)}): the cue looks "
                        "taken from the introduction's list of topics"
                    ),
                })
            seen_sections.append(point["section"])
            previous_start = point["seconds"]

    # Shape: how many points each section carries.
    per_section: Dict[str, int] = {}
    for point in points:
        if point["section"]:
            per_section[point["section"]] = per_section.get(point["section"], 0) + 1
    for section, count in per_section.items():
        if count < 3 or count > 9:
            warnings.append({
                "kind": "section_size",
                "cue": "",
                "text": section,
                "detail": f"{count} points in this section (target 5-8)",
            })

    return {
        "mode": "written",
        "points_total": len(points),
        "points_grounded": len(points) - len(defective_points),
        "defects": defects,
        "defect_count": len(defects),
        "warnings": warnings,
        "warning_count": len(warnings),
        "sections": per_section,
        "ok": not defects,
        "checked_against": f"{len(index)} transcript cues",
        "min_coverage": min_coverage,
    }
