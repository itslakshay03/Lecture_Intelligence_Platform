import re
import json
import random
import logging
from typing import Dict, Any, List
from utils.timestamps import (
    format_timestamp,
    normalize_timestamp,
    normalize_transcript_segments,
    snap_to_segment,
)

logger = logging.getLogger("study_pack")

# Bump this whenever the deterministic flashcard builder changes. Saved packs
# use it to repair old decks exactly once on their next read.
FLASHCARD_GENERATION_VERSION = 2

_INTERNAL_NOTE_MARKER_RE = re.compile(
    r"<\s*!\s*--?\s*lectra-start\s*:\s*[^>\n]*(?:--?>|$)\s*",
    re.IGNORECASE,
)


def _strip_internal_note_markers(value: Any) -> str:
    """Remove processing-only timestamp comments from learner-facing content."""
    return _INTERNAL_NOTE_MARKER_RE.sub("", str(value or "")).strip()


def sanitize_study_pack_display_content(study_pack: Dict[str, Any]) -> Dict[str, Any]:
    """Strip internal timestamp comments without losing the separate timing data."""
    if not isinstance(study_pack, dict):
        return study_pack

    for field in ("notes_markdown", "overview", "title"):
        if isinstance(study_pack.get(field), str):
            study_pack[field] = _strip_internal_note_markers(study_pack[field])

    topics = study_pack.get("topics")
    if isinstance(topics, list):
        for topic in topics:
            if not isinstance(topic, dict):
                continue
            for field in ("title", "content"):
                if isinstance(topic.get(field), str):
                    topic[field] = _strip_internal_note_markers(topic[field])
            if isinstance(topic.get("key_points"), list):
                topic["key_points"] = [
                    _strip_internal_note_markers(point)
                    for point in topic["key_points"]
                    if _strip_internal_note_markers(point)
                ]

    content_map = study_pack.get("content_map")
    if isinstance(content_map, list):
        for item in content_map:
            if not isinstance(item, dict):
                continue
            for field in ("label", "description"):
                if isinstance(item.get(field), str):
                    item[field] = _strip_internal_note_markers(item[field])

    return study_pack

# Matches transcript cue markers in either "[MM:SS]" or "[H:MM:SS]" form.
# The optional first group captures hours; the second group tolerates legacy
# markers where minutes were never rolled into hours (e.g. "122:00").
def _cue_to_seconds(hrs, mins, secs) -> int:
    """Converts a matched (hours, minutes, seconds) cue tuple to total seconds."""
    h = int(hrs) if hrs else 0
    return h * 3600 + int(mins) * 60 + int(secs)


def _fmt_hms(total_sec) -> str:
    """Formats seconds as MM:SS, or H:MM:SS once the offset reaches one hour."""
    total_sec = max(0, int(total_sec))
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _format_duration(duration_seconds: float) -> str:
    """Formats duration in seconds to standard MM:SS or HH:MM:SS string."""
    if not duration_seconds or duration_seconds <= 0:
        return "00:00"
    total_sec = int(duration_seconds)
    hours = total_sec // 3600
    mins = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"

_TOKEN_STOPWORDS = {
    "about", "after", "also", "and", "are", "based", "before", "between",
    "concept", "definition", "example", "from", "into", "lecture", "main",
    "overview", "system", "that", "the", "their", "this", "through", "using",
    "versus", "with", "what", "when", "where", "which",
}
_CANONICAL_CUE_RE = re.compile(
    r"\[?\s*(?:\u23f1\ufe0f?\s*)?(?:(\d{1,2}):)?(\d{1,3}):(\d{2})\s*\]?"
)


def _tokens(value: str) -> List[str]:
    return [
        token.lower() for token in re.findall(r"[A-Za-z0-9]+", str(value or ""))
        if len(token) >= 3 and token.lower() not in _TOKEN_STOPWORDS
    ]


def _legacy_cue_segments(transcript_text: str, duration: float) -> List[Dict[str, Any]]:
    """Converts old inline cue text into segment-like windows without inventing time."""
    matches = list(_CANONICAL_CUE_RE.finditer(transcript_text or ""))
    raw_segments = []
    for index, match in enumerate(matches):
        seconds = _cue_to_seconds(match.group(1), match.group(2), match.group(3))
        text_end = matches[index + 1].start() if index + 1 < len(matches) else len(transcript_text)
        text = transcript_text[match.end():text_end].strip()
        raw_segments.append({"start_seconds": seconds, "text": text})
    return normalize_transcript_segments(raw_segments, duration or None)


def _explicit_topic_time(topic: Dict[str, Any]) -> Any:
    for field in ("start_seconds", "seconds", "sec", "start", "timestamp", "time"):
        if field in topic and topic[field] is not None:
            normalized = normalize_timestamp(topic[field])
            if normalized is not None:
                return normalized
    marker = re.search(r"lectra-start:\s*([0-9:.]+)", str(topic.get("content") or ""), re.IGNORECASE)
    if marker:
        return normalize_timestamp(marker.group(1))
    marker = _CANONICAL_CUE_RE.search(str(topic.get("content") or ""))
    if marker:
        return _cue_to_seconds(marker.group(1), marker.group(2), marker.group(3))
    return None


# A cue written by the model must land on a real caption boundary this close to it.
# Cue markers are formatted by truncating seconds, so a genuine copy can sit up to
# ~1s before its segment start; anything further away is not a copy and is rejected.
TIMESTAMP_SNAP_TOLERANCE_SECONDS = 1.5


def _snap_within_tolerance(
    proposed: Any,
    segments: List[Dict[str, Any]],
    tolerance: float = TIMESTAMP_SNAP_TOLERANCE_SECONDS,
) -> Dict[str, Any] | None:
    """Returns the caption boundary at `proposed`, or None when it is not one.

    Unlike `snap_to_segment`, a far-away proposal is rejected instead of being
    silently moved to the nearest boundary: an ungrounded time must stay
    ungrounded, never become a plausible-looking wrong one.
    """
    nearest = snap_to_segment(proposed, segments)
    if nearest is None:
        return None
    if abs(float(nearest["start_seconds"]) - float(proposed)) > tolerance:
        return None
    return nearest


def _match_topic_segment(
    topic: Dict[str, Any],
    segments: List[Dict[str, Any]],
    minimum_start: float,
) -> Dict[str, Any] | None:
    title_terms = set(_tokens(topic.get("title", "")))
    detail_terms = set(_tokens(" ".join(topic.get("key_points") or []))) - title_terms
    best_segment = None
    best_score = 0

    for index, segment in enumerate(segments):
        if segment["start_seconds"] < minimum_start:
            continue
        window_end = segment["start_seconds"] + 30
        window_text = " ".join(
            item["text"] for item in segments[index:index + 10]
            if item["start_seconds"] <= window_end
        ).lower()
        title_hits = sum(1 for term in title_terms if term in window_text)
        detail_hits = sum(1 for term in detail_terms if term in window_text)
        score = title_hits * 4 + min(detail_hits, 5)
        qualifies = title_hits >= 1 or detail_hits >= 2
        if qualifies and score > best_score:
            best_score = score
            best_segment = segment
    return best_segment


def _build_grounded_content_map(
    topics: List[Dict],
    transcript_text: str = "",
    transcript_segments: List[Dict] | None = None,
    duration: float = 0.0,
    strict_timestamps: bool = False,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Maps generated topics to real caption boundaries and returns timed + full maps.

    With `strict_timestamps=True` (packs whose notes were generated with the
    extractive prompt) a topic is grounded only by the cue marker the model
    copied from the transcript. A cue that does not sit on a real caption
    boundary is rejected and the topic stays untimed; topic titles are never
    keyword-matched against captions, because that produces plausible-but-wrong
    times instead of an honest gap.
    """
    segments = normalize_transcript_segments(transcript_segments or [], duration or None)
    if not segments:
        segments = _legacy_cue_segments(transcript_text, duration)

    content_map: List[Dict[str, Any]] = []
    used_seconds = set()

    if segments and segments[0]["start_seconds"] <= 30:
        intro_seconds = int(segments[0]["start_seconds"])
        used_seconds.add(intro_seconds)
        content_map.append({
            "label": "Lecture Introduction & Overview",
            "description": segments[0]["text"],
            "start_seconds": intro_seconds,
            "time": format_timestamp(intro_seconds),
            "grounding": "transcript_segment",
        })

    last_matched_seconds = -1.0
    collided_topics: List[tuple[str, str, int]] = []
    for index, topic in enumerate(topics):
        title = re.sub(r"^[^A-Za-z0-9]+", "", str(topic.get("title") or f"Topic {index + 1}")).strip()
        title = re.sub(
            r"^\[?(?:â±|⏱)?\s*\d{1,2}:\d{2}(?::\d{2})?\]?\s*",
            "",
            title,
        ).strip()
        description = re.sub(r"[*_`]", "", str((topic.get("key_points") or [""])[0])).strip()
        matched_segment = None
        proposed = _explicit_topic_time(topic)
        if proposed is not None and segments:
            matched_segment = (
                _snap_within_tolerance(proposed, segments)
                if strict_timestamps
                else snap_to_segment(proposed, segments)
            )
        if matched_segment is None and segments and not strict_timestamps:
            matched_segment = _match_topic_segment(topic, segments, last_matched_seconds)

        start_seconds = None
        if matched_segment is not None:
            candidate_seconds = int(matched_segment["start_seconds"])
            # The synthetic introduction already represents the first caption.
            # Do not turn a generated topic grounded to that same caption into
            # a second, untimed row at the end of the content map.
            if candidate_seconds in used_seconds:
                # The synthetic introduction row already owns this caption. If it
                # is still unnamed, the topic claims it below, so the topic stays
                # navigable instead of being silently untimed.
                collided_topics.append((title, description, candidate_seconds))
                last_matched_seconds = max(
                    last_matched_seconds,
                    float(matched_segment["start_seconds"]),
                )
                continue
            if candidate_seconds not in used_seconds and (duration <= 0 or candidate_seconds < duration):
                start_seconds = candidate_seconds
                used_seconds.add(candidate_seconds)
                topic["start_seconds"] = start_seconds
                topic["seconds"] = start_seconds
                topic["timestamp"] = format_timestamp(start_seconds)
                last_matched_seconds = float(matched_segment["start_seconds"])

        content_map.append({
            "label": title,
            "description": description,
            "start_seconds": start_seconds,
            "time": format_timestamp(start_seconds) if start_seconds is not None else None,
            "grounding": "transcript_segment" if start_seconds is not None else None,
        })

    # A topic that starts on the introduction caption takes that row's name.
    for title, description, seconds in collided_topics:
        row = next(
            (
                item for item in content_map
                if item.get("start_seconds") == seconds
                and item.get("label") == "Lecture Introduction & Overview"
            ),
            None,
        )
        if row is not None:
            row["label"] = title
            row["description"] = description
            break

    content_map = sorted(
        enumerate(content_map),
        key=lambda pair: (
            pair[1].get("start_seconds") is None,
            pair[1].get("start_seconds") if pair[1].get("start_seconds") is not None else pair[0],
        ),
    )
    content_map = [item for _, item in content_map]

    timed = [
        {
            "time": item["time"],
            "sec": item["start_seconds"],
            "start_seconds": item["start_seconds"],
            "label": item["label"],
            "description": item.get("description", ""),
            "grounding": item.get("grounding"),
        }
        for item in content_map
        if item.get("start_seconds") is not None
    ]
    timed.sort(key=lambda item: item["start_seconds"])
    return timed, content_map


def _extract_grounded_timestamps(
    topics: List[Dict],
    notes_md: str,
    transcript_text: str = "",
    duration: float = 0.0,
    video_id: str = "",
    transcript_segments: List[Dict] | None = None,
) -> List[Dict]:
    """Compatibility entry point backed by real transcript segment boundaries."""
    del notes_md, video_id
    timed, _ = _build_grounded_content_map(
        topics,
        transcript_text=transcript_text,
        transcript_segments=transcript_segments,
        duration=duration,
    )
    return timed


def _audit_timestamp_grounding(
    topics: List[Dict],
    content_map: List[Dict[str, Any]],
    segments: List[Dict[str, Any]] | None = None,
    notes_md: str = "",
) -> Dict[str, Any]:
    """Counts timestamp defects so a guessed time can never hide in a pack.

    A defect is a topic that ended up with no caption boundary, or a bullet that
    carries no cue marker at all. Nothing here repairs anything: the audit only
    reports what could not be grounded.
    """
    timed_labels = {
        str(item.get("label") or "").casefold()
        for item in content_map
        if isinstance(item, dict) and item.get("start_seconds") is not None
    }

    ungrounded_topics: List[str] = []
    for index, topic in enumerate(topics):
        label = re.sub(
            r"^[^A-Za-z0-9]+", "", str(topic.get("title") or f"Topic {index + 1}")
        ).strip()
        grounded = label.casefold() in timed_labels
        if not grounded:
            # A topic that starts at the same caption as the synthetic intro row
            # has no row of its own, but its own cue still grounds it.
            explicit = _explicit_topic_time(topic)
            if explicit is not None and segments:
                grounded = _snap_within_tolerance(explicit, segments) is not None
        if not grounded:
            ungrounded_topics.append(label)

    # Count what the student actually sees. The pack keeps at most six key points
    # per topic, so counting those under-reported a long lecture's real bullets.
    boundaries = {
        int(float(segment.get("start_seconds") or 0))
        for segment in (segments or [])
        if isinstance(segment, dict)
    }
    points_total = 0
    points_with_cue = 0
    points_off_boundary = 0
    for line in str(notes_md or "").split("\n"):
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        points_total += 1
        cue = _NOTE_CUE_RE.search(stripped)
        if cue is None:
            continue
        points_with_cue += 1
        if boundaries:
            seconds = _cue_text_to_seconds(cue.group(0))
            if seconds is None or seconds not in boundaries:
                points_off_boundary += 1
    if points_total == 0:
        for topic in topics:
            for point in topic.get("key_points") or []:
                points_total += 1
                if _CANONICAL_CUE_RE.search(str(point)):
                    points_with_cue += 1

    return {
        "topics_total": len(topics),
        "topics_grounded": len(topics) - len(ungrounded_topics),
        "ungrounded_topics": ungrounded_topics,
        "points_total": points_total,
        "points_with_cue": points_with_cue,
        "points_without_cue": points_total - points_with_cue,
        "points_off_boundary": points_off_boundary,
    }


def _cue_text_to_seconds(cue: str) -> Any:
    """Seconds for a `[MM:SS]` cue, or None when it is not a cue at all."""
    match = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(cue or ""))
    if not match:
        return None
    if match.group(3) is not None:
        return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + int(match.group(3))
    return int(match.group(1)) * 60 + int(match.group(2))


_NOTE_CUE_RE = re.compile(r"\s*\[\d{1,2}:\d{2}(?::\d{2})?\]\s*$")


def resnap_note_cues(notes_md: str, segments: List[Dict[str, Any]]) -> str:
    """Puts every bullet's cue back on the caption its words actually start on.

    The model copies cue markers out of the transcript, and on a long lecture it
    occasionally mistypes one (01:12 written as 00:12), which would send a student
    to the wrong minute. The words are the authority here: each bullet is matched
    against the captions, and stamped with the caption its sentence starts on. A
    bullet whose words match nothing keeps the cue it came with.
    """
    if not notes_md or not segments:
        return notes_md

    index: List[Any] = []
    for segment in segments:
        words = _tokens(str(segment.get("text") or ""))
        if not words:
            continue
        try:
            seconds = int(float(segment.get("start_seconds") or 0))
        except (TypeError, ValueError):
            continue
        index.append((seconds, words, " ".join(words)))
    if not index:
        return notes_md

    lines = notes_md.split("\n")
    for position, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("- "):
            continue
        match = _NOTE_CUE_RE.search(stripped)
        body = stripped[2: match.start()].strip() if match else stripped[2:].strip()
        words = _tokens(body)
        if not words:
            continue
        best_seconds = None
        best_score = 0.0
        # A sentence can start inside a caption and run into the next one, so try
        # shorter openings before falling back to a word-overlap score.
        for length in (8, 6, 4):
            head = words[:length]
            head_text = " ".join(head)
            for seconds, segment_words, joined in index:
                if head_text in joined:
                    best_seconds, best_score = seconds, 1.0
                    break
            if best_score == 1.0:
                break
        if best_score < 1.0:
            head = words[:6]
            for seconds, segment_words, joined in index:
                overlap = len(set(head) & set(segment_words)) / len(head)
                if overlap > best_score:
                    best_seconds, best_score = seconds, overlap
        if best_seconds is None or best_score < 0.6:
            # The words matched nothing, but the cue the model wrote may not even be
            # a caption boundary. Put it on the nearest real one instead of a time
            # that does not exist in the transcript.
            if match:
                model_seconds = _cue_text_to_seconds(match.group(0))
                if model_seconds is not None:
                    nearest = min(index, key=lambda item: abs(item[0] - model_seconds))
                    if abs(nearest[0] - model_seconds) <= 20:
                        best_seconds = nearest[0]
        if best_seconds is None:
            continue
        cue = format_timestamp(best_seconds)
        if not cue:
            continue
        indent = line[: len(line) - len(line.lstrip())]
        lines[position] = f"{indent}- {body} [{cue}]"

    return "\n".join(lines)


def parse_notes_to_study_pack(
    notes_md: str,
    video_id: str,
    duration: float = 0.0,
    transcript_text: str = "",
    transcript_segments: List[Dict] | None = None,
    metadata: Dict[str, Any] | None = None,
    strict_timestamps: bool = False,
) -> Dict[str, Any]:
    """
    Parses Markdown study notes into a rich, structured Study Pack JSON object
    containing topics, interactive quiz questions, flashcards, revision plan,
    interview preparation questions, and grounded video timestamps with real duration.
    """
    lines = notes_md.split("\n")
    
    # 1. Extract Title
    title = "Lecture Study Notes"
    for line in lines:
        if line.strip().startswith("# "):
            title = re.sub(r"^#\s*📘?\s*", "", line.strip()).strip()
            break
            
    # 2. Extract Overview
    overview = "Comprehensive study notes generated from the lecture."
    overview_match = re.search(r"###\s*📌\s*Overview\s*\n+([^\n#]+)", notes_md)
    if overview_match:
        overview = overview_match.group(1).strip()
        
    # 3. Extract Topics
    # Find all '## [Emoji] [Topic Name]'
    topic_blocks = re.split(r"(?=\n##\s+)", notes_md)
    topics = []
    
    for idx, block in enumerate(topic_blocks, 1):
        if not block.strip().startswith("## "):
            continue
        header_line = block.strip().split("\n")[0]
        t_title = re.sub(r"^##\s*[⚙️🔄💻📐🏗️📊📘📌]?\s*", "", header_line).strip()
        
        # Extract Mermaid code if present
        m_code = None
        m_match = re.search(r"```mermaid\s*\n(.*?)```", block, re.DOTALL)
        if m_match:
            m_code = m_match.group(1).strip()
            
        # Extract bullet points
        bullets = [re.sub(r"^\s*[-*]\s*", "", line).strip() for line in block.split("\n") if line.strip().startswith(("- ", "* "))]
        
        topics.append({
            "id": f"topic-{idx}",
            "title": t_title,
            "content": block.strip(),
            "key_points": bullets[:6],
            # The quiz needs every point of a section, not the six the card shows.
            "all_points": bullets,
            "diagram": m_code
        })
        
    if not topics:
        topics.append({
            "id": "topic-1",
            "title": title,
            "content": notes_md,
            "key_points": ["Core concepts explained in full notes."],
            "diagram": None
        })

    # 4. Generate Grounded Timestamps based on actual duration and transcript cues
    normalized_segments = normalize_transcript_segments(transcript_segments or [], duration or None)
    timestamps, content_map = _build_grounded_content_map(
        topics=topics,
        transcript_text=transcript_text,
        transcript_segments=normalized_segments,
        duration=duration,
        strict_timestamps=strict_timestamps,
    )

    # 5. Generate Interactive Quiz Questions from Key Points & Terms
    quiz = _build_quiz_questions(notes_md, topics)

    # 6. Generate Flashcards
    flashcards = _build_flashcards(notes_md, topics)

    # 7. Generate Revision Plan
    revision_plan = _build_revision_plan(topics)

    # 8. Generate Interview Questions
    interview_questions = _build_interview_questions(notes_md, topics)

    study_pack = {
        "video_id": video_id,
        "title": title,
        "overview": overview,
        "notes_markdown": notes_md,
        "video_duration": float(duration),
        "video_duration_formatted": _format_duration(duration),
        "timestamps": timestamps,
        "content_map": content_map,
        "transcript_segments": normalized_segments,
        "topics": topics,
        "quiz": quiz,
        "flashcards": flashcards,
        "flashcard_generation_version": FLASHCARD_GENERATION_VERSION,
        "revision_plan": revision_plan,
        "interview_questions": interview_questions,
        # How each topic time was obtained, and what could not be grounded.
        "timestamp_mode": "generation_cue" if strict_timestamps else "keyword",
        "timestamp_audit": _audit_timestamp_grounding(
            topics, content_map, normalized_segments, notes_md
        ),
    }
    study_pack = sanitize_study_pack_display_content(study_pack)
    return enrich_study_pack_metadata(study_pack, metadata)


_SUBJECT_PATTERNS = (
    ("Operating Systems", (r"\boperating systems?\b", r"\bmulti[- ]?programm", r"\bmulti[- ]?task")),
    ("Database Management Systems", (r"\bdbms\b", r"\bdatabase management", r"\bsql\b", r"\bschema architecture")),
    ("Computer Networks", (r"\bcomputer network", r"\bosi model\b", r"\bdata link layer\b", r"\bsubnet", r"\bnetwork topolog")),
    ("Artificial Intelligence", (r"\bartificial intelligence\b", r"\bintelligent agents?\b", r"\bproblem solving and search strategies\b")),
    ("Theory of Computation", (r"\bcontext[- ]free grammar\b", r"\bformal language", r"\bautomata\b")),
    ("Mathematics", (r"\btrigonometry\b", r"\bvectors?\b", r"\bcalculus\b", r"\balgebra\b")),
    ("Renewable Energy", (r"\brenewable energy\b", r"\bsolar energy\b", r"\bwind energy\b")),
    ("Cloud Computing", (r"\bcloud computing\b", r"\binter[- ]cloud\b", r"\bresource provisioning\b", r"\bvirtual machine", r"\b(?:iaas|paas|saas)\b")),
)


def infer_lecture_subject(title: str = "", notes_md: str = "") -> str:
    """Returns a conservative subject label grounded in the lecture title/content."""
    title_text = str(title or "").lower()
    notes_text = str(notes_md or "").lower()[:12000]

    for subject, patterns in _SUBJECT_PATTERNS:
        if any(re.search(pattern, title_text, re.IGNORECASE) for pattern in patterns):
            return subject
    for subject, patterns in _SUBJECT_PATTERNS:
        if any(re.search(pattern, notes_text, re.IGNORECASE) for pattern in patterns):
            return subject
    return ""


def enrich_study_pack_metadata(
    study_pack: Dict[str, Any],
    metadata: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Adds authoritative source metadata and a content-grounded subject.

    The generated Markdown heading is useful as a fallback, but it is not the
    lecture's canonical name.  Whenever YouTube supplies a source title, keep
    that exact title so library cards cannot degrade to labels such as
    ``Lecture Study Notes``.
    """
    source = metadata or {}
    source_title = source.get("source_title") or source.get("title")
    if source_title and str(source_title).strip():
        study_pack["title"] = str(source_title).strip()

    channel = (
        study_pack.get("channel")
        or source.get("channel")
        or source.get("channel_name")
        or source.get("author_name")
        or source.get("uploader")
    )
    subject = (
        study_pack.get("subject")
        or source.get("subject")
        or infer_lecture_subject(study_pack.get("title", ""), study_pack.get("notes_markdown", ""))
    )

    if channel:
        study_pack["channel"] = str(channel).strip()
    if subject:
        study_pack["subject"] = str(subject).strip()
    return study_pack


def enrich_study_pack_content_map(study_pack: Dict[str, Any]) -> Dict[str, Any]:
    """Adds the canonical content-map schema without fabricating legacy timing."""
    if isinstance(study_pack.get("content_map"), list):
        return study_pack

    topics = study_pack.get("topics") if isinstance(study_pack.get("topics"), list) else []
    duration = float(study_pack.get("video_duration") or 0)
    segments = normalize_transcript_segments(study_pack.get("transcript_segments") or [], duration or None)
    if segments:
        timestamps, content_map = _build_grounded_content_map(
            topics,
            transcript_segments=segments,
            duration=duration,
            strict_timestamps=study_pack.get("timestamp_mode") == "generation_cue",
        )
        study_pack["timestamps"] = timestamps
        study_pack["content_map"] = content_map
        return study_pack

    existing = []
    for item in study_pack.get("timestamps") or []:
        if not isinstance(item, dict):
            continue
        seconds = normalize_timestamp(item.get("start_seconds", item.get("sec")))
        label = str(item.get("label") or "").strip()
        if seconds is None or (duration > 0 and seconds >= duration):
            continue
        # Older builders added this entry unconditionally, so it is not proof
        # that the source transcript actually exposed a zero-second boundary.
        if seconds == 0 and label.lower() == "lecture introduction & overview":
            continue
        existing.append({
            **item,
            "sec": int(seconds),
            "start_seconds": int(seconds),
            "time": format_timestamp(seconds),
        })
    existing.sort(key=lambda item: item["start_seconds"])
    study_pack["timestamps"] = existing

    by_label = {str(item.get("label") or "").lower(): item for item in existing}
    content_map = [
        {
            "label": item.get("label") or "Lecture section",
            "description": item.get("description") or "",
            "start_seconds": item["start_seconds"],
            "time": item["time"],
            "grounding": item.get("grounding") or "legacy_transcript_cue",
        }
        for item in existing
    ]
    for index, topic in enumerate(topics):
        label = re.sub(r"^[^A-Za-z0-9]+", "", str(topic.get("title") or f"Topic {index + 1}")).strip()
        timed = by_label.get(label.lower())
        if timed:
            continue
        content_map.append({
            "label": label,
            "description": re.sub(r"[*_`]", "", str((topic.get("key_points") or [""])[0])).strip(),
            "start_seconds": None,
            "time": None,
            "grounding": None,
        })
    study_pack["content_map"] = content_map
    return study_pack


def rebuild_study_pack_content_map(study_pack: Dict[str, Any]) -> Dict[str, Any]:
    """Rebuilds a pack's map from its real transcript segments.

    Unlike ``enrich_study_pack_content_map``, this intentionally replaces an
    existing partial legacy map.  It never manufactures a timestamp: every
    playable entry is snapped to a stored provider caption boundary.
    """
    topics = study_pack.get("topics") if isinstance(study_pack.get("topics"), list) else []
    duration = float(study_pack.get("video_duration") or 0)
    segments = normalize_transcript_segments(
        study_pack.get("transcript_segments") or [],
        duration or None,
    )
    if not segments:
        return enrich_study_pack_content_map(study_pack)

    study_pack["transcript_segments"] = segments
    timestamps, content_map = _build_grounded_content_map(
        topics,
        transcript_segments=segments,
        duration=duration,
        # A pack generated from model-copied cues keeps that grounding: a rebuild
        # must not replace an honest gap with a keyword guess.
        strict_timestamps=study_pack.get("timestamp_mode") == "generation_cue",
    )
    study_pack["timestamps"] = timestamps
    study_pack["content_map"] = content_map
    return study_pack


def apply_topic_timestamp_alignment(
    study_pack: Dict[str, Any],
    alignments: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Applies AI semantic matches only after grounding them to real captions."""
    topics = study_pack.get("topics") if isinstance(study_pack.get("topics"), list) else []
    duration = float(study_pack.get("video_duration") or 0)
    segments = normalize_transcript_segments(
        study_pack.get("transcript_segments") or [],
        duration or None,
    )
    if not topics or not segments or not isinstance(alignments, list):
        return study_pack

    for item in alignments:
        if not isinstance(item, dict):
            continue
        try:
            topic_index = int(item.get("topic_index"))
        except (TypeError, ValueError):
            continue
        if topic_index < 0 or topic_index >= len(topics):
            continue
        proposed = normalize_timestamp(item.get("start_seconds"))
        if proposed is None or (duration > 0 and proposed >= duration):
            continue
        segment = snap_to_segment(proposed, segments)
        if not segment:
            continue
        seconds = int(segment["start_seconds"])
        topics[topic_index]["start_seconds"] = seconds
        topics[topic_index]["seconds"] = seconds
        topics[topic_index]["timestamp"] = format_timestamp(seconds)

    return rebuild_study_pack_content_map(study_pack)

# Stems rotate so a deck of ten questions does not read like one template.
_QUIZ_STEMS = (
    "Which of these did the lecture say about {topic}?",
    "What did the lecture actually say about {topic}?",
    "In this lecture, which statement belongs to {topic}?",
    "Which line about {topic} comes straight from the lecture?",
)

_QUIZ_MAX_QUESTIONS = 10
_QUIZ_MAX_OPTIONS = 4
_QUIZ_MIN_OPTIONS = 3


def _is_quiz_worthy(statement: str) -> bool:
    """A quiz option must be a real sentence from the lecture, not a fragment."""
    words = statement.split()
    return 6 <= len(words) <= 60 and 25 <= len(statement) <= 400


def _lecture_facts(topics: List[Dict]) -> List[Dict[str, str]]:
    """Collects (topic, statement) pairs lifted verbatim from the lecture's own points."""
    facts: List[Dict[str, str]] = []
    seen = set()
    for topic in topics:
        title = _clean_flashcard_text(topic.get("title"))
        for point in topic.get("key_points") or []:
            statement = _clean_flashcard_text(point)
            if not _is_quiz_worthy(statement):
                continue
            key = statement.casefold()
            if key in seen:
                continue
            seen.add(key)
            facts.append({"topic": title, "statement": statement})
    return facts


def _build_quiz_questions(notes_md: str, topics: List[Dict]) -> List[Dict]:
    """Builds multiple-choice questions from statements the lecture actually made.

    The correct answer is a statement the lecture made about the question's own
    topic; every distractor is a statement the lecture made about a different
    topic. Nothing is invented: when there is no other lecture statement to use
    as a distractor, no question is produced rather than a fabricated one.
    """
    del notes_md  # options come from the lecture's topics, never from prose
    facts = _lecture_facts(topics)
    if len(facts) < _QUIZ_MIN_OPTIONS:
        return []

    quiz: List[Dict] = []
    for index, entry in enumerate(facts):
        if len(quiz) >= _QUIZ_MAX_QUESTIONS:
            break
        if not entry["topic"]:
            continue

        others = [fact for position, fact in enumerate(facts) if position != index]
        distractors: List[str] = []
        for step in range(len(others)):
            candidate = others[(index + step) % len(others)]["statement"]
            if candidate.casefold() == entry["statement"].casefold():
                continue
            if any(candidate.casefold() == kept.casefold() for kept in distractors):
                continue
            distractors.append(candidate)
            if len(distractors) >= _QUIZ_MAX_OPTIONS - 1:
                break

        if len(distractors) < _QUIZ_MIN_OPTIONS - 1:
            continue

        quiz.append({
            "id": f"q-{len(quiz) + 1}",
            "topic": entry["topic"],
            "question": _QUIZ_STEMS[len(quiz) % len(_QUIZ_STEMS)].format(topic=entry["topic"]),
            "options": [entry["statement"], *distractors],
            "correct_index": 0,
            "explanation": f"The lecture said: {entry['statement']}",
        })

    return _balance_quiz_options(quiz)

def _clean_option_text(text: str) -> str:
    """
    Sanitizes AI-generated option labels to clean, plain, consistently formatted text.
    Strips accidental Markdown / HTML formatting syntax (bold, italics, code, headings, bullets, links)
    while preserving meaningful mathematical symbols, punctuation, parentheses, numbers, and formulas.
    """
    if not isinstance(text, str):
        return text

    s = text.strip()

    # 1. Remove HTML tags
    s = re.sub(r"<[^>]+>", "", s)

    # 2. Markdown links: [anchor text](http://...) -> anchor text
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)

    # 3. Heading syntax at start of string (e.g. "### Heading" -> "Heading")
    s = re.sub(r"^#{1,6}\s+", "", s)

    # 4. Leading bullet points or numbers (e.g. "- Point", "* Point", "1. Point")
    s = re.sub(r"^[\*\-\+]\s+", "", s)
    s = re.sub(r"^\d+\.\s+", "", s)

    # 5. Bold & Italic markdown:
    # ***text*** or ___text___ -> text
    s = re.sub(r"\*{3}([^*]+)\*{3}", r"\1", s)
    s = re.sub(r"_{3}([^_]+)_{3}", r"\1", s)
    # **text** or __text__ -> text
    s = re.sub(r"\*{2}([^*]+)\*{2}", r"\1", s)
    s = re.sub(r"_{2}([^_]+)_{2}", r"\1", s)
    # *text* or _text_ (non-word boundary aware for italic)
    s = re.sub(r"\*([^*]+)\*", r"\1", s)
    s = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", s)

    # 6. Inline backtick code: `code` -> code
    s = re.sub(r"`([^`]+)`", r"\1", s)

    # 7. Normalize duplicate spaces and strip edges
    s = re.sub(r"\s+", " ", s).strip()

    return s

def _balance_quiz_options(quiz: List[Dict]) -> List[Dict]:
    """
    Ensures that correct answers are naturally and evenly distributed
    across positions A (0), B (1), C (2), and D (3), and guarantees that
    all option labels are cleanly sanitized with no formatting leaks.
    Guarantees that the semantic meaning, factually correct answer,
    and correct_index are 100% synchronized and preserved.
    """
    if not quiz:
        return quiz

    n = len(quiz)
    # Generate balanced base positions e.g. for 10 Qs: [0, 1, 2, 3, 0, 1, 2, 3, 0, 1]
    base_positions = [i % 4 for i in range(n)]

    # Shuffle targets with anti-repetition smoothing (no 3 adjacent identical positions)
    for _ in range(50):
        random.shuffle(base_positions)
        has_triple = any(
            base_positions[i] == base_positions[i+1] == base_positions[i+2]
            for i in range(len(base_positions) - 2)
        )
        if not has_triple:
            break

    for idx, q in enumerate(quiz):
        current_options = [_clean_option_text(opt) for opt in q.get("options", [])]
        correct_idx = q.get("correct_index", 0)

        if not current_options or correct_idx >= len(current_options):
            continue

        # Extract the factually correct answer text (already cleaned)
        correct_text = current_options[correct_idx]

        # Extract distractors (already cleaned)
        distractors = [opt for i, opt in enumerate(current_options) if i != correct_idx]
        random.shuffle(distractors)

        target_pos = base_positions[idx] % len(current_options)

        # Assemble new options with correct_text placed at target_pos
        new_options = list(distractors)
        new_options.insert(target_pos, correct_text)

        q["options"] = new_options
        q["correct_index"] = target_pos

    return quiz

def _clean_flashcard_text(value: Any) -> str:
    """Remove note-formatting artifacts without changing the lecture meaning."""
    text = str(value or "")
    text = re.sub(r"<!--\s*lectra-start:[^>]+-->", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\[?\s*[⏱]?\s*\d{1,2}:\d{2}(?::\d{2})?\s*\]?", "", text)
    text = re.sub(r"\*\*(?:Key Fact|Definition|Key Point)\*\*\s*:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\*{1,3}([^*]+)\*{1,3}", r"\1", text)
    text = re.sub(r"^[^A-Za-z0-9]+", "", text)
    # Removing a cue marker can leave a space before the sentence's full stop.
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    # A bullet quoted from the transcript arrives wrapped in quotes; the opening
    # one is already gone, and a stranded closing quote must not reach the quiz.
    text = re.sub(r"[\"'`\u2018\u2019\u201c\u201d\s]+$", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _build_flashcards(notes_md: str, topics: List[Dict]) -> List[Dict]:
    """Build one grounded recall card for every meaningful lecture topic.

    The previous implementation stopped at ten cards, so unrelated long
    lectures always looked the same and later content was dropped. Deck size
    now follows the topics extracted from the actual video lecture.
    """
    cards: List[Dict[str, Any]] = []
    seen_fronts = set()

    def add_card(front: Any, back: Any, topic: Any = "") -> bool:
        clean_front = _clean_flashcard_text(front)
        clean_back = _clean_flashcard_text(back)
        key = clean_front.casefold()
        if not clean_front or not clean_back or key in seen_fronts:
            return False
        seen_fronts.add(key)
        card = {
            "id": f"fc-{len(cards) + 1}",
            "front": clean_front,
            "back": clean_back,
        }
        clean_topic = _clean_flashcard_text(topic)
        if clean_topic:
            card["topic"] = clean_topic
        cards.append(card)
        return True

    # One card per topic keeps the deck proportional to the lecture. Prefer an
    # explicit Q&A fact when one exists; otherwise use the topic's key points.
    for topic in topics:
        title = _clean_flashcard_text(topic.get("title"))
        lowered_title = title.casefold()
        points = [
            _clean_flashcard_text(point)
            for point in (topic.get("key_points") or [])
            if _clean_flashcard_text(point)
        ]
        if (
            not title
            or not points
            or "welcome back" in lowered_title
            or "youtube channel" in lowered_title
        ):
            continue

        added = False
        for clean_point in points:
            if "?" not in clean_point:
                continue
            question, answer = clean_point.split("?", 1)
            if answer.strip():
                added = add_card(f"{question.strip()}?", answer, title)
                if added:
                    break

        if not added:
            topic_question = title.split("?", 1)[0].strip() + "?" if "?" in title else ""
            add_card(
                topic_question or f"What does the lecture explain about {title}?",
                " ".join(points[:2]),
                title,
            )

    # Very old packs may not have usable topics. Keep a grounded fallback for
    # them instead of leaving the flashcard view empty.
    if not cards:
        for term in re.findall(r"\*\*([^*]+)\*\*", notes_md):
            clean_term = _clean_flashcard_text(term)
            lowered_term = clean_term.casefold()
            if (
                len(clean_term) <= 3
                or len(clean_term) >= 80
                or len(clean_term.split()) > 8
                or lowered_term in {"key fact", "key point", "definition"}
            ):
                continue
            match = re.search(
                r"([^.\n]*?\*\*" + re.escape(term) + r"\*\*[^.\n]*?\.)",
                notes_md,
            )
            if match:
                add_card(f"What is {clean_term}?", match.group(1), clean_term)

    if not cards:
        fallback_title = _clean_flashcard_text(topics[0].get("title")) if topics else ""
        add_card(
            "What is the primary lecture focus?",
            fallback_title or "Core lecture concepts",
        )

    return cards


def ensure_study_pack_flashcards(study_pack: Dict[str, Any]) -> Dict[str, Any]:
    """Repair incomplete legacy decks from their own saved notes and topics."""
    if not isinstance(study_pack, dict):
        return study_pack

    topics = study_pack.get("topics") if isinstance(study_pack.get("topics"), list) else []
    rebuilt = _build_flashcards(str(study_pack.get("notes_markdown") or ""), topics)
    existing = study_pack.get("flashcards") if isinstance(study_pack.get("flashcards"), list) else []
    valid_existing = [
        card for card in existing
        if isinstance(card, dict)
        and _clean_flashcard_text(card.get("front") or card.get("question") or card.get("term"))
        and _clean_flashcard_text(card.get("back") or card.get("answer") or card.get("definition"))
    ]

    stored_version = study_pack.get("flashcard_generation_version", 0)
    try:
        stored_version = int(stored_version)
    except (TypeError, ValueError):
        stored_version = 0

    if rebuilt and (
        stored_version < FLASHCARD_GENERATION_VERSION
        or len(rebuilt) != len(valid_existing)
    ):
        study_pack["flashcards"] = rebuilt
        study_pack["flashcard_backfill_version"] = FLASHCARD_GENERATION_VERSION
    study_pack["flashcard_generation_version"] = FLASHCARD_GENERATION_VERSION
    return study_pack

def _build_revision_plan(topics: List[Dict]) -> List[Dict]:
    """Generates a spaced-repetition revision schedule mapped to lecture subtopics."""
    # Heading emoji are for the notes page, not for a plan the student reads.
    topic_titles = [
        re.sub(r"^[^\w\[]*\s*", "", str(t.get("title") or "")).strip() for t in topics
    ]
    topic_titles = [title for title in topic_titles if title]
    
    return [
        {
            "stage": "24 Hours (Immediate Recall)",
            "interval": "Day 1",
            "priority": "High",
            "goal": "Review core definitions and key facts to consolidate short-term memory.",
            "topics": topic_titles[:2] if topic_titles else ["Lecture Overview"]
        },
        {
            "stage": "3 Days (Reinforcement)",
            "interval": "Day 3",
            "priority": "High",
            "goal": "Re-examine comparison tables and diagram relationships.",
            "topics": topic_titles[1:3] if len(topic_titles) > 1 else topic_titles
        },
        {
            "stage": "7 Days (Weekly Review)",
            "interval": "Day 7",
            "priority": "Medium",
            "goal": "Solve interactive quiz questions and test recall via flashcards.",
            "topics": topic_titles[2:4] if len(topic_titles) > 2 else topic_titles
        },
        {
            "stage": "14 Days (Pre-Exam Polish)",
            "interval": "Day 14",
            "priority": "Medium",
            "goal": "Attempt basic and intermediate interview prep questions.",
            "topics": topic_titles
        },
        {
            "stage": "30 Days (Mastery Verification)",
            "interval": "Day 30",
            "priority": "Low",
            "goal": "Final quick scan of exam focus callouts and master summary.",
            "topics": topic_titles
        }
    ]

def _build_interview_questions(notes_md: str, topics: List[Dict]) -> Dict[str, List[Dict]]:
    """Question/answer pairs whose answers are the lecturer's own points.

    Stems stay neutral ("what did the lecture say about X") so nothing is
    attributed to the lecture that it did not cover.
    """
    del notes_md
    buckets: Dict[str, List[Dict]] = {"basic": [], "intermediate": [], "advanced": []}
    stems = {
        "basic": "What did the lecture say about {title}?",
        "intermediate": "Explain {title} the way the lecture explained it.",
        "advanced": "What details and examples did the lecture give about {title}?",
    }
    prefixes = {"basic": "ib", "intermediate": "ii", "advanced": "ia"}

    for index, topic in enumerate(topics):
        title = _clean_flashcard_text(topic.get("title"))
        points = [
            _clean_flashcard_text(point)
            for point in (topic.get("key_points") or [])
            if _clean_flashcard_text(point)
        ]
        if not title or not points:
            continue

        bucket = ("basic", "intermediate", "advanced")[index % 3]
        buckets[bucket].append({
            "id": f"{prefixes[bucket]}-{len(buckets[bucket]) + 1}",
            "question": stems[bucket].format(title=title),
            "answer": " ".join(points[:2]),
        })

    return buckets
