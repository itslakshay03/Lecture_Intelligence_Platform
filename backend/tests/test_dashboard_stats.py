import os
import json
import uuid
import pytest
from fastapi.testclient import TestClient

from main import app
from config import OUTPUT_DIR
from services.task_repository import (
    initialize_database,
    create_task,
    update_task,
    create_user,
    count_study_tool_categories,
    get_user_dashboard_stats,
    resolve_task_title,
    get_task,
    delete_task,
)
from services.auth_service import hash_password, create_access_token

client = TestClient(app)


_created_test_files = []

@pytest.fixture(autouse=True)
def setup_db():
    initialize_database()
    yield
    for path in _created_test_files:
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass
    _created_test_files.clear()


def create_test_user(name="Test User", email=None, password="ValidPassword123!"):
    unique_email = email or f"user_{uuid.uuid4().hex[:8]}@lectra.ai"
    p_hash, salt = hash_password(password)
    user = create_user(email=unique_email, name=name, password_hash=p_hash, salt=salt)
    token = create_access_token(user["id"], user["email"], user["name"])
    return user, token, {"Authorization": f"Bearer {token}"}


def create_mock_study_pack(video_id: str, categories: list = None):
    """
    Helper to write a real mock study pack JSON into OUTPUT_DIR.
    categories can include: ['notes', 'topics', 'quiz', 'flashcards', 'revision_plan', 'interview_questions']
    """
    if categories is None:
        categories = ["notes", "topics", "quiz", "flashcards", "revision_plan", "interview_questions"]

    pack = {
        "video_id": video_id,
        "title": f"Study Guide for {video_id}",
    }

    if "notes" in categories:
        pack["notes_markdown"] = "# Sample Lecture Notes\n\nContent..."
    if "topics" in categories:
        pack["topics"] = ["Topic 1", "Topic 2"]
    if "quiz" in categories:
        pack["quiz"] = [{"question": "Q1?", "options": ["A", "B"], "answer": "A"}]
    if "flashcards" in categories:
        pack["flashcards"] = [{"front": "Front 1", "back": "Back 1"}]
    if "revision_plan" in categories:
        pack["revision_plan"] = [{"day": "Day 1", "focus": "Review"}]
    if "interview_questions" in categories:
        pack["interview_questions"] = {
            "basic": ["Basic question?"],
            "intermediate": ["Intermediate question?"],
            "advanced": ["Advanced question?"]
        }

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUTPUT_DIR / f"{video_id}.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(pack, f)

    _created_test_files.append(str(json_path))
    return json_path


# --------------------------------------------------------------------------
# Authentication & Access Control
# --------------------------------------------------------------------------

def test_dashboard_stats_requires_auth():
    """Unauthenticated access to /dashboard/stats must return 401 or 403."""
    res = client.get("/dashboard/stats")
    assert res.status_code in (401, 403)


# --------------------------------------------------------------------------
# TEST 1: New user with no lectures
# --------------------------------------------------------------------------

def test_new_user_stats_empty_state():
    """New user with no lectures has 0 lectures, 0 study tools, null last_activity, empty recent_lectures."""
    user, _, headers = create_test_user(name="Fresh User")

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()

    assert data["total_lectures"] == 0
    assert data["total_study_tools"] == 0
    assert data["last_activity"] is None
    assert isinstance(data["recent_lectures"], list)
    assert len(data["recent_lectures"]) == 0


# --------------------------------------------------------------------------
# TEST 2: User with 1 completed lecture + verified study tools
# --------------------------------------------------------------------------

def test_user_with_one_completed_lecture_and_study_tools():
    """1 completed lecture returns total_lectures=1 and counts verified study tools."""
    user, _, headers = create_test_user(name="Single Lecture User")
    vid = f"vid_{uuid.uuid4().hex[:6]}"
    create_mock_study_pack(vid, categories=["notes", "topics", "quiz", "flashcards", "revision_plan", "interview_questions"])

    tid = str(uuid.uuid4())
    create_task(
        task_id=tid,
        status="completed",
        url=f"https://youtube.com/watch?v={vid}",
        title="Deep Learning Foundations",
        user_id=user["id"]
    )
    update_task(tid, status="completed", video_id=vid, pdf_path="dummy.pdf")

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()

    assert data["total_lectures"] == 1
    assert data["total_study_tools"] == 6  # all 6 categories present
    assert data["last_activity"] is not None
    assert len(data["recent_lectures"]) == 1
    assert data["recent_lectures"][0]["task_id"] == tid
    assert data["recent_lectures"][0]["video_id"] == vid
    assert data["recent_lectures"][0]["title"] == "Deep Learning Foundations"


# --------------------------------------------------------------------------
# TEST 3: User with 3 completed lectures (NOT 200)
# --------------------------------------------------------------------------

def test_user_with_three_completed_lectures():
    """User with 3 completed lectures returns total_lectures=3 (not hardcoded 200)."""
    user, _, headers = create_test_user(name="Three Lectures User")

    for i in range(3):
        vid = f"vid_3_{i}_{uuid.uuid4().hex[:4]}"
        create_mock_study_pack(vid, categories=["notes", "quiz", "flashcards"])  # 3 tools each
        tid = str(uuid.uuid4())
        create_task(
            task_id=tid,
            status="completed",
            url=f"https://youtube.com/watch?v={vid}",
            title=f"Lecture #{i+1}",
            user_id=user["id"]
        )
        update_task(tid, status="completed", video_id=vid, pdf_path="dummy.pdf")

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()

    assert data["total_lectures"] == 3
    assert data["total_study_tools"] == 9  # 3 * 3
    assert len(data["recent_lectures"]) == 3


# --------------------------------------------------------------------------
# TEST 4: User Isolation (User A has 3, User B has 7)
# --------------------------------------------------------------------------

def test_strict_multi_user_isolation():
    """User A has 3 lectures, User B has 7 lectures. Neither leaks to the other."""
    user_a, _, headers_a = create_test_user(name="User A")
    user_b, _, headers_b = create_test_user(name="User B")

    # 3 lectures for User A (each with 2 study tools)
    for i in range(3):
        vid_a = f"vid_a_{i}_{uuid.uuid4().hex[:4]}"
        create_mock_study_pack(vid_a, categories=["notes", "quiz"])
        tid = str(uuid.uuid4())
        create_task(
            task_id=tid,
            status="completed",
            url=f"https://youtube.com/watch?v={vid_a}",
            title=f"User A Lecture #{i}",
            user_id=user_a["id"]
        )
        update_task(tid, status="completed", video_id=vid_a)

    # 7 lectures for User B (each with 4 study tools)
    for i in range(7):
        vid_b = f"vid_b_{i}_{uuid.uuid4().hex[:4]}"
        create_mock_study_pack(vid_b, categories=["notes", "topics", "quiz", "flashcards"])
        tid = str(uuid.uuid4())
        create_task(
            task_id=tid,
            status="completed",
            url=f"https://youtube.com/watch?v={vid_b}",
            title=f"User B Lecture #{i}",
            user_id=user_b["id"]
        )
        update_task(tid, status="completed", video_id=vid_b)

    # Query User A stats
    res_a = client.get("/dashboard/stats", headers=headers_a)
    assert res_a.status_code == 200
    data_a = res_a.json()
    assert data_a["total_lectures"] == 3
    assert data_a["total_study_tools"] == 6  # 3 * 2

    # Query User B stats
    res_b = client.get("/dashboard/stats", headers=headers_b)
    assert res_b.status_code == 200
    data_b = res_b.json()
    assert data_b["total_lectures"] == 7
    assert data_b["total_study_tools"] == 28  # 7 * 4


# --------------------------------------------------------------------------
# TEST 5: Failed lecture processing must NOT increment total_lectures
# --------------------------------------------------------------------------

def test_failed_task_not_counted_in_stats():
    """Failed tasks do not count towards total_lectures or study_tools."""
    user, _, headers = create_test_user(name="Failed Task User")

    # 1 completed task
    vid_ok = f"vid_ok_{uuid.uuid4().hex[:4]}"
    create_mock_study_pack(vid_ok, categories=["notes"])
    tid_ok = str(uuid.uuid4())
    create_task(tid_ok, status="completed", url=f"https://youtube.com/watch?v={vid_ok}", user_id=user["id"])
    update_task(tid_ok, status="completed", video_id=vid_ok)

    # 2 failed tasks
    tid_fail1 = str(uuid.uuid4())
    create_task(tid_fail1, status="pending", url="https://youtube.com/watch?v=bad1", user_id=user["id"])
    update_task(tid_fail1, status="failed", error="Invalid video URL")

    tid_fail2 = str(uuid.uuid4())
    create_task(tid_fail2, status="pending", url="https://youtube.com/watch?v=bad2", user_id=user["id"])
    update_task(tid_fail2, status="failed", error="Transcript unavailable")

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_lectures"] == 1
    assert data["total_study_tools"] == 1
    assert len(data["recent_lectures"]) == 1


# --------------------------------------------------------------------------
# TEST 6: Processing / pending task must NOT increment total_lectures
# --------------------------------------------------------------------------

def test_processing_task_not_counted_in_stats():
    """In-progress tasks (pending or processing) do not count towards total_lectures."""
    user, _, headers = create_test_user(name="Processing Task User")

    # 1 pending task
    tid_pending = str(uuid.uuid4())
    create_task(tid_pending, status="pending", url="https://youtube.com/watch?v=pend", user_id=user["id"])

    # 1 processing task
    tid_proc = str(uuid.uuid4())
    create_task(tid_proc, status="processing", url="https://youtube.com/watch?v=proc", user_id=user["id"])

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_lectures"] == 0
    assert data["total_study_tools"] == 0
    assert data["last_activity"] is None
    assert len(data["recent_lectures"]) == 0


# --------------------------------------------------------------------------
# TEST 7: Missing / corrupted study pack JSON handled gracefully
# --------------------------------------------------------------------------

def test_missing_and_corrupt_study_pack_json_handled_gracefully():
    """If a completed lecture has no JSON file or corrupted JSON, the API does not crash."""
    user, _, headers = create_test_user(name="Resilient User")

    # Lecture 1: Missing JSON file entirely
    vid_missing = f"vid_missing_{uuid.uuid4().hex[:6]}"
    tid_1 = str(uuid.uuid4())
    create_task(tid_1, status="completed", url=f"https://youtube.com/watch?v={vid_missing}", user_id=user["id"])
    update_task(tid_1, status="completed", video_id=vid_missing)

    # Lecture 2: Corrupted JSON file
    vid_corrupt = f"vid_corrupt_{uuid.uuid4().hex[:6]}"
    corrupt_path = OUTPUT_DIR / f"{vid_corrupt}.json"
    with open(corrupt_path, "w", encoding="utf-8") as f:
        f.write("{invalid json structure!!")
    _created_test_files.append(str(corrupt_path))

    tid_2 = str(uuid.uuid4())
    create_task(tid_2, status="completed", url=f"https://youtube.com/watch?v={vid_corrupt}", user_id=user["id"])
    update_task(tid_2, status="completed", video_id=vid_corrupt)

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_lectures"] == 2
    assert isinstance(data["total_study_tools"], int)
    assert len(data["recent_lectures"]) == 2


# --------------------------------------------------------------------------
# TEST 8: Study tool category counting unit verification
# --------------------------------------------------------------------------

def test_count_study_tool_categories_logic():
    """Direct unit testing of count_study_tool_categories with various partial dictionaries."""
    assert count_study_tool_categories({}) == 0
    assert count_study_tool_categories(None) == 0

    # Only notes
    assert count_study_tool_categories({"notes_markdown": "# Notes"}) == 1

    # Notes + Quiz
    assert count_study_tool_categories({
        "notes_markdown": "# Notes",
        "quiz": [{"question": "Q1?"}]
    }) == 2

    # Empty lists should not count
    assert count_study_tool_categories({
        "notes_markdown": "# Notes",
        "quiz": [],
        "flashcards": [],
        "topics": []
    }) == 1

    # Full 6 tools
    full_pack = {
        "notes_markdown": "# Notes",
        "topics": ["T1"],
        "quiz": [{"question": "Q"}],
        "flashcards": [{"front": "F", "back": "B"}],
        "revision_plan": [{"day": 1}],
        "interview_questions": {"basic": ["Q?"]}
    }
    assert count_study_tool_categories(full_pack) == 6


def test_resolve_task_title_prefers_human_cached_title_over_legacy_id_title():
    """Legacy placeholder titles must not expose the internal YouTube ID."""
    video_id = f"title_{uuid.uuid4().hex[:8]}"
    json_path = create_mock_study_pack(video_id)
    with open(json_path, "r", encoding="utf-8") as handle:
        pack = json.load(handle)
    pack["title"] = "Database Normalization Fundamentals"
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(pack, handle)

    assert resolve_task_title({
        "video_id": video_id,
        "title": f"Lecture Study Guide ({video_id})",
    }) == "Database Normalization Fundamentals"


def test_resolve_task_title_uses_safe_fallback_when_only_id_title_exists():
    """No raw identifier is shown when neither storage source has a real title."""
    video_id = f"title_{uuid.uuid4().hex[:8]}"
    create_mock_study_pack(video_id)

    assert resolve_task_title({
        "video_id": video_id,
        "title": f"Lecture Study Guide ({video_id})",
    }) == "Untitled Study Pack"


# --------------------------------------------------------------------------
# TEST 9: Recent lectures cap at 5 and order by created_at DESC
# --------------------------------------------------------------------------

def test_recent_lectures_capped_at_five():
    """User with 8 completed lectures gets maximum 5 recent_lectures."""
    user, _, headers = create_test_user(name="Active User")

    for i in range(8):
        vid = f"vid_rec_{i}_{uuid.uuid4().hex[:4]}"
        tid = str(uuid.uuid4())
        create_task(tid, status="completed", url=f"https://youtube.com/watch?v={vid}", title=f"Lecture {i}", user_id=user["id"])
        update_task(tid, status="completed", video_id=vid)

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_lectures"] == 8
    assert len(data["recent_lectures"]) == 5


# --------------------------------------------------------------------------
# TEST 10: 17 lectures total while 5 recent cards display (independent count)
# --------------------------------------------------------------------------

def test_seventeen_lectures_returns_exact_count_and_five_recent():
    """User with 17 completed lectures receives total_lectures=17 while recent_lectures has 5."""
    user, _, headers = create_test_user(name="High Volume User")

    for i in range(17):
        vid = f"vid_17_{i}_{uuid.uuid4().hex[:4]}"
        tid = str(uuid.uuid4())
        create_task(tid, status="completed", url=f"https://youtube.com/watch?v={vid}", title=f"Advanced AI Lecture {i}", user_id=user["id"])
        update_task(tid, status="completed", video_id=vid)

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["total_lectures"] == 17
    assert len(data["recent_lectures"]) == 5


# --------------------------------------------------------------------------
# TEST 11: Sequential user switching session verification
# --------------------------------------------------------------------------

def test_sequential_user_auth_switching_stats():
    """Sequential user dashboard queries verify session switching isolation."""
    user_a, token_a, headers_a = create_test_user(name="Alice")
    user_b, token_b, headers_b = create_test_user(name="Bob")

    # Create 2 tasks for Alice
    for i in range(2):
        tid = str(uuid.uuid4())
        create_task(tid, status="completed", url=f"https://youtube.com/watch?v=a_{i}", user_id=user_a["id"])

    # Create 4 tasks for Bob
    for i in range(4):
        tid = str(uuid.uuid4())
        create_task(tid, status="completed", url=f"https://youtube.com/watch?v=b_{i}", user_id=user_b["id"])

    # Alice checks
    res_a = client.get("/dashboard/stats", headers=headers_a)
    assert res_a.status_code == 200
    assert res_a.json()["total_lectures"] == 2

    # Bob checks
    res_b = client.get("/dashboard/stats", headers=headers_b)
    assert res_b.status_code == 200
    assert res_b.json()["total_lectures"] == 4

    # Alice checks again to ensure no state pollution
    res_a2 = client.get("/dashboard/stats", headers=headers_a)
    assert res_a2.status_code == 200
    assert res_a2.json()["total_lectures"] == 2


# --------------------------------------------------------------------------
# PHASE 5 TESTS: Demo Account Hardening & Curated Data Integrity
# --------------------------------------------------------------------------

def test_demo_account_contains_seeded_stats_without_pruning_user_work():
    """Demo retains the four curated lectures plus any user-created work."""
    from services.auth_service import ensure_demo_user, DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME
    ensure_demo_user()

    token = create_access_token(DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME)
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    data = res.json()

    assert data["total_lectures"] >= 4
    assert data["total_study_tools"] >= 24
    assert data["last_activity"] is not None
    assert 4 <= len(data["recent_lectures"]) <= 5

    library_res = client.get("/lectures", headers=headers)
    assert library_res.status_code == 200
    titles = [lec["title"] for lec in library_res.json()["lectures"]]
    assert "Multi-Programmed vs. Multi-Tasking Operating Systems" in titles
    assert "OSI Model in Computer Networking" in titles
    assert "Three Schema Architecture in DBMS" in titles
    assert "Introduction to Artificial Intelligence and Intelligent Agents" in titles


def test_demo_account_idempotent_seeding():
    """Repeated seeding adds no duplicates and preserves user-created work."""
    from services.auth_service import ensure_demo_user, DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME
    ensure_demo_user()
    token = create_access_token(DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME)
    headers = {"Authorization": f"Bearer {token}"}
    count_before = client.get("/dashboard/stats", headers=headers).json()["total_lectures"]
    for _ in range(3):
        ensure_demo_user()

    res = client.get("/dashboard/stats", headers=headers)
    assert res.status_code == 200
    assert res.json()["total_lectures"] == count_before


def test_multi_user_and_demo_isolation():
    """User A (3), User B (2), and Demo (4) have exact isolated statistics."""
    from services.auth_service import ensure_demo_user, DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME
    ensure_demo_user()

    user_a, _, headers_a = create_test_user(name="User A")
    user_b, _, headers_b = create_test_user(name="User B")
    token_demo = create_access_token(DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME)
    headers_demo = {"Authorization": f"Bearer {token_demo}"}

    # 3 lectures for User A
    for i in range(3):
        tid = str(uuid.uuid4())
        create_task(tid, status="completed", url=f"https://youtube.com/watch?v=a_{i}", user_id=user_a["id"])

    # 2 lectures for User B
    for i in range(2):
        tid = str(uuid.uuid4())
        create_task(tid, status="completed", url=f"https://youtube.com/watch?v=b_{i}", user_id=user_b["id"])

    assert client.get("/dashboard/stats", headers=headers_a).json()["total_lectures"] == 3
    assert client.get("/dashboard/stats", headers=headers_b).json()["total_lectures"] == 2
    assert client.get("/dashboard/stats", headers=headers_demo).json()["total_lectures"] >= 4


def test_unowned_tasks_not_assigned_to_demo():
    """Unowned tasks created in tests are not automatically sucked into demo account."""
    from services.auth_service import ensure_demo_user, DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME
    ensure_demo_user()

    token_demo = create_access_token(DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME)
    headers_demo = {"Authorization": f"Bearer {token_demo}"}
    count_before = client.get("/dashboard/stats", headers=headers_demo).json()["total_lectures"]

    unowned_tid = str(uuid.uuid4())
    create_task(unowned_tid, status="completed", url="https://youtube.com/watch?v=unowned", user_id=None)

    # Re-run ensure_demo_user
    ensure_demo_user()

    res = client.get("/dashboard/stats", headers=headers_demo)
    assert res.status_code == 200
    assert res.json()["total_lectures"] == count_before


def test_demo_seeding_preserves_user_created_lectures():
    """Application startup must never prune real work from the demo account."""
    from services.auth_service import ensure_demo_user, DEMO_USER_ID

    ensure_demo_user()
    task_id = str(uuid.uuid4())
    create_task(
        task_id,
        status="completed",
        url="https://youtube.com/watch?v=preserve001",
        user_id=DEMO_USER_ID,
        video_id="preserve001",
        title="User-created lecture",
    )
    try:
        ensure_demo_user()
        assert get_task(task_id) is not None
    finally:
        delete_task(task_id)


def test_demo_content_and_download_endpoints():
    """Demo lectures can be queried for study pack content and PDF download."""
    from services.auth_service import ensure_demo_user, DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME
    ensure_demo_user()

    token_demo = create_access_token(DEMO_USER_ID, DEMO_USER_EMAIL, DEMO_USER_NAME)
    headers_demo = {"Authorization": f"Bearer {token_demo}"}

    # Query content for first demo lecture
    demo_tid = "00000000-0000-4000-8000-000000000011"
    res_content = client.get(f"/tasks/{demo_tid}/content", headers=headers_demo)
    assert res_content.status_code == 200
    pack = res_content.json()
    assert pack.get("video_id") == "RUnKT887X30"
    assert "notes_markdown" in pack or "notes" in pack

    # Query download for first demo lecture. PDFs are generated artifacts and
    # are gitignored, so a fresh clone has the study-pack JSON but no PDF; the
    # download assertion only makes sense once one has been rendered.
    from main import OUTPUT_DIR
    demo_pdf = OUTPUT_DIR / "RUnKT887X30.pdf"
    if not demo_pdf.exists():
        pytest.skip(
            "Demo study-pack PDF is not present (backend/output/*.pdf is gitignored). "
            "Generate one with scripts/make_notes.py, or open a lecture in the app."
        )
    res_pdf = client.get(f"/download/{demo_tid}", headers=headers_demo)
    assert res_pdf.status_code == 200
    assert res_pdf.headers.get("content-type") == "application/pdf"
