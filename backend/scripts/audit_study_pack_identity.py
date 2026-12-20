"""Read-only audit of task/cache lecture identity.

Usage from backend/: python scripts/audit_study_pack_identity.py
This script never modifies or deletes stored data.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from config import DB_PATH, OUTPUT_DIR  # noqa: E402
from utils.lecture_identity import validate_study_pack_identity  # noqa: E402


def audit() -> list[dict]:
    findings: list[dict] = []
    task_rows: list[sqlite3.Row] = []
    if Path(DB_PATH).exists():
        connection = sqlite3.connect(str(DB_PATH))
        connection.row_factory = sqlite3.Row
        try:
            task_rows = connection.execute(
                "SELECT task_id, video_id, title, generation_method, source_url, status, pdf_path FROM tasks"
            ).fetchall()
        finally:
            connection.close()

    tasks_by_video: dict[str, list[sqlite3.Row]] = {}
    for row in task_rows:
        if row["video_id"]:
            tasks_by_video.setdefault(row["video_id"], []).append(row)

    for json_path in sorted(Path(OUTPUT_DIR).glob("*.json")):
        video_id = json_path.stem
        try:
            study_pack = json.loads(json_path.read_text(encoding="utf-8"))
            validate_study_pack_identity(study_pack, video_id)
        except Exception as exc:
            findings.append({
                "severity": "critical",
                "video_id": video_id,
                "path": str(json_path),
                "reason": f"cache identity invalid: {exc}",
            })
            continue

        matching_tasks = tasks_by_video.get(video_id, [])
        if not matching_tasks:
            findings.append({
                "severity": "review",
                "video_id": video_id,
                "path": str(json_path),
                "reason": "orphaned cache has no task row",
            })
        if not study_pack.get("lecture_identity"):
            findings.append({
                "severity": "review",
                "video_id": video_id,
                "path": str(json_path),
                "reason": "legacy cache has no transcript provenance",
            })
        transcript = " ".join(
            str(segment.get("text") or "")
            for segment in study_pack.get("transcript_segments") or []
            if isinstance(segment, dict)
        ).lower()
        title = str(study_pack.get("title") or "").lower()
        if (
            ("dbms" in title or "database management" in title)
            and len(re.findall(r"\bcloud\b", transcript)) >= 10
            and not re.search(r"\bdbms\b", transcript)
        ):
            findings.append({
                "severity": "regenerate",
                "video_id": video_id,
                "path": str(json_path),
                "reason": "semantic mismatch: DBMS title over a Cloud Computing transcript",
            })
        if any(row["generation_method"] == "offline_fallback" for row in matching_tasks) \
                and not study_pack.get("lecture_identity"):
            findings.append({
                "severity": "regenerate",
                "video_id": video_id,
                "path": str(json_path),
                "reason": "legacy canned offline fallback cannot be semantically trusted",
            })

    for video_id, rows in tasks_by_video.items():
        if (Path(OUTPUT_DIR) / f"{video_id}.json").exists():
            continue
        affected = [
            row for row in rows
            if row["status"] == "completed"
            and row["video_id"]
            and len(row["video_id"]) == 11
            and row["pdf_path"]
            and Path(row["pdf_path"]).exists()
        ]
        if affected:
            findings.append({
                "severity": "critical",
                "video_id": video_id,
                "task_ids": [row["task_id"] for row in affected],
                "reason": "completed YouTube task has no Study Pack JSON",
            })
    return findings


if __name__ == "__main__":
    results = audit()
    print(json.dumps({"finding_count": len(results), "findings": results}, indent=2))
    raise SystemExit(1 if any(item["severity"] == "critical" for item in results) else 0)
