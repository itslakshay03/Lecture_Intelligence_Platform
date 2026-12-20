"""Canonical timestamp and timed-transcript normalization helpers."""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional


_START_FIELDS = (
    "start_seconds", "startSeconds", "start_time", "startTime",
    "timestamp", "time", "offset", "seconds", "sec", "start",
)
_END_FIELDS = ("end_seconds", "endSeconds", "end_time", "endTime", "end")
_DURATION_FIELDS = ("duration_seconds", "durationSeconds", "duration")


def normalize_timestamp(value: Any) -> Optional[float]:
    """Normalizes numeric, seconds-string, MM:SS, or HH:MM:SS input."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else None

    raw = str(value).strip()
    if not raw:
        return None
    try:
        number = float(raw)
        return number if math.isfinite(number) and number >= 0 else None
    except ValueError:
        pass

    parts = raw.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        values = [float(part.strip()) for part in parts]
    except ValueError:
        return None
    if any(not math.isfinite(part) or part < 0 for part in values):
        return None

    if len(values) == 2:
        minutes, seconds = values
        if seconds >= 60:
            return None
        return minutes * 60 + seconds

    hours, minutes, seconds = values
    if minutes >= 60 or seconds >= 60:
        return None
    return hours * 3600 + minutes * 60 + seconds


def format_timestamp(value: Any) -> str:
    """Formats normalized seconds as MM:SS or H:MM:SS."""
    seconds = normalize_timestamp(value)
    if seconds is None:
        return ""
    total = max(0, int(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _first_present(data: Dict[str, Any], fields: Iterable[str]) -> Any:
    for field in fields:
        if field in data and data[field] is not None:
            return data[field]
    return None


def normalize_transcript_segments(
    segments: Any,
    duration: Any = None,
) -> List[Dict[str, Any]]:
    """Normalizes provider segment aliases into one ordered canonical schema."""
    if not isinstance(segments, list):
        return []
    video_duration = normalize_timestamp(duration)
    normalized: List[Dict[str, Any]] = []

    for original_index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            continue
        start = normalize_timestamp(_first_present(segment, _START_FIELDS))
        text = " ".join(str(segment.get("text") or "").split()).strip()
        if start is None or not text:
            continue
        if video_duration is not None and start >= video_duration:
            continue

        end = normalize_timestamp(_first_present(segment, _END_FIELDS))
        segment_duration = normalize_timestamp(_first_present(segment, _DURATION_FIELDS))
        if end is None and segment_duration is not None:
            end = start + segment_duration
        if end is not None and end < start:
            end = None
        if video_duration is not None and end is not None:
            end = min(end, video_duration)

        normalized.append({
            "start_seconds": start,
            "end_seconds": end,
            "text": text,
            "_source_index": original_index,
        })

    normalized.sort(key=lambda item: (item["start_seconds"], item["_source_index"]))
    deduplicated: List[Dict[str, Any]] = []
    seen = set()
    for segment in normalized:
        key = (round(segment["start_seconds"], 3), segment["text"])
        if key in seen:
            continue
        seen.add(key)
        deduplicated.append(segment)

    for index, segment in enumerate(deduplicated):
        if segment["end_seconds"] is None:
            next_start = deduplicated[index + 1]["start_seconds"] if index + 1 < len(deduplicated) else None
            segment["end_seconds"] = next_start
        segment.pop("_source_index", None)
    return deduplicated


def snap_to_segment(value: Any, segments: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Returns the real transcript segment nearest to a proposed timestamp."""
    seconds = normalize_timestamp(value)
    if seconds is None or not segments:
        return None
    return min(segments, key=lambda segment: abs(segment["start_seconds"] - seconds))
