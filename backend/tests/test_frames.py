"""Tests for the optional on-screen frame stage (services/frames.py).

No ffmpeg, no network and no API key is used here: the download, extraction and
vision steps are replaced with fakes, and the checks cover the parts that must
be right every time — caching, placement in the notes, cropping rules, URL
containment and PDF inlining.
"""

import json

import pytest

from services import frames as frames_module
from utils.markdown_to_html import convert_markdown_to_html


NOTES = """# 📘 Operating Systems

### 📌 Overview
Two execution models.

## ⚙️ Multiprogramming
<!-- lectra-start: 00:00 -->
- Multiprogramming keeps the CPU busy [00:00].

## ⚙️ Multitasking
<!-- lectra-start: 03:08 -->
- Multitasking gives every process a time slice [03:08].
"""


def test_prepare_is_inert_when_the_flag_is_off(monkeypatch):
    monkeypatch.setattr(frames_module, "FRAME_NOTES_ENABLED", False)
    called = []
    monkeypatch.setattr(frames_module, "_download_video", lambda *a, **k: called.append("download"))
    assert frames_module.prepare("abcdefghijk") == []
    assert called == []


def test_prepare_caches_frames_per_video(monkeypatch, tmp_path):
    monkeypatch.setattr(frames_module, "FRAME_NOTES_ENABLED", True)
    monkeypatch.setattr(frames_module, "FRAMES_DIR", tmp_path / "frames")

    calls = {"download": 0, "extract": 0, "vision": 0}
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fake-video")
    frame_a = tmp_path / "a.jpg"
    frame_b = tmp_path / "b.jpg"
    frame_a.write_bytes(b"frame-a")
    frame_b.write_bytes(b"frame-b")

    monkeypatch.setattr(frames_module, "_download_video", lambda *a, **k: (calls.__setitem__("download", calls["download"] + 1), video)[1])

    def fake_collect(_video, _work, duration=0.0):
        calls["extract"] += 1
        return [(frame_a, 12.0), (frame_b, 200.0)]

    monkeypatch.setattr(frames_module, "collect_frames", fake_collect)

    def fake_transcribe(paths):
        calls["vision"] += 1
        return (
            [
                {"index": 0, "batch_index": 0, "text": "PROCESS STATES | READY", "has_diagram": True,
                 "kind": "diagram", "box": None},
                {"index": 1, "batch_index": 1, "text": "TIME SLICE", "has_diagram": False,
                 "kind": "none", "box": None},
            ],
            {"calls": 1, "input_tokens": 900, "output_tokens": 40},
        )

    monkeypatch.setattr(frames_module, "transcribe_frames", fake_transcribe)

    first = frames_module.prepare("abcdefghijk", duration=300)
    assert [record["time"] for record in first] == ["00:12", "03:20"]
    assert first[0]["has_diagram"] is True
    assert first[0]["image"].startswith("frame_0000")
    assert first[1]["image"] is None
    assert calls == {"download": 1, "extract": 1, "vision": 1}

    # Second run must come entirely from the manifest: no download, no API call.
    second = frames_module.prepare("abcdefghijk", duration=300)
    assert second == first
    assert calls == {"download": 1, "extract": 1, "vision": 1}

    manifest = json.loads((tmp_path / "frames" / "abcdefghijk" / "frames.json").read_text())
    assert manifest["vision_usage"]["calls"] == 1
    assert manifest["settings_fingerprint"] == frames_module._settings_fingerprint()


def test_changing_a_setting_invalidates_the_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(frames_module, "FRAME_NOTES_ENABLED", True)
    monkeypatch.setattr(frames_module, "FRAMES_DIR", tmp_path / "frames")
    monkeypatch.setattr(frames_module, "_download_video", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no download")))

    directory = tmp_path / "frames" / "abcdefghijk"
    directory.mkdir(parents=True)
    (directory / "frames.json").write_text(json.dumps({
        "manifest_version": frames_module.MANIFEST_VERSION,
        "settings_fingerprint": "stale-settings",
        "video_id": "abcdefghijk",
        "frames": [{"index": 0, "time": "00:00", "has_diagram": False}],
    }))

    with pytest.raises(RuntimeError):
        frames_module.prepare("abcdefghijk")


def test_diagrams_are_placed_under_the_topic_they_appeared_with():
    frames = [
        {"index": 0, "seconds": 12.0, "time": "00:12", "image": "frame_0000.jpg",
         "has_diagram": True, "kind": "diagram", "text": "PROCESS STATES | READY | RUNNING"},
        {"index": 1, "seconds": 200.0, "time": "03:20", "image": "frame_0001.jpg",
         "has_diagram": True, "kind": "flowchart", "text": "TIME SLICE -> NEXT PROCESS"},
        {"index": 2, "seconds": 210.0, "time": "03:30", "image": None,
         "has_diagram": False, "kind": "none", "text": "just talking"},
    ]

    updated, placements = frames_module.insert_into_notes(NOTES, frames, "abcdefghijk")

    assert [placement["topic"] for placement in placements] == ["Multiprogramming", "Multitasking"]
    assert placements[0]["image"] == "/frames/abcdefghijk/frame_0000.jpg"
    assert "![Diagram shown at 00:12](/frames/abcdefghijk/frame_0000.jpg)" in updated
    assert "![Diagram shown at 03:20](/frames/abcdefghijk/frame_0001.jpg)" in updated

    # Each image lands inside its own topic block, before the next heading.
    multiprogramming = updated.split("## ⚙️ Multiprogramming")[1].split("## ⚙️ Multitasking")[0]
    multitasking = updated.split("## ⚙️ Multitasking")[1]
    assert "frame_0000.jpg" in multiprogramming
    assert "frame_0001.jpg" not in multiprogramming
    assert "frame_0001.jpg" in multitasking
    # Frames without a drawing are never embedded.
    assert "just talking" not in updated


def test_notes_without_diagrams_are_untouched():
    updated, placements = frames_module.insert_into_notes(NOTES, [], "abcdefghijk")
    assert updated == NOTES
    assert placements == []


@pytest.mark.parametrize(
    "box,expected",
    [
        ([0.1, 0.2, 0.4, 0.5], True),
        ([0.0, 0.0, 1.0, 1.0], False),      # whole frame: nothing to crop
        ([0.1, 0.1, 0.01, 0.01], False),    # too small to read
        ([0.9, 0.9, 0.4, 0.4], False),      # runs off the frame
        (None, False),
        (["a", "b", "c", "d"], False),
    ],
)
def test_crop_box_rules(box, expected):
    assert frames_module.crop_box_is_useful(box) is expected


def test_frame_urls_cannot_escape_the_frames_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(frames_module, "FRAMES_DIR", tmp_path / "frames")
    (tmp_path / "frames" / "abcdefghijk").mkdir(parents=True)
    (tmp_path / "frames" / "abcdefghijk" / "frame_0000.jpg").write_bytes(b"jpg")

    assert frames_module.resolve_frame_path("/frames/abcdefghijk/frame_0000.jpg") is not None
    assert frames_module.resolve_frame_path("/frames/abcdefghijk/../../etc/passwd") is None
    assert frames_module.resolve_frame_path("https://example.com/x.jpg") is None


def test_pdf_inlines_frames_as_data_uris(monkeypatch, tmp_path):
    monkeypatch.setattr(frames_module, "FRAMES_DIR", tmp_path / "frames")
    (tmp_path / "frames" / "abcdefghijk").mkdir(parents=True)
    (tmp_path / "frames" / "abcdefghijk" / "frame_0000.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    markdown = "## Topic\n\n![Diagram shown at 00:12](/frames/abcdefghijk/frame_0000.jpg)\n"
    html = convert_markdown_to_html(markdown, image_resolver=frames_module.image_resolver_for_pdf)

    assert "data:image/jpeg;base64," in html
    assert "/frames/abcdefghijk/frame_0000.jpg" not in html


def test_prepare_local_never_downloads_and_caches(monkeypatch, tmp_path):
    monkeypatch.setattr(frames_module, "FRAME_NOTES_ENABLED", True)
    monkeypatch.setattr(frames_module, "FRAMES_DIR", tmp_path / "frames")
    video = tmp_path / "lecture.mp4"
    video.write_bytes(b"video")
    frame = tmp_path / "f.jpg"
    frame.write_bytes(b"frame")

    def no_download(*_args, **_kwargs):
        raise AssertionError("prepare_local must not download")

    monkeypatch.setattr(frames_module, "_download_video", no_download)

    calls = {"extract": 0}
    monkeypatch.setattr(
        frames_module, "collect_frames",
        lambda _v, _w, duration=0.0: (calls.__setitem__("extract", calls["extract"] + 1), [(frame, 5.0)])[1],
    )
    monkeypatch.setattr(
        frames_module, "transcribe_frames",
        lambda paths: ([{"index": 0, "batch_index": 0, "text": "SLIDE", "has_diagram": False,
                         "kind": "none", "box": None}], {"calls": 1, "input_tokens": 10, "output_tokens": 2}),
    )

    first = frames_module.prepare_local("localabcdef", video, 30.0)
    assert [record["time"] for record in first] == ["00:05"]
    second = frames_module.prepare_local("localabcdef", video, 30.0)
    assert second == first
    assert calls["extract"] == 1

    # A YouTube run of the same id must not reuse the local cache entry.
    manifest = frames_module.load_manifest("localabcdef")
    assert manifest["settings_fingerprint"].endswith(":local")


def test_interval_scales_with_lecture_length():
    assert frames_module._interval_for(0) == frames_module.FRAME_NOTES_MIN_INTERVAL_SECONDS
    assert frames_module._interval_for(30.0) == 3.0        # short clip: sample often
    assert frames_module._interval_for(2400.0) == 20.0     # 40-minute lecture: the default


def test_the_same_slide_is_embedded_once():
    slide = {"has_diagram": True, "kind": "diagram", "image": "frame_0002.jpg",
             "text": "READY | RUNNING | WAITING"}
    frames = [
        {**slide, "index": 2, "seconds": 6.0, "time": "00:06"},
        {**slide, "index": 3, "seconds": 9.0, "time": "00:09"},   # same slide, next frame
        {**slide, "index": 4, "seconds": 30.0, "time": "00:30",
         "image": "frame_0004.jpg", "text": "TIME SLICING"},
    ]

    updated, placements = frames_module.insert_into_notes(NOTES, frames, "abcdefghijk")

    assert len(placements) == 2
    assert updated.count("frame_0002.jpg") == 1
    assert "frame_0004.jpg" in updated


def test_the_same_slide_is_recognised_when_the_reading_differs():
    """The vision pass reads one slide slightly differently from frame to frame."""
    frames = [
        {"index": 6, "seconds": 22.0, "time": "00:22", "image": "frame_0006.jpg",
         "has_diagram": True, "kind": "diagram",
         "text": "8. Page Table Diagram | virtual page 0 | virtual page 1 | frame 4 | frame 7"},
        {"index": 8, "seconds": 33.0, "time": "00:33", "image": "frame_0008.jpg",
         "has_diagram": True, "kind": "diagram",
         "text": "8. Page Table Diagram | | virtual page 0 | frame 4 | | virtual page 1 | frame 7 |"},
    ]

    updated, placements = frames_module.insert_into_notes(NOTES, frames, "abcdefghijk")

    assert len(placements) == 1
    assert updated.count("frame_0006.jpg") == 1
    assert "frame_0008.jpg" not in updated


def test_a_slide_shown_again_much_later_is_kept():
    frames = [
        {"index": 0, "seconds": 12.0, "time": "00:12", "image": "frame_0000.jpg",
         "has_diagram": True, "kind": "diagram", "text": "READY | RUNNING | WAITING"},
        {"index": 9, "seconds": 900.0, "time": "15:00", "image": "frame_0009.jpg",
         "has_diagram": True, "kind": "diagram", "text": "READY | RUNNING | WAITING"},
    ]

    updated, placements = frames_module.insert_into_notes(NOTES, frames, "abcdefghijk")

    assert len(placements) == 2
    assert "frame_0000.jpg" in updated and "frame_0009.jpg" in updated
