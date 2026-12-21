import json
import threading
import uuid

import pytest

import main
from services.ai import _generate_offline_notes
from services.task_repository import create_task, delete_task, get_task, initialize_database
from utils.lecture_identity import (
    LectureIdentityMismatch,
    stamp_study_pack_identity,
    validate_study_pack_identity,
)


VIDEOS = {
    "VIDEO_A_01": "alpha networking routing switches",
    "VIDEO_B_02": "beta cloud architecture services storage databases",
    "VIDEO_C_03": "gamma operating systems scheduling processes",
}


def _markdown(video_id, transcript):
    return (
        f"# Lecture {video_id}\n\n"
        f"### Overview\n{transcript}.\n\n"
        f"## Topic {video_id}\n- {transcript}.\n"
    )


def test_identity_rejects_cross_video_resources():
    pack = stamp_study_pack_identity(
        {"video_id": "VIDEO_A_01", "notes_markdown": "alpha", "quiz": []},
        "VIDEO_A_01",
        "alpha transcript",
    )
    validate_study_pack_identity(pack, "VIDEO_A_01", require_provenance=True)

    with pytest.raises(LectureIdentityMismatch):
        validate_study_pack_identity(pack, "VIDEO_B_02")

    pack["resource_identity"]["quiz"] = "VIDEO_B_02"
    with pytest.raises(LectureIdentityMismatch):
        validate_study_pack_identity(pack, "VIDEO_A_01")


def test_offline_fallback_stays_grounded_in_cloud_transcript():
    transcript = (
        "Today we start Unit 3 Cloud Computing and Cloud Architecture Services and Storage. "
        "Cloud architecture connects users applications servers storage and databases. "
        "Later we compare a local file system with managed cloud storage. "
    ) * 8
    notes = _generate_offline_notes(transcript, "2 pages")

    assert "Cloud computing" in notes or "Cloud Computing" in notes
    assert "Database Management Systems (DBMS)" not in notes
    assert "3-Schema Architecture" not in notes


def test_three_concurrent_lectures_keep_transcript_notes_and_cache_isolated(
    monkeypatch, tmp_path
):
    initialize_database()

    def extract_video_id(url):
        return url.rsplit("=", 1)[-1]

    def get_transcript(url):
        video_id = extract_video_id(url)
        transcript = VIDEOS[video_id]
        return transcript, "2 pages", video_id, 120.0, {
            "source_title": f"Source {video_id}",
            "channel": f"Channel {video_id}",
        }, [{"start_seconds": 0, "end_seconds": 120, "text": transcript}]

    def generate_notes(transcript, _pages, metadata=None):
        video_id = next(key for key, value in VIDEOS.items() if value == transcript)
        if metadata is not None:
            metadata.update(generation_method="gemini", model_name_used="fixture")
        return _markdown(video_id, transcript)

    def generate_pdf(notes, output_path, image_resolver=None, study_pack=None):
        with open(output_path, "wb") as handle:
            handle.write(("%PDF fixture " + notes).encode("utf-8"))

    monkeypatch.setattr("services.transcript.extract_video_id", extract_video_id)
    monkeypatch.setattr(main, "get_transcript", get_transcript)
    monkeypatch.setattr(main, "generate_notes", generate_notes)
    monkeypatch.setattr(main, "generate_pdf", generate_pdf)
    monkeypatch.setattr("services.ai.align_topics_to_transcript", lambda topics, segments: [])
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)

    tasks = {}
    for video_id in VIDEOS:
        task_id = str(uuid.uuid4())
        tasks[video_id] = task_id
        create_task(
            task_id,
            "pending",
            f"https://youtube.com/watch?v={video_id}",
            video_id=video_id,
        )

    workers = [
        threading.Thread(
            target=main.process_youtube_video,
            args=(task_id, f"https://youtube.com/watch?v={video_id}"),
        )
        for video_id, task_id in tasks.items()
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=10)

    try:
        for video_id, task_id in tasks.items():
            assert get_task(task_id)["status"] == "completed"
            pack = json.loads((tmp_path / f"{video_id}.json").read_text(encoding="utf-8"))
            validate_study_pack_identity(pack, video_id, require_provenance=True)
            assert video_id in pack["title"]
            assert VIDEOS[video_id] in pack["notes_markdown"]
            for other_video_id, other_transcript in VIDEOS.items():
                if other_video_id != video_id:
                    assert other_video_id not in pack["notes_markdown"]
                    assert other_transcript not in pack["notes_markdown"]
    finally:
        for task_id in tasks.values():
            delete_task(task_id)


def test_verified_cache_requires_json_pdf_and_matching_provenance(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    video_id = "VIDEO_A_01"
    pack = stamp_study_pack_identity(
        {"video_id": video_id, "notes_markdown": "alpha"},
        video_id,
        "alpha transcript",
    )
    (tmp_path / f"{video_id}.json").write_text(json.dumps(pack), encoding="utf-8")
    assert main._load_verified_cache(video_id, require_provenance=True) is None

    (tmp_path / f"{video_id}.pdf").write_bytes(b"%PDF")
    assert main._load_verified_cache(video_id, require_provenance=True)["video_id"] == video_id

    pack["video_id"] = "VIDEO_B_02"
    (tmp_path / f"{video_id}.json").write_text(json.dumps(pack), encoding="utf-8")
    assert main._load_verified_cache(video_id, require_provenance=True) is None
