"""Production-hardening guards: health probe, rate limits, concurrency caps, CORS.

The rate limiter is disabled for the whole suite (see conftest.py) because a
per-IP limit would reject the hundreds of auth calls the other modules make.
The tests here switch it back on for their own requests only.
"""

import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

import main
from services.task_repository import initialize_database, delete_task
from services.auth_service import ensure_demo_user, create_access_token

client = TestClient(main.app)

initialize_database()
_demo = ensure_demo_user()
_demo_token = create_access_token(_demo["id"], _demo["email"], _demo["name"])
_demo_headers = {"Authorization": f"Bearer {_demo_token}"}


@pytest.fixture(autouse=True)
def _db():
    initialize_database()
    yield


@pytest.fixture
def enabled_limiter():
    """Turn the real limiter on with a clean counter, then restore the suite default."""
    main.limiter.enabled = True
    main.limiter.reset()
    try:
        yield main.limiter
    finally:
        main.limiter.enabled = False
        main.limiter.reset()


@pytest.fixture
def stubbed_worker(monkeypatch):
    monkeypatch.setattr(main, "process_youtube_video", lambda *a, **k: None)


# --------------------------------------------------------------------------
# GET /health
# --------------------------------------------------------------------------
def test_health_ok():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_reports_unavailable_database(monkeypatch):
    """A dead database must make the probe fail, not report healthy."""
    import services.task_repository as repository

    def _broken_connection():
        raise RuntimeError("database is gone")

    monkeypatch.setattr(repository, "_get_connection", _broken_connection)
    response = client.get("/health")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] == "unavailable"


# --------------------------------------------------------------------------
# Rate limiting
# --------------------------------------------------------------------------
def test_forgot_password_rate_limited_per_ip(enabled_limiter):
    """The credential endpoints stop a client after AUTH_RATE_LIMIT requests."""
    email = {"email": f"nobody_{uuid.uuid4().hex[:6]}@example.com"}
    statuses = []
    for _ in range(12):
        statuses.append(client.post("/auth/forgot-password", json=email).status_code)

    assert statuses[0] == 200
    assert 429 in statuses, f"expected a 429 inside the burst, got {statuses}"
    first_429 = statuses.index(429)
    assert all(code == 429 for code in statuses[first_429:]), statuses


def test_rate_limit_response_is_clear_json(enabled_limiter):
    email = {"email": f"nobody_{uuid.uuid4().hex[:6]}@example.com"}
    for _ in range(12):
        response = client.post("/auth/forgot-password", json=email)
        if response.status_code == 429:
            break
    assert response.status_code == 429
    body = response.json()
    assert "Too many requests" in body["detail"]
    assert body["retry_after_seconds"] > 0
    assert response.headers.get("retry-after")


def test_youtube_daily_limit_is_per_user(enabled_limiter, stubbed_worker, monkeypatch):
    """A user gets YOUTUBE_RATE_LIMIT lectures per day; the next one is a 429.

    The in-flight cap is raised here so the daily limit is what stops the burst.
    """
    monkeypatch.setattr(main, "MAX_IN_FLIGHT_PER_USER", 50)
    url = {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}

    created = []
    try:
        statuses = []
        for _ in range(6):
            response = client.post("/youtube", json=url, headers=_demo_headers)
            statuses.append(response.status_code)
            if response.status_code == 202:
                created.append(response.json()["task_id"])
        assert statuses[:5] == [202] * 5, statuses
        assert statuses[5] == 429, statuses
    finally:
        for task_id in created:
            delete_task(task_id)


def test_youtube_daily_limit_does_not_leak_across_users(enabled_limiter, stubbed_worker):
    """The lecture limit keys on the account, not the shared client IP."""
    url = {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}

    def _new_user_headers():
        response = client.post(
            "/auth/register",
            json={
                "name": "Limit Tester",
                "email": f"limit_{uuid.uuid4().hex[:10]}@example.com",
                "password": "ValidPassword123!",
            },
        )
        assert response.status_code == 201, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    created = []
    try:
        for _ in range(5):
            headers = _new_user_headers()
            response = client.post("/youtube", json=url, headers=headers)
            assert response.status_code == 202, response.text
            created.append(response.json()["task_id"])
    finally:
        for task_id in created:
            delete_task(task_id)


# --------------------------------------------------------------------------
# One lecture in flight per account
# --------------------------------------------------------------------------
def test_second_lecture_is_rejected_while_one_is_in_flight(monkeypatch):
    """A slow job holds the account's only slot; a second request gets a 429."""
    release = threading.Event()
    started = threading.Event()

    def _slow_job(*args, **kwargs):
        started.set()
        release.wait(timeout=10)

    monkeypatch.setattr(main, "process_youtube_video", _slow_job)

    first = client.post(
        "/youtube",
        json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
        headers=_demo_headers,
    )
    assert first.status_code == 202
    assert started.wait(timeout=5), "the lecture worker never started"
    first_task = first.json()["task_id"]

    try:
        second = client.post(
            "/youtube",
            json={"url": "https://www.youtube.com/watch?v=5fs1ldO6B5c"},
            headers=_demo_headers,
        )
        assert second.status_code == 429
        assert "already have a lecture processing" in second.json()["detail"].lower()

        # Once the first job finishes the account can start another one.
        release.set()
        deadline = time.time() + 5
        while time.time() < deadline and main._inflight_by_user:
            time.sleep(0.01)
        third = client.post(
            "/youtube",
            json={"url": "https://www.youtube.com/watch?v=1msEo8PIcbw"},
            headers=_demo_headers,
        )
        assert third.status_code == 202, third.text
        delete_task(third.json()["task_id"])
    finally:
        release.set()
        delete_task(first_task)


def test_inflight_slot_is_released_when_a_job_crashes(monkeypatch):
    """A failing worker must not lock the account out of future lectures."""

    def _explode(*args, **kwargs):
        raise RuntimeError("pipeline exploded")

    monkeypatch.setattr(main, "process_youtube_video", _explode)

    response = client.post(
        "/youtube",
        json={"url": "https://www.youtube.com/watch?v=ZtVw2iuFI2w"},
        headers=_demo_headers,
    )
    assert response.status_code == 202
    task_id = response.json()["task_id"]

    deadline = time.time() + 5
    while time.time() < deadline and main._inflight_by_user:
        time.sleep(0.01)
    assert main._inflight_by_user.get(_demo["id"], 0) == 0
    delete_task(task_id)


# --------------------------------------------------------------------------
# Global concurrency ceiling
# --------------------------------------------------------------------------
def test_executor_is_bounded_to_max_concurrent_lectures():
    assert main._lecture_executor._max_workers == main.MAX_CONCURRENT_LECTURES == 2


def test_executor_runs_at_most_two_lectures_at_once():
    active = 0
    peak = 0
    lock = threading.Lock()

    def _job():
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.15)
        with lock:
            active -= 1

    futures = [main._lecture_executor.submit(_job) for _ in range(4)]
    for future in futures:
        future.result(timeout=15)

    assert peak == 2, f"expected at most 2 concurrent lectures, saw {peak}"


# --------------------------------------------------------------------------
# CORS
# --------------------------------------------------------------------------
def test_cors_default_never_wildcards():
    assert "*" not in main.CORS_ORIGINS
    assert "http://localhost:5173" in main.CORS_ORIGINS


def test_cors_allows_local_dev_origin_only():
    allowed = client.get("/", headers={"Origin": "http://localhost:5173"})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"

    blocked = client.get("/", headers={"Origin": "https://evil.example"})
    assert blocked.headers.get("access-control-allow-origin") is None
