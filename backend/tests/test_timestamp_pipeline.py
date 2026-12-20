import json

from services.transcript import _parse_json3_segments, _parse_srv_segments, _segments_to_timestamped_text
from utils.study_pack import enrich_study_pack_content_map, parse_notes_to_study_pack
from utils.timestamps import format_timestamp, normalize_timestamp, normalize_transcript_segments
from main import repair_study_pack_timestamps


def test_timestamp_normalization_and_formatting():
    cases = [
        (0, 0, "00:00"),
        (67, 67, "01:07"),
        (188, 188, "03:08"),
        (3599, 3599, "59:59"),
        (3665, 3665, "1:01:05"),
        ("125", 125, "02:05"),
        ("02:05", 125, "02:05"),
        ("00:02:05", 125, "02:05"),
        ("00:02:05.500", 125.5, "02:05"),
    ]
    for raw, seconds, display in cases:
        assert normalize_timestamp(raw) == seconds
        assert format_timestamp(raw) == display


def test_invalid_and_missing_timestamps():
    for value in (None, "", "bad", -1, "01:61", "00:61:00", float("nan")):
        assert normalize_timestamp(value) is None


def test_zero_value_and_aliases_are_preserved_and_bounded():
    segments = normalize_transcript_segments([
        {"start": 0, "duration": 2.5, "text": "intro"},
        {"startTime": "01:07", "durationSeconds": 4, "text": "topic"},
        {"start_seconds": 999, "text": "outside"},
        {"start_seconds": None, "text": "missing"},
    ], duration=120)
    assert [item["start_seconds"] for item in segments] == [0, 67]
    assert segments[0]["end_seconds"] == 2.5


def test_json3_and_srv_preserve_provider_boundaries():
    json3 = {"events": [
        {"tStartMs": 0, "dDurationMs": 1200, "segs": [{"utf8": "Welcome"}]},
        {"tStartMs": 188500, "dDurationMs": 3000, "segs": [{"utf8": "Multitasking"}]},
    ]}
    assert [s["start_seconds"] for s in _parse_json3_segments(json3)] == [0, 188.5]

    srv = '<transcript><text start="0" dur="1.2">Welcome</text><text start="67" dur="2">Topic</text></transcript>'
    assert [s["start_seconds"] for s in _parse_srv_segments(srv)] == [0, 67]


def test_content_map_uses_real_segments_and_keeps_unmatched_topic_untimed():
    notes = """# Operating Systems

## Multiprogramming
- CPU utilization with multiple processes.

## Multitasking
- Time slicing and rapid CPU switching.

## Unmentioned Appendix
- This section cannot be grounded.
"""
    segments = [
        {"start_seconds": 0, "duration_seconds": 8, "text": "Welcome to operating systems"},
        {"start_seconds": 67, "duration_seconds": 8, "text": "Multiprogramming improves CPU utilization with multiple processes"},
        {"start_seconds": 188, "duration_seconds": 8, "text": "Multitasking uses time slicing and rapid CPU switching"},
        {"start_seconds": 500, "duration_seconds": 8, "text": "outside the known video duration"},
    ]
    pack = parse_notes_to_study_pack(
        notes,
        "abcdefghijk",
        duration=300,
        transcript_text=_segments_to_timestamped_text(segments),
        transcript_segments=segments,
    )
    assert [item["start_seconds"] for item in pack["timestamps"]] == [0, 67, 188]
    assert [item["start_seconds"] for item in pack["content_map"]][-1] is None
    assert all(item["start_seconds"] < 300 for item in pack["timestamps"])


def test_intro_topic_grounded_at_zero_does_not_create_duplicate_untimed_row():
    notes = """# Cloud Computing

## Welcome back to my channel
<!-- lectra-start: 00:00 -->
- Welcome back to my YouTube channel.

## Cloud Service Models
<!-- lectra-start: 05:00 -->
- SaaS, PaaS, and IaaS are the main service models.
"""
    segments = [
        {"start_seconds": 0, "duration_seconds": 5, "text": "Welcome back to my YouTube channel"},
        {"start_seconds": 300, "duration_seconds": 5, "text": "SaaS PaaS and IaaS are service models"},
    ]

    pack = parse_notes_to_study_pack(
        notes,
        "abcdefghijk",
        duration=600,
        transcript_segments=segments,
    )

    assert [item["start_seconds"] for item in pack["content_map"]] == [0, 300]
    assert all(item["start_seconds"] is not None for item in pack["content_map"])


def test_llm_timestamp_is_snapped_to_nearest_real_segment():
    notes = """# Networking

## Subnet Mask
<!-- lectra-start: 03:10 -->
- A subnet mask separates network and host portions.
"""
    segments = [
        {"start_seconds": 180, "text": "previous caption"},
        {"start_seconds": 188.4, "text": "subnet mask separates network and host portions"},
        {"start_seconds": 205, "text": "next caption"},
    ]
    pack = parse_notes_to_study_pack(notes, "abcdefghijk", duration=240, transcript_segments=segments)
    assert any(item["start_seconds"] == 188 for item in pack["timestamps"])


def test_explicit_topic_times_are_sorted_even_when_notes_use_another_order():
    notes = """# Scheduling

## Later Topic
<!-- lectra-start: 05:11 -->
- Later material.

## Earlier Topic
<!-- lectra-start: 02:07 -->
- Earlier material.
"""
    segments = [
        {"start_seconds": 0.4, "text": "introduction"},
        {"start_seconds": 127.3, "text": "earlier material"},
        {"start_seconds": 311.4, "text": "later material"},
    ]
    pack = parse_notes_to_study_pack(notes, "abcdefghijk", duration=393, transcript_segments=segments)
    assert [item["start_seconds"] for item in pack["timestamps"]] == [0, 127, 311]


def test_study_pack_timestamp_schema_survives_json_round_trip():
    notes = """# Lecture

## Timed Topic
<!-- lectra-start: 01:07 -->
- Grounded explanation.
"""
    pack = parse_notes_to_study_pack(
        notes,
        "abcdefghijk",
        duration=120,
        transcript_segments=[{"start_seconds": 67.2, "duration_seconds": 4, "text": "grounded explanation"}],
    )
    restored = json.loads(json.dumps(pack))
    assert restored["transcript_segments"][0]["start_seconds"] == 67.2
    assert restored["timestamps"][0]["start_seconds"] == 67
    assert restored["content_map"][0]["time"] == "01:07"


def test_legacy_unconditional_zero_is_not_presented_as_grounded():
    legacy = {
        "video_duration": 300,
        "timestamps": [{"time": "00:00", "sec": 0, "label": "Lecture Introduction & Overview"}],
        "topics": [{"title": "Actual Topic", "key_points": ["Explanation"]}],
    }
    upgraded = enrich_study_pack_content_map(legacy)
    assert upgraded["timestamps"] == []
    assert upgraded["content_map"] == [{
        "label": "Actual Topic",
        "description": "Explanation",
        "start_seconds": None,
        "time": None,
        "grounding": None,
    }]


def test_legacy_pack_is_backfilled_from_real_segments_and_saved_schema():
    legacy = {
        "video_id": "abcdefghijk",
        "title": "Operating Systems",
        "video_duration": 300,
        "timestamps": [{"time": "00:00", "sec": 0, "label": "Lecture Introduction & Overview"}],
        "content_map": [{"label": "Only old partial item", "start_seconds": None}],
        "topics": [
            {"title": "Multiprogramming", "key_points": ["CPU utilization"]},
            {"title": "Time Sharing", "key_points": ["Fast response"]},
        ],
    }
    segments = [
        {"start_seconds": 0.4, "text": "lecture introduction"},
        {"start_seconds": 67.2, "text": "multiprogramming improves CPU utilization"},
        {"start_seconds": 188.6, "text": "translated wording for the remaining section"},
    ]
    fetch_calls = []

    def fetcher(url):
        fetch_calls.append(url)
        return "transcript", "4-6", "abcdefghijk", 300, {"channel": "Teacher"}, segments

    def aligner(unmatched, supplied_segments):
        assert [item["topic_index"] for item in unmatched] == [1]
        assert supplied_segments == normalize_transcript_segments(segments, 300)
        return [{"topic_index": 1, "start_seconds": 188.6}]

    repaired = repair_study_pack_timestamps(legacy, "abcdefghijk", fetcher, aligner)
    assert fetch_calls == ["https://www.youtube.com/watch?v=abcdefghijk"]
    assert repaired["channel"] == "Teacher"
    assert repaired["timestamp_backfill_version"] == 1
    assert repaired["timestamp_alignment_version"] == 1
    assert [item["start_seconds"] for item in repaired["timestamps"]] == [0, 67, 188]
    assert all(item["start_seconds"] is not None for item in repaired["content_map"])


def test_backfill_does_not_refetch_when_segments_are_already_cached():
    pack = {
        "video_id": "abcdefghijk",
        "video_duration": 120,
        "transcript_segments": [
            {"start_seconds": 12.5, "text": "database schema architecture"},
        ],
        "topics": [{"title": "Schema Architecture", "key_points": []}],
    }

    def unexpected_fetch(_url):
        raise AssertionError("cached transcript segments must avoid a network fetch")

    repaired = repair_study_pack_timestamps(pack, "abcdefghijk", unexpected_fetch, lambda *_: [])
    assert repaired["timestamps"][0]["start_seconds"] == 12
