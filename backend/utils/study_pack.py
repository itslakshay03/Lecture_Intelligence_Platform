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
_CUE_TIME_RE = r'\[?⏱?\s*(?:(\d{1,2}):)?(\d{1,3}):(\d{2})\]?'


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

def _extract_grounded_timestamps(
    topics: List[Dict],
    notes_md: str,
    transcript_text: str = "",
    duration: float = 0.0,
    video_id: str = ""
) -> List[Dict]:
    """
    Extracts real, grounded topic timestamps based on actual video duration and transcript timing.
    Strictly validates against actual video duration:
      - 0 <= sec < duration
      - Chronological order
      - No fabricated equal intervals (e.g. 08:05, 16:10)
    """
    # 1. Gather all transcript cues [⏱ MM:SS] from transcript_text and notes_md
    cues = []
    combined_source = f"{transcript_text}\n{notes_md}"
    for m in re.finditer(_CUE_TIME_RE + r'\s*([^\[\n]+)?', combined_source):
        total_sec = _cue_to_seconds(m.group(1), m.group(2), m.group(3))
        if total_sec < 0:
            continue
        if duration > 0 and total_sec >= duration:
            continue
        text_snippet = (m.group(4) or "").strip()
        cues.append({
            "sec": total_sec,
            "time": _fmt_hms(total_sec),
            "text": text_snippet
        })

    # Sort cues chronologically and deduplicate by second
    cues.sort(key=lambda x: x["sec"])
    unique_cues = []
    seen_secs = set()
    for c in cues:
        if c["sec"] not in seen_secs:
            seen_secs.add(c["sec"])
            unique_cues.append(c)
    cues = unique_cues

    grounded_list = [
        {"time": "00:00", "sec": 0, "label": "Lecture Introduction & Overview"}
    ]
    used_secs = {0}

    # 2. Map each topic to real transcript/cue timing
    for idx, t in enumerate(topics):
        title = t.get("title", f"Topic {idx + 1}")
        clean_title = re.sub(r"^[⚙️🔄💻📐🏗️📊📘📌🔍🌳⭐🌲🔢🎯🎮🧩🎲⏱️⏰🕐️\s]+", "", title).strip()
        
        # Check if topic content itself has an explicit [⏱ MM:SS] / [⏱ H:MM:SS]
        matched_sec = None
        matched_time = None

        content_match = re.search(_CUE_TIME_RE, t.get("content", "") + " " + title)
        if content_match:
            cand_sec = _cue_to_seconds(content_match.group(1), content_match.group(2), content_match.group(3))
            if cand_sec >= 0 and (duration <= 0 or cand_sec < duration):
                matched_sec = cand_sec
                matched_time = _fmt_hms(cand_sec)

        # If not found directly, find where topic keywords appear in transcript cues
        if matched_sec is None and cues:
            # Extract distinct search terms
            terms = [
                w.lower() for w in re.findall(r'[a-zA-Z0-9*]+', clean_title)
                if len(w) >= 3 or w.lower() in ('a*', 'bfs', 'dfs', 'ids', 'csp', 'sql', 'tcp', 'udp')
            ]
            best_cue = None
            best_score = 0
            for cue in cues:
                if cue["sec"] in used_secs:
                    continue
                cue_lower = cue["text"].lower()
                score = sum(1 for term in terms if term in cue_lower)
                if any(acro in cue_lower for acro in ('bfs', 'dfs', 'a*') if acro in terms):
                    score += 2
                if score > best_score and score >= 1:
                    best_score = score
                    best_cue = cue

            if best_cue and (duration <= 0 or best_cue["sec"] < duration):
                matched_sec = best_cue["sec"]
                matched_time = best_cue["time"]

        # Assign to topic if valid
        if matched_sec is not None and matched_sec not in used_secs and (duration <= 0 or matched_sec < duration):
            used_secs.add(matched_sec)
            t["seconds"] = matched_sec
            t["timestamp"] = matched_time
            grounded_list.append({
                "time": matched_time,
                "sec": matched_sec,
                "label": clean_title or f"Topic {idx + 1}"
            })

    # Sort final timestamp list chronologically
    grounded_list.sort(key=lambda x: x["sec"])

    # Strict validation: filter out any timestamp >= duration (if duration known)
    if duration > 0:
        grounded_list = [item for item in grounded_list if item["sec"] < duration and item["sec"] >= 0]

    return grounded_list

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
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Maps generated topics to real caption boundaries and returns timed + full maps."""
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
            candidate = snap_to_segment(proposed, segments)
            if candidate:
                matched_segment = candidate
        if matched_segment is None and segments:
            matched_segment = _match_topic_segment(topic, segments, last_matched_seconds)

        start_seconds = None
        if matched_segment is not None:
            candidate_seconds = int(matched_segment["start_seconds"])
            # The synthetic introduction already represents the first caption.
            # Do not turn a generated topic grounded to that same caption into
            # a second, untimed row at the end of the content map.
            if candidate_seconds in used_seconds:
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


def parse_notes_to_study_pack(
    notes_md: str,
    video_id: str,
    duration: float = 0.0,
    transcript_text: str = "",
    transcript_segments: List[Dict] | None = None,
    metadata: Dict[str, Any] | None = None,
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
        "interview_questions": interview_questions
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

def _build_quiz_questions(notes_md: str, topics: List[Dict]) -> List[Dict]:
    """Generates structured multiple choice quiz questions derived from lecture notes."""
    quiz = []
    q_id = 1

    for t in topics:
        title = t["title"]
        points = t["key_points"]
        
        if len(points) >= 2:
            fact1 = _clean_option_text(points[0])
            fact2 = _clean_option_text(points[1])
            quiz.append({
                "id": f"q-{q_id}",
                "topic": title,
                "question": f"Which statement regarding {title} is strictly correct based on the lecture?",
                "options": [
                    fact1,
                    f"It contradicts the core principle of {title}.",
                    f"It is completely handled outside OS memory space.",
                    f"It eliminates all resource requirements."
                ],
                "correct_index": 0,
                "explanation": f"As covered in the lecture: {fact1}"
            })
            q_id += 1
            
            quiz.append({
                "id": f"q-{q_id}",
                "topic": title,
                "question": f"In the context of {title}, what key property was emphasized by the lecturer?",
                "options": [
                    f"It operates without any data structures.",
                    fact2,
                    f"It requires manual memory deallocation per thread.",
                    f"It is restricted to single-threaded CPU architectures."
                ],
                "correct_index": 1,
                "explanation": f"Lecture note detail: {fact2}"
            })
            q_id += 1

    if not quiz:
        quiz.append({
            "id": "q-1",
            "topic": "General Concept",
            "question": "What is the primary goal of this lecture material?",
            "options": [
                "To explain technical computer science concepts with clear grounding.",
                "To generate raw transcript quotes.",
                "To list unrelated textbook formulas.",
                "To avoid defining key terminology."
            ],
            "correct_index": 0,
            "explanation": "LectraAI converts lectures into clear, student-friendly college study guides."
        })

    return _balance_quiz_options(quiz[:10])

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
    topic_titles = [t["title"] for t in topics]
    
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
    """Generates basic, intermediate, and advanced interview questions derived from lecture notes."""
    basic = []
    intermediate = []
    advanced = []
    
    for idx, t in enumerate(topics):
        title = t["title"]
        points = t["key_points"]
        summary = points[0] if points else f"Explained in {title}."
        
        if idx % 3 == 0:
            basic.append({
                "id": f"ib-{idx+1}",
                "question": f"Define {title} in simple terms. What is its fundamental role?",
                "answer": summary
            })
        elif idx % 3 == 1:
            intermediate.append({
                "id": f"ii-{idx+1}",
                "question": f"How does {title} handle resource allocation or execution compared to alternative approaches?",
                "answer": summary + " " + (points[1] if len(points) > 1 else "")
            })
        else:
            advanced.append({
                "id": f"ia-{idx+1}",
                "question": f"What are the architectural trade-offs and common performance pitfalls associated with {title}?",
                "answer": summary + " " + (points[-1] if len(points) > 1 else "")
            })
            
    if not basic:
        basic.append({
            "id": "ib-1",
            "question": "What is the core takeaway of this lecture?",
            "answer": "Refer to the comprehensive study guide notes section."
        })
        
    return {
        "basic": basic,
        "intermediate": intermediate,
        "advanced": advanced
    }
