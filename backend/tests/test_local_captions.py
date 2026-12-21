"""Local caption parsing: the pipeline must run without YouTube."""

from services.transcript import parse_local_captions


SRT = """1
00:00:00,000 --> 00:00:05,500
Today we will look at the process states in an operating system.

2
00:00:06,000 --> 00:00:11,500
A process moves between ready, running and waiting.

3
00:00:12,000 --> 00:00:17,500
<i>In time slicing</i> each process gets a fixed quantum of CPU time.
"""

VTT = """WEBVTT

00:00 --> 00:04
First line of the lecture.

00:05.500 --> 00:09.250
Second line, with {\\an8}a caption tag.
"""


def test_srt_produces_the_same_shape_as_a_fetched_transcript(tmp_path):
    path = tmp_path / "lecture.srt"
    path.write_text(SRT, encoding="utf-8")

    text, duration, segments = parse_local_captions(path)

    assert duration == 17.5
    assert [round(segment["start_seconds"], 1) for segment in segments] == [0.0, 6.0, 12.0]
    assert segments[0]["text"].startswith("Today we will look at the process states")
    assert "[⏱ 00:00]" in text
    assert "[⏱ 00:06]" in text
    assert "[⏱ 00:12]" in text
    # Caption markup is stripped, the words are kept.
    assert "<i>" not in text
    assert "In time slicing each process gets a fixed quantum of CPU time" in text


def test_vtt_is_supported(tmp_path):
    path = tmp_path / "lecture.vtt"
    path.write_text(VTT, encoding="utf-8")

    text, duration, segments = parse_local_captions(path)

    assert duration == 9.25
    assert len(segments) == 2
    assert "Second line, with a caption tag." in segments[1]["text"]
    assert "WEBVTT" not in text


def test_plain_text_keeps_words_but_invents_no_times(tmp_path):
    path = tmp_path / "lecture.txt"
    path.write_text("A transcript with no timings at all. It has two sentences.", encoding="utf-8")

    text, duration, segments = parse_local_captions(path)

    assert segments == []
    assert duration == 0.0
    assert "A transcript with no timings at all" in text
    assert "[" not in text


def test_a_pasted_transcript_panel_is_read_as_cues(tmp_path):
    """YouTube's transcript panel copies as `0:06 text`, not as SRT blocks."""
    from services import transcript as transcript_module

    path = tmp_path / "pasted.txt"
    path.write_text(
        "0:06 Scheduling is the OS deciding which process runs.\n"
        "0:12 It saves the registers of the old process.\n"
        "1:02:03 A bare stamp, with its words on the next line.\n"
        "and the rest of that sentence.\n",
        encoding="utf-8",
    )

    text, duration, segments = transcript_module.parse_local_captions(path)

    assert [segment["start_seconds"] for segment in segments] == [6.0, 12.0, 3723.0]
    assert segments[0]["text"].startswith("Scheduling is the OS")
    assert segments[2]["text"].endswith("rest of that sentence.")
    assert "0:12" in text or "00:12" in text
    assert duration == 3727.0


def test_srt_files_still_take_the_srt_path(tmp_path):
    from services import transcript as transcript_module

    path = tmp_path / "lecture.srt"
    path.write_text(
        "1\n00:00:00,000 --> 00:00:05,500\nFirst line.\n\n"
        "2\n00:00:06,000 --> 00:00:11,500\nSecond line.\n",
        encoding="utf-8",
    )

    _, duration, segments = transcript_module.parse_local_captions(path)

    assert len(segments) == 2
    assert segments[0]["start_seconds"] == 0.0
    assert duration == 11.5
