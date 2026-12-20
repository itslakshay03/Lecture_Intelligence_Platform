"""Lecture identity and provenance checks for cached Study Packs.

The YouTube video id is the canonical lecture id in the current storage model.
Every persisted resource bundle is stamped and validated against that id before
it can be cached or returned by the API.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional


IDENTITY_VERSION = 1
RESOURCE_NAMES = (
    "notes_markdown",
    "topics",
    "content_map",
    "quiz",
    "flashcards",
    "revision_plan",
    "interview_questions",
    "transcript_segments",
)


class LectureIdentityMismatch(ValueError):
    """Raised when a task, cache file, or resource bundle changes lecture."""


def content_sha256(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def stamp_study_pack_identity(
    study_pack: Dict[str, Any],
    video_id: str,
    transcript_text: str,
    *,
    generation_task_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Attach immutable source provenance to a newly generated Study Pack."""
    if not isinstance(study_pack, dict):
        raise LectureIdentityMismatch("Study Pack must be a JSON object.")
    existing_video_id = study_pack.get("video_id")
    if existing_video_id not in (None, video_id):
        raise LectureIdentityMismatch(
            f"Generated Study Pack belongs to {existing_video_id}, expected {video_id}."
        )

    transcript_hash = content_sha256(transcript_text)
    identity = {
        "version": IDENTITY_VERSION,
        "video_id": video_id,
        "transcript_sha256": transcript_hash,
    }
    if generation_task_id:
        identity["generation_task_id"] = generation_task_id

    study_pack["video_id"] = video_id
    study_pack["lecture_identity"] = identity
    study_pack["resource_identity"] = {
        name: video_id for name in RESOURCE_NAMES if name in study_pack
    }
    return study_pack


def validate_study_pack_identity(
    study_pack: Dict[str, Any],
    expected_video_id: str,
    *,
    require_provenance: bool = False,
) -> None:
    """Reject a cache/resource bundle that is not owned by this video."""
    if not isinstance(study_pack, dict):
        raise LectureIdentityMismatch("Study Pack cache is not a JSON object.")

    actual_video_id = study_pack.get("video_id")
    if actual_video_id != expected_video_id:
        raise LectureIdentityMismatch(
            f"Study Pack video_id {actual_video_id!r} does not match task video_id "
            f"{expected_video_id!r}."
        )

    identity = study_pack.get("lecture_identity")
    if not isinstance(identity, dict):
        if require_provenance:
            raise LectureIdentityMismatch("Study Pack has no verified generation provenance.")
        return

    if identity.get("video_id") != expected_video_id:
        raise LectureIdentityMismatch("Study Pack provenance belongs to another video.")
    if identity.get("version") != IDENTITY_VERSION:
        raise LectureIdentityMismatch("Study Pack provenance version is unsupported.")

    resource_identity = study_pack.get("resource_identity") or {}
    if not isinstance(resource_identity, dict):
        raise LectureIdentityMismatch("Study Pack resource provenance is invalid.")
    for resource_name in RESOURCE_NAMES:
        if resource_name not in study_pack:
            continue
        resource_video_id = resource_identity.get(resource_name)
        if resource_video_id != expected_video_id:
            raise LectureIdentityMismatch(
                f"Resource {resource_name!r} has missing or mismatched lecture provenance."
            )
