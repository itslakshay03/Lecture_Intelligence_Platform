"""Tests for the headless `scripts/make_notes.py` CLI.

The network and the model are faked: these checks are about the CLI wiring —
what it writes, what it reports, and that it behaves the same with the frame
stage on or off.
"""

import importlib.util
import json
from pathlib import Path

import pytest

import services.ai as ai_service
import services.frames as frames_module
import services.transcript as transcript_service

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_notes.py"


def _load_cli():
    spec = importlib.util.spec_from_file_location("make_notes_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cli = _load_cli()

SEGMENTS = [
    {"start_seconds": 0.0, "text": "Today we look at process scheduling"},
    {"start_seconds": 127.4, "text": "multiprogramming keeps the cpu busy with several processes"},
    {"start_seconds": 188.0, "text": "multitasking gives every process a time slice"},
]

NOTES = """# 📘 Process Scheduling

### 📌 Overview
The lecture compares multiprogramming with multitasking.

## ⚙️ Multiprogramming
<!-- lectra-start: 02:07 -->
- Multiprogramming keeps the CPU busy with several processes [02:07].

## ⚙️ Multitasking
<!-- lectra-start: 03:08 -->
- Multitasking gives every process a time slice [03:08].
"""


@pytest.fixture
def fake_pipeline(monkeypatch):
    monkeypatch.setattr(transcript_service, "get_transcript", lambda url: (
        "[⏱ 00:00] Today we look at process scheduling [⏱ 02:07] multiprogramming keeps the cpu busy "
        "[⏱ 03:08] multitasking gives every process a time slice",
        "2-4 pages",
        "VyvTabQHevw",
        393.0,
        {"channel": "Test Channel", "source_title": "Process Scheduling"},
        SEGMENTS,
    ))
    monkeypatch.setattr(ai_service, "generate_notes", lambda text, pages, metadata=None, mode=None: (
        metadata.update({"generation_method": "gemini", "model_name_used": "gemini-flash-lite-latest"}) or NOTES
    ))
    monkeypatch.setattr(frames_module, "frames_enabled", lambda: False)


def test_cli_writes_notes_and_reports_the_timestamp_audit(fake_pipeline, tmp_path, capsys):
    exit_code = cli.main(["https://youtu.be/VyvTabQHevw", "--out", str(tmp_path), "--no-pdf"])

    assert exit_code == 0
    markdown = (tmp_path / "VyvTabQHevw.md").read_text()
    assert markdown.startswith("# 📘")
    assert "Multiprogramming keeps the CPU busy" in markdown

    pack = json.loads((tmp_path / "VyvTabQHevw.json").read_text())
    assert pack["video_id"] == "VyvTabQHevw"
    assert pack["timestamp_audit"]["topics_grounded"] == 2
    assert pack["timestamp_audit"]["ungrounded_topics"] == []

    printed = capsys.readouterr().out
    assert "Timestamps: 2/2 topics grounded" in printed
    assert str(tmp_path / "VyvTabQHevw.md") in printed
    assert "PDF       : (not produced)" in printed


def test_cli_json_mode_is_machine_readable(fake_pipeline, tmp_path, capsys):
    exit_code = cli.main(["https://youtu.be/VyvTabQHevw", "--out", str(tmp_path), "--no-pdf", "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["video_id"] == "VyvTabQHevw"
    assert payload["degraded"] is False
    assert payload["pdf_path"] is None
    assert payload["frames_enabled"] is False


def test_cli_embeds_frames_when_the_flag_is_on(fake_pipeline, monkeypatch, tmp_path, capsys):
    frames_root = tmp_path / "frames"
    store = frames_root / "VyvTabQHevw"
    store.mkdir(parents=True)
    (store / "frame_0000.jpg").write_bytes(b"\xff\xd8\xff\xd9")

    monkeypatch.setattr(frames_module, "FRAMES_DIR", frames_root)
    monkeypatch.setattr(frames_module, "frames_enabled", lambda: True)
    monkeypatch.setattr(frames_module, "prepare", lambda video_id, duration=0.0: [
        {"index": 0, "seconds": 190.0, "time": "03:10", "file": "frame_0000.jpg",
         "text": "READY | RUNNING | WAITING", "has_diagram": True, "kind": "diagram",
         "image": "frame_0000.jpg"},
    ])

    exit_code = cli.main(["https://youtu.be/VyvTabQHevw", "--out", str(tmp_path), "--no-pdf", "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["frames_enabled"] is True
    assert len(payload["diagrams"]) == 1
    diagram = payload["diagrams"][0]
    assert diagram["time"] == "03:10"
    assert diagram["topic"] == "Multitasking"
    # The frame is copied next to the notes so the output folder is self-contained.
    assert diagram["path"] == str(tmp_path / "VyvTabQHevw_frames" / "frame_0000.jpg")
    assert Path(diagram["path"]).read_bytes() == (store / "frame_0000.jpg").read_bytes()

    markdown = (tmp_path / "VyvTabQHevw.md").read_text()
    assert "![Diagram shown at 03:10](/frames/VyvTabQHevw/frame_0000.jpg)" in markdown


def test_cli_reports_a_degraded_run_without_pretending_it_is_normal(fake_pipeline, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ai_service, "generate_notes", lambda text, pages, metadata=None, mode=None: (
        metadata.update({
            "generation_method": "offline_fallback",
            "model_name_used": None,
            "degraded": True,
            "degraded_reason": "RuntimeError: quota exhausted",
        }) or "> ⚠️ **Degraded notes — not AI-structured.** raw extract\n\n# 📘 Process Scheduling\n\n## ⚙️ A\n- point [00:10]\n"
    ))

    exit_code = cli.main(["https://youtu.be/VyvTabQHevw", "--out", str(tmp_path), "--no-pdf"])

    assert exit_code == 0
    printed = capsys.readouterr().out
    assert "DEGRADED" in printed
    assert "quota exhausted" in printed


def test_cli_surfaces_a_bad_url_as_a_failure(tmp_path, capsys):
    exit_code = cli.main(["not-a-youtube-link", "--out", str(tmp_path), "--no-pdf"])

    assert exit_code == 1
    assert "Failed:" in capsys.readouterr().out


def test_cli_can_force_frames_on_for_one_run(fake_pipeline, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(frames_module, "FRAME_NOTES_ENABLED", False)
    # Undo the fixture's "frames off" stub so the real flag lookup runs.
    monkeypatch.setattr(frames_module, "frames_enabled", lambda: bool(frames_module.FRAME_NOTES_ENABLED))
    called = []
    monkeypatch.setattr(frames_module, "prepare", lambda video_id, duration=0.0: called.append(video_id) or [])

    exit_code = cli.main([
        "https://youtu.be/VyvTabQHevw", "--out", str(tmp_path), "--no-pdf", "--json", "--frames",
    ])

    assert exit_code == 0
    assert called == ["VyvTabQHevw"]
    payload = json.loads(capsys.readouterr().out)
    assert payload["frames_enabled"] is True


LOCAL_SRT = """1
00:00:00,000 --> 00:00:05,000
Today we look at process scheduling and the ready queue.

2
00:00:06,000 --> 00:00:11,000
Multiprogramming keeps the CPU busy with several processes.

3
00:00:12,000 --> 00:00:17,000
Multitasking gives every process a time slice.
"""


def test_cli_runs_from_local_video_and_captions(fake_pipeline, monkeypatch, tmp_path, capsys):
    video = tmp_path / "lecture.mp4"
    video.write_bytes(b"video")
    captions = tmp_path / "lecture.srt"
    captions.write_text(LOCAL_SRT, encoding="utf-8")

    frames_root = tmp_path / "frames"
    monkeypatch.setattr(frames_module, "FRAMES_DIR", frames_root)
    monkeypatch.setattr(frames_module, "frames_enabled", lambda: True)
    monkeypatch.setattr(frames_module, "prepare", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("local runs must not download")))

    def fake_prepare_local(video_id, video_path, duration=0.0):
        store = frames_root / video_id
        store.mkdir(parents=True, exist_ok=True)
        (store / "frame_0000.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        return [{"index": 0, "seconds": 6.5, "time": "00:06", "file": "frame_0000.jpg",
                 "text": "READY | RUNNING", "has_diagram": True, "kind": "diagram",
                 "image": "frame_0000.jpg"}]

    monkeypatch.setattr(frames_module, "prepare_local", fake_prepare_local)

    out = tmp_path / "out"
    exit_code = cli.main([
        "--video", str(video), "--captions", str(captions),
        "--out", str(out), "--no-pdf", "--json",
    ])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["video_id"].startswith("local")
    assert payload["frames_enabled"] is True
    assert len(payload["diagrams"]) == 1
    assert (out / f"{payload['video_id']}.md").exists()
    assert (out / f"{payload['video_id']}.json").exists()
    assert (out / f"{payload['video_id']}_frames" / "frame_0000.jpg").exists()


def test_cli_rejects_incomplete_local_input(tmp_path, capsys):
    video = tmp_path / "lecture.mp4"
    video.write_bytes(b"video")

    assert cli.main(["--video", str(video), "--out", str(tmp_path)]) == 2
    assert "--captions" in capsys.readouterr().out

    assert cli.main(["https://youtu.be/VyvTabQHevw", "--video", str(video),
                     "--captions", str(tmp_path / "x.srt")]) == 2
    assert "not both" in capsys.readouterr().out


def test_cli_runs_from_a_pasted_transcript_alone(fake_pipeline, monkeypatch, tmp_path, capsys):
    """A pasted transcript panel, no video: notes and pack, and never a download."""
    captions = tmp_path / "pasted.txt"
    captions.write_text(
        "0:00 Today we look at process scheduling\n"
        "0:06 Multiprogramming keeps the CPU busy with several processes\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(frames_module, "frames_enabled", lambda: True)
    monkeypatch.setattr(frames_module, "prepare", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("a pasted transcript must never trigger a download")))
    monkeypatch.setattr(frames_module, "prepare_local", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("no video, so no frame pass")))

    out = tmp_path / "out"
    exit_code = cli.main(["--captions", str(captions), "--out", str(out), "--no-pdf", "--json"])

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["video_id"].startswith("local")
    assert (out / f"{payload['video_id']}.md").exists()
    pack = json.loads((out / f"{payload['video_id']}.json").read_text())
    assert pack["transcript_segments"]
    assert pack["timestamp_audit"]["points_with_cue"] >= 1
