import os
import uuid
import pytest
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient

from main import app
from services.auth_service import hash_password, create_access_token
from services.task_repository import (
    initialize_database,
    create_task,
    create_user,
    record_learning_activity,
    get_user_learning_progress,
    calculate_user_learning_streak,
)

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_db(tmp_path, monkeypatch):
    """Isolate SQLite database per test."""
    db_file = tmp_path / "test_learning.db"
    monkeypatch.setattr("services.task_repository.DB_PATH", db_file)
    monkeypatch.setattr("services.task_repository.DB_DIR", tmp_path)
    monkeypatch.setattr("config.DB_PATH", db_file)
    monkeypatch.setattr("config.DB_DIR", tmp_path)
    initialize_database()
    return db_file


def _create_user_and_token(email="learner@lectra.ai", name="Test Learner"):
    salt = "a" * 32
    p_hash, _ = hash_password("ValidPassword123!", salt=salt)
    user = create_user(email, name, p_hash, salt)
    token = create_access_token(user["id"], user["email"], user["name"])
    return user, token


# 1. Unauthenticated learning-progress request rejected
def test_unauthenticated_requests_rejected():
    res_get = client.get("/learning/progress")
    assert res_get.status_code in (401, 403)

    res_post = client.post("/learning/activity", json={"activity_type": "quiz_attempt", "score": 80})
    assert res_post.status_code in (401, 403)


# 2. New user returns zero learning activity
def test_new_user_zero_learning_activity():
    user, token = _create_user_and_token()
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/learning/progress", headers=headers)
    assert res.status_code == 200
    data = res.json()

    assert data["quiz"]["attempts"] == 0
    assert data["quiz"]["questions_answered"] == 0
    assert data["quiz"]["correct_answers"] == 0
    assert data["quiz"]["accuracy"] == 0
    assert data["quiz"]["average_score"] == 0
    assert data["flashcards"]["reviewed"] == 0
    assert data["flashcards"]["mastered"] == 0
    assert data["activity"]["total_activities"] == 0
    assert data["activity"]["active_days"] == 0
    assert data["activity"]["current_streak"] == 0
    assert data["activity"]["last_active"] is None


# 3. Quiz submission creates genuine activity & calculates scores
def test_quiz_attempt_recording_and_scoring():
    user, token = _create_user_and_token()
    headers = {"Authorization": f"Bearer {token}"}

    payload = {
        "activity_type": "quiz_attempt",
        "score": 80.0,
        "correct_count": 4,
        "total_count": 5,
        "metadata": {"lecture_title": "Deep Learning"}
    }
    res_post = client.post("/learning/activity", headers=headers, json=payload)
    assert res_post.status_code == 201
    act = res_post.json()["activity"]
    assert act["user_id"] == user["id"]
    assert act["activity_type"] == "quiz_attempt"
    assert act["score"] == 80.0
    assert act["correct_count"] == 4
    assert act["total_count"] == 5

    res_progress = client.get("/learning/progress", headers=headers)
    assert res_progress.status_code == 200
    data = res_progress.json()

    assert data["quiz"]["attempts"] == 1
    assert data["quiz"]["questions_answered"] == 5
    assert data["quiz"]["correct_answers"] == 4
    assert data["quiz"]["accuracy"] == 80.0
    assert data["quiz"]["average_score"] == 80.0
    assert data["activity"]["total_activities"] == 1
    assert data["activity"]["active_days"] == 1
    assert data["activity"]["current_streak"] == 1
    assert data["activity"]["last_active"] is not None


# 4. Multiple quiz attempts aggregate correctly
def test_multiple_quiz_attempts_aggregate_correctly():
    user, token = _create_user_and_token()
    headers = {"Authorization": f"Bearer {token}"}

    # Attempt 1: 3/5 (60%)
    record_learning_activity(
        user_id=user["id"],
        activity_type="quiz_attempt",
        score=60.0,
        correct_count=3,
        total_count=5,
        created_at="2026-09-20T10:00:00Z"
    )

    # Attempt 2: 5/5 (100%)
    record_learning_activity(
        user_id=user["id"],
        activity_type="quiz_attempt",
        score=100.0,
        correct_count=5,
        total_count=5,
        created_at="2026-09-21T11:00:00Z"
    )

    res = client.get("/learning/progress", headers=headers)
    assert res.status_code == 200
    data = res.json()

    assert data["quiz"]["attempts"] == 2
    assert data["quiz"]["questions_answered"] == 10
    assert data["quiz"]["correct_answers"] == 8
    assert data["quiz"]["accuracy"] == 80.0  # 8 / 10 * 100
    assert data["quiz"]["average_score"] == 80.0  # (60 + 100) / 2
    assert data["activity"]["total_activities"] == 2
    assert data["activity"]["active_days"] == 2


# 5. Flashcard review and mastery tracking
def test_flashcard_review_tracking():
    user, token = _create_user_and_token()
    headers = {"Authorization": f"Bearer {token}"}

    payload = {
        "activity_type": "flashcard_review",
        "total_count": 12,    # 12 cards reviewed
        "correct_count": 8,   # 8 mastered / marked known
        "metadata": {"known": 8, "review": 4}
    }
    res_post = client.post("/learning/activity", headers=headers, json=payload)
    assert res_post.status_code == 201

    res = client.get("/learning/progress", headers=headers)
    assert res.status_code == 200
    data = res.json()

    assert data["flashcards"]["reviewed"] == 12
    assert data["flashcards"]["mastered"] == 8
    assert data["quiz"]["attempts"] == 0
    assert data["activity"]["total_activities"] == 1


# 6. Strict Tenant Isolation (User A vs User B)
def test_user_learning_isolation():
    user_a, token_a = _create_user_and_token("user_a@lectra.ai", "User A")
    user_b, token_b = _create_user_and_token("user_b@lectra.ai", "User B")

    # User A records 3 quizzes with distinct tasks
    for i in range(3):
        record_learning_activity(
            user_id=user_a["id"],
            activity_type="quiz_attempt",
            task_id=f"00000000-0000-4000-8000-00000000000{i+1}",
            score=90.0,
            correct_count=9,
            total_count=10,
        )

    # User B records 1 quiz
    record_learning_activity(
        user_id=user_b["id"],
        activity_type="quiz_attempt",
        score=50.0,
        correct_count=5,
        total_count=10,
    )

    # Verify User A
    res_a = client.get("/learning/progress", headers={"Authorization": f"Bearer {token_a}"})
    data_a = res_a.json()
    assert data_a["quiz"]["attempts"] == 3
    assert data_a["quiz"]["questions_answered"] == 30
    assert data_a["quiz"]["correct_answers"] == 27
    assert data_a["quiz"]["accuracy"] == 90.0

    # Verify User B
    res_b = client.get("/learning/progress", headers={"Authorization": f"Bearer {token_b}"})
    data_b = res_b.json()
    assert data_b["quiz"]["attempts"] == 1
    assert data_b["quiz"]["questions_answered"] == 10
    assert data_b["quiz"]["correct_answers"] == 5
    assert data_b["quiz"]["accuracy"] == 50.0


# 7. Duplicate Submission Protection
def test_duplicate_activity_protection():
    user, token = _create_user_and_token()
    headers = {"Authorization": f"Bearer {token}"}

    payload = {
        "activity_type": "quiz_attempt",
        "score": 100.0,
        "correct_count": 5,
        "total_count": 5,
    }

    # First submission
    res1 = client.post("/learning/activity", headers=headers, json=payload)
    assert res1.status_code == 201
    act1 = res1.json()["activity"]

    # Immediate second identical submission (simulating rapid double click)
    res2 = client.post("/learning/activity", headers=headers, json=payload)
    assert res2.status_code == 201
    act2 = res2.json()["activity"]

    # Should return same activity record
    assert act1["id"] == act2["id"]

    # Check progress only counts 1 attempt
    res = client.get("/learning/progress", headers=headers)
    assert res.json()["quiz"]["attempts"] == 1


def test_distinct_rapid_activities_are_not_suppressed():
    user, token = _create_user_and_token()
    headers = {"Authorization": f"Bearer {token}"}

    first = {
        "activity_type": "flashcard_review",
        "correct_count": 3,
        "total_count": 5,
        "metadata": {"review": 2},
    }
    second = {
        **first,
        "total_count": 6,
        "metadata": {"review": 3},
    }

    assert client.post("/learning/activity", headers=headers, json=first).status_code == 201
    assert client.post("/learning/activity", headers=headers, json=second).status_code == 201

    progress = client.get("/learning/progress", headers=headers).json()
    assert progress["activity"]["total_activities"] == 2
    assert progress["flashcards"]["reviewed"] == 11


def test_activity_task_reference_must_belong_to_current_user():
    owner, _ = _create_user_and_token("owner@lectra.ai", "Owner")
    caller, caller_token = _create_user_and_token("caller@lectra.ai", "Caller")
    task_id = str(uuid.uuid4())
    create_task(
        task_id=task_id,
        status="completed",
        url="https://youtube.com/watch?v=3MqyDWDpZoI",
        user_id=owner["id"],
    )

    response = client.post(
        "/learning/activity",
        headers={"Authorization": f"Bearer {caller_token}"},
        json={"activity_type": "quiz_attempt", "task_id": task_id, "score": 100},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Task not found."


# 8. Data Validation rejects invalid values
def test_data_validation():
    user, token = _create_user_and_token()
    headers = {"Authorization": f"Bearer {token}"}

    # Invalid activity type
    res1 = client.post("/learning/activity", headers=headers, json={"activity_type": "invalid_type"})
    assert res1.status_code == 400

    # Negative score
    res2 = client.post("/learning/activity", headers=headers, json={"activity_type": "quiz_attempt", "score": -10})
    assert res2.status_code == 400

    # Score > 100
    res3 = client.post("/learning/activity", headers=headers, json={"activity_type": "quiz_attempt", "score": 150})
    assert res3.status_code == 400

    # correct_count > total_count
    res4 = client.post(
        "/learning/activity",
        headers=headers,
        json={"activity_type": "quiz_attempt", "correct_count": 6, "total_count": 5}
    )
    assert res4.status_code == 400

    # Invalid UUID for task_id
    res5 = client.post(
        "/learning/activity",
        headers=headers,
        json={"activity_type": "quiz_attempt", "task_id": "not-a-valid-uuid"}
    )
    assert res5.status_code == 400


# 9. Learning Streak Calculation
def test_streak_calculation():
    user, _ = _create_user_and_token()

    now = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)

    # No activity -> 0 streak
    assert calculate_user_learning_streak(user["id"], current_date=now) == 0

    # Activity today (Sep 21) -> 1
    record_learning_activity(
        user_id=user["id"],
        activity_type="quiz_attempt",
        created_at="2026-09-21T08:00:00Z"
    )
    assert calculate_user_learning_streak(user["id"], current_date=now) == 1

    # Activity yesterday (Sep 20) -> 2
    record_learning_activity(
        user_id=user["id"],
        activity_type="quiz_attempt",
        created_at="2026-09-20T09:00:00Z"
    )
    assert calculate_user_learning_streak(user["id"], current_date=now) == 2

    # Activity day before yesterday (Sep 19) -> 3
    record_learning_activity(
        user_id=user["id"],
        activity_type="flashcard_review",
        created_at="2026-09-19T14:00:00Z"
    )
    assert calculate_user_learning_streak(user["id"], current_date=now) == 3

    # Gap on Sep 18, activity on Sep 17 -> streak remains 3
    record_learning_activity(
        user_id=user["id"],
        activity_type="quiz_attempt",
        created_at="2026-09-17T10:00:00Z"
    )
    assert calculate_user_learning_streak(user["id"], current_date=now) == 3
