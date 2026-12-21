import os
import json
import re
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List
from config import DB_PATH, DB_DIR, OUTPUT_DIR

# Setup structured logger
logger = logging.getLogger("task_repository")
logger.setLevel(logging.INFO)

_SAFE_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_GENERIC_TITLES = {
    "lecture study notes",
    "lecture study guide",
    "study notes",
    "study guide",
    "untitled study pack",
}


def is_generic_lecture_title(value: Any) -> bool:
    """Returns True for generated placeholder titles, not real source titles."""
    normalized = re.sub(r"\s+", " ", str(value or "")).strip().lower()
    return not normalized or normalized in _GENERIC_TITLES


def get_cached_study_pack_title(video_id: Optional[str]) -> Optional[str]:
    """Returns a stored study-pack title without exposing or trusting raw IDs."""
    if not video_id or not _SAFE_VIDEO_ID.fullmatch(video_id):
        return None
    json_path = OUTPUT_DIR / f"{video_id}.json"
    try:
        with open(json_path, "r", encoding="utf-8") as handle:
            study_pack = json.load(handle)
        from utils.lecture_identity import validate_study_pack_identity
        validate_study_pack_identity(study_pack, video_id)
        title = study_pack.get("title")
        if not isinstance(title, str) or is_generic_lecture_title(title):
            return None
        clean_title = title.strip()
        if video_id.lower() in clean_title.lower():
            return None
        return clean_title
    except (OSError, json.JSONDecodeError, AttributeError, ValueError):
        return None


def resolve_task_title(task: Dict[str, Any]) -> str:
    """Prefers persisted titles, then cached pack metadata, then a safe label."""
    stored_title = task.get("title")
    video_id = task.get("video_id")
    if isinstance(stored_title, str) and not is_generic_lecture_title(stored_title):
        clean_title = stored_title.strip()
        if not video_id or str(video_id).lower() not in clean_title.lower():
            return clean_title
    return get_cached_study_pack_title(video_id) or "Untitled Study Pack"


def _get_connection() -> sqlite3.Connection:
    """
    Creates a new SQLite connection context.
    Provides thread-safe connections for FastAPI BackgroundTasks.
    """
    os.makedirs(DB_DIR, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0)
    conn.row_factory = sqlite3.Row  # Enables access by column name dict keys
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn

# Phase 4 research instrumentation columns, added additively to the
# existing `tasks` table (never remove/redefine an existing column).
# Populated by services/ai.py (generation_method, model_name_used),
# prompts/smart.PROMPT_VERSION (prompt_version), and main.py
# (transcript_char_count). All nullable; absent on any row written before
# this migration, and simply left NULL for calls that don't supply them.
_RESEARCH_COLUMNS = {
    "generation_method": "TEXT",     # 'gemini' | 'offline_fallback'
    "model_name_used": "TEXT",       # e.g. one of FALLBACK_MODELS; NULL on offline fallback
    "prompt_version": "TEXT",        # e.g. 'SMART_PROMPT_v1'
    "transcript_char_count": "INTEGER",
}

# Phase 1 authentication and tenant-isolation columns, added additively
# to the existing `tasks` table. All nullable to preserve legacy tasks.
_AUTH_COLUMNS = {
    "user_id": "TEXT",
    "title": "TEXT",
}

_IDENTITY_COLUMNS = {
    "source_url": "TEXT",
}

# Account lifecycle columns on `users`, added additively. `email_verified` is
# NULL for accounts created before email verification existed; the API treats
# NULL as "not verified" so those accounts simply see the verify banner.
_ACCOUNT_COLUMNS = {
    "email_verified": "INTEGER",
    "email_verified_at": "TEXT",
}


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict) -> None:
    """
    Idempotently adds any missing columns to `table`. SQLite has no
    "ADD COLUMN IF NOT EXISTS", so existing columns are checked first via
    PRAGMA table_info before attempting to add each missing one.
    """
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for col, col_type in columns.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")


def initialize_database() -> None:
    """
    Creates the 'users' and 'tasks' tables inside SQLite database if they don't exist,
    applies additive column migrations for research & authentication, and sets up indexes.
    """
    try:
        with _get_connection() as conn:
            # Users table (Phase 1 authentication foundation)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
            """)
            _ensure_columns(conn, "users", _ACCOUNT_COLUMNS)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);")

            # Account lifecycle tokens (password reset, email verification).
            # Only the SHA-256 hash of the token is stored, so a database leak
            # cannot be replayed as a working reset link. Each row is single
            # use (used_at) and time limited (expires_at).
            for table in ("password_reset_tokens", "email_verification_tokens"):
                conn.execute(f"""
                    CREATE TABLE IF NOT EXISTS {table} (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        token_hash TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        used_at TEXT
                    );
                """)
                conn.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_{table}_user_id ON {table}(user_id);"
                )

            # Tasks table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    video_id TEXT,
                    status TEXT,
                    message TEXT,
                    pdf_path TEXT,
                    created_at TEXT,
                    updated_at TEXT,
                    error TEXT
                );
            """)
            _ensure_columns(conn, "tasks", _RESEARCH_COLUMNS)
            _ensure_columns(conn, "tasks", _AUTH_COLUMNS)
            _ensure_columns(conn, "tasks", _IDENTITY_COLUMNS)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_user_id ON tasks(user_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_user_created_at ON tasks(user_id, created_at DESC);")

            # Phase 4 research instrumentation: stage-level start/end
            # timestamps for latency analysis (RQ4). Kept as a separate
            # table (rather than widening `tasks` further) since a task
            # has many stage events, not one.
            conn.execute("""
                CREATE TABLE IF NOT EXISTS task_stage_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    event TEXT NOT NULL,
                    ts TEXT NOT NULL
                );
            """)

            # Phase 7: Real user learning activity & progress foundation
            conn.execute("""
                CREATE TABLE IF NOT EXISTS user_learning_activity (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    task_id TEXT,
                    activity_type TEXT NOT NULL,
                    score REAL,
                    correct_count INTEGER,
                    total_count INTEGER,
                    metadata TEXT,
                    created_at TEXT NOT NULL
                );
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_user_id ON user_learning_activity(user_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_user_created_at ON user_learning_activity(user_id, created_at DESC);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_learning_user_activity ON user_learning_activity(user_id, activity_type);")

            conn.commit()
            logger.info("SQLite database initialized successfully.")
    except sqlite3.Error as e:
        logger.error(f"Failed to initialize SQLite database: {e}")
        raise

def create_task(
    task_id: str,
    status: str,
    url: str,
    user_id: Optional[str] = None,
    title: Optional[str] = None,
    video_id: Optional[str] = None,
) -> None:
    """
    Saves a new background task tracker record.

    Args:
        task_id (str): Generated UUID.
        status (str): Initial task status (e.g. pending).
        url (str): Source YouTube URL.
        user_id (str, optional): Authenticated owner user ID.
        title (str, optional): Lecture or video title.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    task_id, video_id, source_url, status, message,
                    user_id, title, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id, video_id, url, status, f"Task created for URL: {url}",
                    user_id, title, now, now,
                )
            )
            conn.commit()
            logger.info(f"Task {task_id} successfully created in SQLite.")
    except sqlite3.Error as e:
        logger.error(f"Error creating task {task_id}: {e}")
        raise

def update_task(
    task_id: str,
    status: str,
    video_id: Optional[str] = None,
    pdf_path: Optional[str] = None,
    error: Optional[str] = None,
    message: Optional[str] = None,
    title: Optional[str] = None,
    user_id: Optional[str] = None,
    # --- Phase 4 research instrumentation (all optional, additive) ---
    generation_method: Optional[str] = None,
    model_name_used: Optional[str] = None,
    prompt_version: Optional[str] = None,
    transcript_char_count: Optional[int] = None,
) -> None:
    """
    Updates the parameters of an existing task tracker.

    Args:
        task_id (str): Task UUID key.
        status (str): Updated status value.
        video_id (str, optional): Derived YouTube Video ID.
        pdf_path (str, optional): Target file path.
        error (str, optional): Stacktrace / error details.
        message (str, optional): Live progress message description.
        title (str, optional): Derived lecture study guide title.
        user_id (str, optional): Owner user ID.
        generation_method (str, optional): Phase 4 instrumentation —
            'gemini' | 'offline_fallback'. See services/ai.generate_notes.
        model_name_used (str, optional): Phase 4 instrumentation — which
            fallback model actually responded (NULL on offline fallback).
        prompt_version (str, optional): Phase 4 instrumentation —
            prompts.smart.PROMPT_VERSION at generation time.
        transcript_char_count (int, optional): Phase 4 instrumentation —
            length of the transcript text actually used.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            # We use COALESCE to update parameters optionally without overwriting existing data with None
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    video_id = COALESCE(?, video_id),
                    pdf_path = COALESCE(?, pdf_path),
                    error = COALESCE(?, error),
                    message = COALESCE(?, message),
                    title = COALESCE(?, title),
                    user_id = COALESCE(?, user_id),
                    generation_method = COALESCE(?, generation_method),
                    model_name_used = COALESCE(?, model_name_used),
                    prompt_version = COALESCE(?, prompt_version),
                    transcript_char_count = COALESCE(?, transcript_char_count),
                    updated_at = ?
                WHERE task_id = ?
                """,
                (
                    status, video_id, pdf_path, error, message,
                    title, user_id,
                    generation_method, model_name_used, prompt_version, transcript_char_count,
                    now, task_id,
                )
            )
            conn.commit()
            logger.info(f"Task {task_id} updated successfully. Status: {status}")
    except sqlite3.Error as e:
        logger.error(f"Error updating task {task_id}: {e}")
        raise


def log_stage_event(task_id: str, stage: str, event: str) -> None:
    """
    Phase 4 research instrumentation: records a single stage-level
    start/end timestamp for latency analysis (RQ4).

    Deliberately best-effort — unlike every other function in this module,
    a failure here is logged and swallowed rather than raised, because
    instrumentation must never be able to interrupt the real processing
    pipeline (Phase 3 §14 design decision).

    Args:
        task_id (str): Task UUID key.
        stage (str): one of 'transcript_fetch', 'ai_generation',
            'transformation', 'pdf_render' (not enforced, so new stages
            can be added without a migration).
        event (str): 'start' | 'end'.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            conn.execute(
                "INSERT INTO task_stage_events (task_id, stage, event, ts) VALUES (?, ?, ?, ?)",
                (task_id, stage, event, now)
            )
            conn.commit()
    except sqlite3.Error as e:
        logger.warning(f"Failed to log stage event ({stage}/{event}) for task {task_id}: {e}")


def get_stage_events(task_id: str) -> List[Dict[str, Any]]:
    """
    Phase 4 research instrumentation: returns all recorded stage events
    for a task, ordered chronologically, for latency-analysis scripts.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM task_stage_events WHERE task_id = ? ORDER BY id ASC",
                (task_id,)
            )
            return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        logger.error(f"Error fetching stage events for task {task_id}: {e}")
        raise

def get_task(task_id: str) -> Optional[Dict[str, Any]]:
    """
    Retrieves task properties by ID as a dictionary.

    Args:
        task_id (str): Task UUID.

    Returns:
        dict, optional: Task record dict if found, else None.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM tasks WHERE task_id = ?",
                (task_id,)
            )
            row = cursor.fetchone()
            if row:
                return dict(row)
            return None
    except sqlite3.Error as e:
        logger.error(f"Error fetching task {task_id}: {e}")
        raise

def delete_task(task_id: str) -> bool:
    """
    Deletes a task by ID.

    Args:
        task_id (str): Task UUID.

    Returns:
        bool: True if row deleted, else False.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
            conn.commit()
            deleted = cursor.rowcount > 0
            if deleted:
                logger.info(f"Task {task_id} deleted successfully.")
            return deleted
    except sqlite3.Error as e:
        logger.error(f"Error deleting task {task_id}: {e}")
        raise

def list_tasks() -> List[Dict[str, Any]]:
    """
    Lists all task records ordered by creation date.

    Returns:
        list[dict]: All tasks.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC")
            return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        logger.error(f"Error listing tasks: {e}")
        raise


# =====================================================================
# Phase 1: Authentication & User Data Persistence Repository Functions
# =====================================================================

def create_user(
    email: str,
    name: str,
    password_hash: str,
    salt: str,
    user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Creates a new user record.
    Email is normalized to lowercase.
    Returns the created user record (excluding password_hash and salt for safety).
    Raises ValueError if a user with the given email already exists.
    """
    import uuid
    norm_email = email.strip().lower()
    uid = user_id or str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            conn.execute(
                """
                INSERT INTO users (id, email, name, password_hash, salt, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (uid, norm_email, name.strip(), password_hash, salt, now, now)
            )
            conn.commit()
            logger.info(f"User {uid} ({norm_email}) created successfully.")
            return {
                "id": uid,
                "email": norm_email,
                "name": name.strip(),
                "created_at": now,
                "updated_at": now,
            }
    except sqlite3.IntegrityError as ie:
        logger.warning(f"Failed to create user with email '{norm_email}': integrity constraint violated: {ie}")
        raise ValueError(f"User with email '{norm_email}' already exists.") from ie
    except sqlite3.Error as e:
        logger.error(f"Database error creating user '{norm_email}': {e}")
        raise


def get_user_by_id(user_id: str, include_secrets: bool = False) -> Optional[Dict[str, Any]]:
    """
    Retrieves user record by unique ID.
    By default (include_secrets=False), password_hash and salt are removed.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            row = cursor.fetchone()
            if not row:
                return None
            data = dict(row)
            if not include_secrets:
                data.pop("password_hash", None)
                data.pop("salt", None)
            return data
    except sqlite3.Error as e:
        logger.error(f"Error fetching user by ID {user_id}: {e}")
        raise


def get_user_by_email(email: str, include_secrets: bool = False) -> Optional[Dict[str, Any]]:
    """
    Retrieves user record by normalized lowercase email.
    By default (include_secrets=False), password_hash and salt are removed.
    """
    norm_email = email.strip().lower()
    try:
        with _get_connection() as conn:
            cursor = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,))
            row = cursor.fetchone()
            if not row:
                return None
            data = dict(row)
            if not include_secrets:
                data.pop("password_hash", None)
                data.pop("salt", None)
            return data
    except sqlite3.Error as e:
        logger.error(f"Error fetching user by email '{norm_email}': {e}")
        raise


def create_or_update_legacy_demo_user(
    email: str,
    name: str,
    password_hash: str,
    salt: str,
    user_id: str,
) -> Dict[str, Any]:
    """
    Idempotently creates or updates the seeded legacy/demo user record.
    Guarantees deterministic demo user existence for evaluations/testing.
    """
    norm_email = email.strip().lower()
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            cursor = conn.execute("SELECT id FROM users WHERE id = ? OR email = ?", (user_id, norm_email))
            existing = cursor.fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE users
                    SET email = ?, name = ?, password_hash = ?, salt = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (norm_email, name, password_hash, salt, now, existing["id"])
                )
                conn.commit()
                return {"id": existing["id"], "email": norm_email, "name": name, "updated_at": now}
            else:
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, password_hash, salt, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, norm_email, name, password_hash, salt, now, now)
                )
                conn.commit()
                return {"id": user_id, "email": norm_email, "name": name, "created_at": now, "updated_at": now}
    except sqlite3.Error as e:
        logger.error(f"Error creating/updating legacy demo user: {e}")
        raise


def assign_task_to_user(task_id: str, user_id: str) -> bool:
    """
    Assigns an existing task to a specific user.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "UPDATE tasks SET user_id = ?, updated_at = ? WHERE task_id = ?",
                (user_id, now, task_id)
            )
            conn.commit()
            return cursor.rowcount > 0
    except sqlite3.Error as e:
        logger.error(f"Error assigning task {task_id} to user {user_id}: {e}")
        raise


def assign_unowned_tasks_to_user(user_id: str) -> int:
    """
    Assigns all legacy tasks with user_id IS NULL to the specified user (e.g. demo/legacy user).
    Idempotent: if all tasks are already assigned, returns 0.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "UPDATE tasks SET user_id = ?, updated_at = ? WHERE user_id IS NULL",
                (user_id, now)
            )
            conn.commit()
            if cursor.rowcount > 0:
                logger.info(f"Assigned {cursor.rowcount} legacy unowned tasks to user {user_id}.")
            return cursor.rowcount
    except sqlite3.Error as e:
        logger.error(f"Error assigning unowned tasks to user {user_id}: {e}")
        raise


def list_user_tasks(user_id: str, limit: int = 100) -> List[Dict[str, Any]]:
    """
    Returns all tasks belonging to a specific user, ordered by creation date descending.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT * FROM tasks
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, limit)
            )
            return [dict(row) for row in cursor.fetchall()]
    except sqlite3.Error as e:
        logger.error(f"Error listing tasks for user {user_id}: {e}")
        raise


def deduplicate_lecture_tasks(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Returns one canonical library row per YouTube video.

    A completed task wins over an in-progress/failed retry. Within the same
    status class, the newest row wins. Tasks without a video ID remain unique.
    """
    status_priority = {"completed": 3, "processing": 2, "pending": 1, "failed": 0}
    chosen: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for task in tasks:
        video_id = str(task.get("video_id") or "").strip()
        key = f"video:{video_id}" if video_id else f"task:{task.get('task_id')}"
        if key not in chosen:
            chosen[key] = task
            order.append(key)
            continue
        current = chosen[key]
        candidate_score = (
            status_priority.get(str(task.get("status")), -1),
            str(task.get("updated_at") or task.get("created_at") or ""),
        )
        current_score = (
            status_priority.get(str(current.get("status")), -1),
            str(current.get("updated_at") or current.get("created_at") or ""),
        )
        if candidate_score > current_score:
            chosen[key] = task
    return [chosen[key] for key in order]


def get_latest_completed_task_for_user_video(user_id: str, video_id: str) -> Optional[Dict[str, Any]]:
    """Finds the reusable completed task for a user's already-processed video."""
    try:
        with _get_connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM tasks
                WHERE user_id = ? AND video_id = ? AND status = 'completed'
                ORDER BY updated_at DESC, created_at DESC
                LIMIT 1
                """,
                (user_id, video_id),
            ).fetchone()
            return dict(row) if row else None
    except sqlite3.Error as e:
        logger.error(f"Error finding completed task for user {user_id}, video {video_id}: {e}")
        raise


def verify_task_ownership(task_id: str, user_id: str) -> bool:
    """
    Verifies if a specific task belongs to the given user.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "SELECT 1 FROM tasks WHERE task_id = ? AND user_id = ?",
                (task_id, user_id)
            )
            return cursor.fetchone() is not None
    except sqlite3.Error as e:
        logger.error(f"Error verifying task ownership for task {task_id} and user {user_id}: {e}")
        raise


def get_task_for_user(task_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    """
    Retrieves task properties by ID ensuring it belongs to the given user.
    Returns None if not found or if the task belongs to a different user.
    If the requesting user is the demo user, also allows access to unowned legacy tasks (user_id IS NULL).
    """
    from config import DEMO_USER_ID
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT * FROM tasks
                WHERE task_id = ?
                  AND (user_id = ? OR (user_id IS NULL AND ? = ?))
                """,
                (task_id, user_id, user_id, DEMO_USER_ID)
            )
            row = cursor.fetchone()
            if row:
                return dict(row)
            return None
    except sqlite3.Error as e:
        logger.error(f"Error fetching task {task_id} for user {user_id}: {e}")
        raise


def claim_unowned_tasks(task_ids: List[str], user_id: str) -> List[str]:
    """
    Associates unowned tasks (user_id IS NULL) with the authenticated user.
    Never overwrites or steals tasks already owned by another user.
    Returns list of task IDs successfully claimed or already owned by user_id.
    """
    if not task_ids:
        return []

    claimed_ids: List[str] = []
    now = datetime.now(timezone.utc).isoformat()
    try:
        with _get_connection() as conn:
            for tid in task_ids:
                cursor = conn.execute("SELECT user_id FROM tasks WHERE task_id = ?", (tid,))
                row = cursor.fetchone()
                if not row:
                    continue
                current_owner = row["user_id"]
                if current_owner == user_id:
                    claimed_ids.append(tid)
                elif current_owner is None:
                    conn.execute(
                        "UPDATE tasks SET user_id = ?, updated_at = ? WHERE task_id = ? AND user_id IS NULL",
                        (user_id, now, tid)
                    )
                    claimed_ids.append(tid)
                # Else: owned by another user -> strictly preserved and cannot be claimed
            conn.commit()
            return claimed_ids
    except sqlite3.Error as e:
        logger.error(f"Error claiming unowned tasks for user {user_id}: {e}")
        raise


def count_study_tool_categories(study_pack: Dict[str, Any]) -> int:
    """
    Inspects a structured study pack dictionary and counts verified, non-empty tool categories.
    Supported tool categories:
    1. notes (notes_markdown or notes)
    2. topics (list of key concepts)
    3. quiz (interactive MCQs)
    4. flashcards (Q&A flashcards)
    5. revision_plan (spaced repetition plan)
    6. interview_questions (basic, intermediate, advanced interview prep)
    """
    if not isinstance(study_pack, dict):
        return 0

    count = 0
    # 1. Notes
    if study_pack.get("notes_markdown") or study_pack.get("notes"):
        count += 1

    # 2. Topics
    topics = study_pack.get("topics")
    if isinstance(topics, list) and len(topics) > 0:
        count += 1

    # 3. Quiz
    quiz = study_pack.get("quiz")
    if isinstance(quiz, list) and len(quiz) > 0:
        count += 1

    # 4. Flashcards
    flashcards = study_pack.get("flashcards")
    if isinstance(flashcards, list) and len(flashcards) > 0:
        count += 1

    # 5. Revision Plan
    rev_plan = study_pack.get("revision_plan")
    if (isinstance(rev_plan, list) and len(rev_plan) > 0) or (isinstance(rev_plan, dict) and len(rev_plan) > 0):
        count += 1

    # 6. Interview Questions
    interview = study_pack.get("interview_questions")
    if isinstance(interview, dict) and any(bool(v) for v in interview.values()):
        count += 1
    elif isinstance(interview, list) and len(interview) > 0:
        count += 1

    return count


def get_user_completed_lectures_count(user_id: str) -> int:
    """
    Returns the exact count of successfully completed lecture tasks for the given user.
    Does not count failed or processing tasks.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT COUNT(DISTINCT COALESCE(NULLIF(video_id, ''), task_id))
                FROM tasks
                WHERE user_id = ? AND status = 'completed'
                """,
                (user_id,)
            )
            return int(cursor.fetchone()[0])
    except sqlite3.Error as e:
        logger.error(f"Error counting completed lectures for user {user_id}: {e}")
        raise


def get_user_last_activity_timestamp(user_id: str) -> Optional[str]:
    """
    Retrieves the ISO timestamp of the most recent completed lecture for the given user.
    Returns None if the user has no completed lectures.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "SELECT created_at FROM tasks WHERE user_id = ? AND status = 'completed' ORDER BY created_at DESC LIMIT 1",
                (user_id,)
            )
            row = cursor.fetchone()
            return row["created_at"] if row else None
    except sqlite3.Error as e:
        logger.error(f"Error retrieving last activity for user {user_id}: {e}")
        raise


def get_user_study_tools_total_count(user_id: str) -> int:
    """
    Calculates the total number of verified study tool categories across all
    completed lectures owned by the user by inspecting the actual study pack files.
    Gracefully handles missing, corrupted, or incomplete study packs.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "SELECT video_id, pdf_path FROM tasks WHERE user_id = ? AND status = 'completed'",
                (user_id,)
            )
            rows = cursor.fetchall()

        total_tools = 0
        seen_video_ids = set()
        for r in rows:
            vid = r["video_id"]
            unique_key = vid or f"task:{r['pdf_path']}"
            if unique_key in seen_video_ids:
                continue
            seen_video_ids.add(unique_key)
            if not vid:
                if r["pdf_path"] and os.path.exists(r["pdf_path"]):
                    total_tools += 1
                continue

            json_path = OUTPUT_DIR / f"{vid}.json"
            if json_path.exists():
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        pack_data = json.load(f)
                    if isinstance(pack_data, dict):
                        total_tools += count_study_tool_categories(pack_data)
                    elif r["pdf_path"] and os.path.exists(r["pdf_path"]):
                        total_tools += 1
                except Exception as err:
                    logger.warning(f"Error reading study pack JSON for {vid}: {err}")
                    if r["pdf_path"] and os.path.exists(r["pdf_path"]):
                        total_tools += 1
            elif r["pdf_path"] and os.path.exists(r["pdf_path"]):
                total_tools += 1

        return total_tools
    except sqlite3.Error as e:
        logger.error(f"Error calculating total study tools for user {user_id}: {e}")
        raise


def get_user_recent_completed_lectures(user_id: str, limit: int = 5) -> List[Dict[str, Any]]:
    """
    Returns up to `limit` most recent completed lectures for the user.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT * FROM tasks
                WHERE user_id = ? AND status = 'completed'
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, max(limit * 20, 200))
            )
            tasks = deduplicate_lecture_tasks([dict(row) for row in cursor.fetchall()])[:limit]

        lectures = []
        for t in tasks:
            vid = t.get("video_id")
            title = resolve_task_title(t)

            pdf_exists = bool(t.get("pdf_path") and os.path.exists(t["pdf_path"]))
            lectures.append({
                "task_id": t["task_id"],
                "video_id": vid,
                "title": title,
                "status": t["status"],
                "message": t.get("message"),
                "created_at": t["created_at"],
                "updated_at": t.get("updated_at"),
                "has_pdf": pdf_exists,
                "resources": ["notes", "quiz", "flashcards", "revision", "interview"]
            })
        return lectures
    except sqlite3.Error as e:
        logger.error(f"Error listing recent completed lectures for user {user_id}: {e}")
        raise


def get_user_dashboard_stats(user_id: str) -> Dict[str, Any]:
    """
    Assembles user-specific real dashboard statistics:
    - total_lectures: count of successfully completed lectures
    - total_study_tools: sum of verified study tool categories across all completed lectures
    - last_activity: timestamp of latest completed lecture
    - recent_lectures: up to 5 newest completed lecture cards
    """
    total_lectures = get_user_completed_lectures_count(user_id)
    total_study_tools = get_user_study_tools_total_count(user_id)
    last_activity = get_user_last_activity_timestamp(user_id)
    recent_lectures = get_user_recent_completed_lectures(user_id, limit=5)

    return {
        "total_lectures": total_lectures,
        "total_study_tools": total_study_tools,
        "last_activity": last_activity,
        "recent_lectures": recent_lectures,
    }


# =====================================================================
# Phase 7: Real User Learning Activity & Progress Tracking
# =====================================================================

def calculate_user_learning_streak(user_id: str, current_date: Optional[datetime] = None) -> int:
    """
    Calculates consecutive active learning days based on distinct UTC dates of user_learning_activity.
    If the user has activity today (or yesterday), counts backwards continuous consecutive days.
    Returns 0 if the user has no recent activity or no activity records.
    """
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                """
                SELECT DISTINCT substr(created_at, 1, 10) AS active_date
                FROM user_learning_activity
                WHERE user_id = ?
                ORDER BY active_date DESC
                """,
                (user_id,)
            )
            rows = cursor.fetchall()
            if not rows:
                return 0

            active_dates = set()
            for r in rows:
                try:
                    active_dates.add(datetime.fromisoformat(r["active_date"]).date())
                except Exception:
                    pass

            if not active_dates:
                return 0

            today = current_date.date() if current_date else datetime.now(timezone.utc).date()
            yesterday = today - timedelta(days=1)

            # Streak continues if active today or yesterday
            if today in active_dates:
                check_date = today
            elif yesterday in active_dates:
                check_date = yesterday
            else:
                return 0

            streak = 0
            while check_date in active_dates:
                streak += 1
                check_date -= timedelta(days=1)

            return streak
    except sqlite3.Error as e:
        logger.error(f"Error calculating streak for user {user_id}: {e}")
        raise


def record_learning_activity(
    user_id: str,
    activity_type: str,
    task_id: Optional[str] = None,
    score: Optional[float] = None,
    correct_count: Optional[int] = None,
    total_count: Optional[int] = None,
    metadata: Optional[Dict[str, Any]] = None,
    created_at: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Records a verified user learning action (e.g. 'quiz_attempt', 'flashcard_review').
    Provides duplicate protection against rapid duplicate clicks (within 2s).
    """
    import uuid
    if not activity_type or activity_type not in ("quiz_attempt", "flashcard_review"):
        raise ValueError(f"Invalid activity_type: {activity_type}")

    if score is not None and (score < 0 or score > 100):
        raise ValueError(f"Score must be between 0 and 100, got: {score}")

    if correct_count is not None and correct_count < 0:
        raise ValueError(f"correct_count cannot be negative, got: {correct_count}")

    if total_count is not None and total_count < 0:
        raise ValueError(f"total_count cannot be negative, got: {total_count}")

    if correct_count is not None and total_count is not None and correct_count > total_count:
        raise ValueError(f"correct_count ({correct_count}) cannot exceed total_count ({total_count})")

    now = created_at or datetime.now(timezone.utc).isoformat()
    meta_json = json.dumps(metadata or {})
    activity_id = str(uuid.uuid4())

    try:
        with _get_connection() as conn:
            # Duplicate protection: check if an identical activity was recorded within the last 2 seconds
            cursor = conn.execute(
                """
                SELECT id, user_id, task_id, activity_type, score, correct_count, total_count, metadata, created_at
                FROM user_learning_activity
                WHERE user_id = ? AND activity_type = ? AND (task_id = ? OR (task_id IS NULL AND ? IS NULL))
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (user_id, activity_type, task_id, task_id)
            )
            last_row = cursor.fetchone()
            if last_row:
                try:
                    last_time = datetime.fromisoformat(last_row["created_at"])
                    current_time = datetime.fromisoformat(now)
                    if abs((current_time - last_time).total_seconds()) < 2.0:
                        try:
                            last_metadata = json.loads(last_row["metadata"] or "{}")
                        except (json.JSONDecodeError, TypeError):
                            last_metadata = {}
                        if (
                            last_row["score"] == score
                            and last_row["correct_count"] == correct_count
                            and last_row["total_count"] == total_count
                            and last_metadata == (metadata or {})
                        ):
                            logger.info(f"Duplicate learning activity suppressed for user {user_id}, activity {activity_type}")
                            row_dict = dict(last_row)
                            if row_dict.get("metadata"):
                                try:
                                    row_dict["metadata"] = json.loads(row_dict["metadata"])
                                except Exception:
                                    pass
                            return row_dict
                except Exception:
                    pass

            conn.execute(
                """
                INSERT INTO user_learning_activity (
                    id, user_id, task_id, activity_type, score, correct_count, total_count, metadata, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (activity_id, user_id, task_id, activity_type, score, correct_count, total_count, meta_json, now)
            )
            conn.commit()
            logger.info(f"Recorded learning activity {activity_id} ({activity_type}) for user {user_id}")

            return {
                "id": activity_id,
                "user_id": user_id,
                "task_id": task_id,
                "activity_type": activity_type,
                "score": score,
                "correct_count": correct_count,
                "total_count": total_count,
                "metadata": metadata or {},
                "created_at": now
            }
    except sqlite3.Error as e:
        logger.error(f"Error recording learning activity for user {user_id}: {e}")
        raise


def get_user_learning_progress(user_id: str) -> Dict[str, Any]:
    """
    Assembles real, persisted learning progress metrics for the authenticated user.
    Returns:
    - quiz: { attempts, questions_answered, correct_answers, accuracy, average_score }
    - flashcards: { reviewed, mastered }
    - activity: { total_activities, active_days, current_streak, last_active }
    """
    try:
        with _get_connection() as conn:
            # 1. Quiz statistics
            cursor = conn.execute(
                """
                SELECT
                    COUNT(*) AS attempts,
                    COALESCE(SUM(total_count), 0) AS questions_answered,
                    COALESCE(SUM(correct_count), 0) AS correct_answers,
                    COALESCE(AVG(score), 0.0) AS avg_score
                FROM user_learning_activity
                WHERE user_id = ? AND activity_type = 'quiz_attempt'
                """,
                (user_id,)
            )
            quiz_row = cursor.fetchone()
            quiz_attempts = int(quiz_row["attempts"]) if quiz_row else 0
            questions_answered = int(quiz_row["questions_answered"]) if quiz_row else 0
            correct_answers = int(quiz_row["correct_answers"]) if quiz_row else 0
            avg_score = round(float(quiz_row["avg_score"]), 1) if quiz_row and quiz_attempts > 0 else 0
            accuracy = round((correct_answers / questions_answered) * 100, 1) if questions_answered > 0 else 0

            # 2. Flashcard statistics
            cursor = conn.execute(
                """
                SELECT
                    COALESCE(SUM(total_count), 0) AS reviewed,
                    COALESCE(SUM(correct_count), 0) AS mastered
                FROM user_learning_activity
                WHERE user_id = ? AND activity_type = 'flashcard_review'
                """,
                (user_id,)
            )
            fc_row = cursor.fetchone()
            fc_reviewed = int(fc_row["reviewed"]) if fc_row else 0
            fc_mastered = int(fc_row["mastered"]) if fc_row else 0

            # 3. Activity & active days
            cursor = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_activities,
                    COUNT(DISTINCT substr(created_at, 1, 10)) AS active_days,
                    MAX(created_at) AS last_active
                FROM user_learning_activity
                WHERE user_id = ?
                """,
                (user_id,)
            )
            act_row = cursor.fetchone()
            total_activities = int(act_row["total_activities"]) if act_row else 0
            active_days = int(act_row["active_days"]) if act_row else 0
            last_active = act_row["last_active"] if act_row and act_row["last_active"] else None

        current_streak = calculate_user_learning_streak(user_id)

        return {
            "quiz": {
                "attempts": quiz_attempts,
                "questions_answered": questions_answered,
                "correct_answers": correct_answers,
                "accuracy": accuracy,
                "average_score": avg_score,
            },
            "flashcards": {
                "reviewed": fc_reviewed,
                "mastered": fc_mastered,
            },
            "activity": {
                "total_activities": total_activities,
                "active_days": active_days,
                "current_streak": current_streak,
                "last_active": last_active,
            },
        }
    except sqlite3.Error as e:
        logger.error(f"Error calculating learning progress for user {user_id}: {e}")
        raise


# =====================================================================
# Phase 8: Account lifecycle (password reset, email verification, delete)
# =====================================================================

def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_password_reset_token(user_id: str, token_hash: str, expires_at: str) -> str:
    """
    Stores a hashed password-reset token and invalidates every earlier unused
    token for the same user, so only the newest reset link can be used.
    Returns the token row id.
    """
    import uuid
    token_id = str(uuid.uuid4())
    now = _iso_now()
    try:
        with _get_connection() as conn:
            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now, user_id),
            )
            conn.execute(
                """
                INSERT INTO password_reset_tokens (id, user_id, token_hash, created_at, expires_at, used_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (token_id, user_id, token_hash, now, expires_at),
            )
            conn.commit()
            return token_id
    except sqlite3.Error as e:
        logger.error(f"Error creating password reset token for user {user_id}: {e}")
        raise


def get_password_reset_token(token_hash: str) -> Optional[Dict[str, Any]]:
    """Returns the token row for a hash, or None."""
    try:
        with _get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM password_reset_tokens WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            return dict(row) if row else None
    except sqlite3.Error as e:
        logger.error(f"Error fetching password reset token: {e}")
        raise


def mark_password_reset_token_used(token_id: str) -> None:
    try:
        with _get_connection() as conn:
            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (_iso_now(), token_id),
            )
            conn.commit()
    except sqlite3.Error as e:
        logger.error(f"Error marking password reset token {token_id} used: {e}")
        raise


def create_email_verification_token(user_id: str, token_hash: str, expires_at: str) -> str:
    """Stores a hashed email-verification token, invalidating older unused ones."""
    import uuid
    token_id = str(uuid.uuid4())
    now = _iso_now()
    try:
        with _get_connection() as conn:
            conn.execute(
                "UPDATE email_verification_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now, user_id),
            )
            conn.execute(
                """
                INSERT INTO email_verification_tokens (id, user_id, token_hash, created_at, expires_at, used_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (token_id, user_id, token_hash, now, expires_at),
            )
            conn.commit()
            return token_id
    except sqlite3.Error as e:
        logger.error(f"Error creating verification token for user {user_id}: {e}")
        raise


def get_email_verification_token(token_hash: str) -> Optional[Dict[str, Any]]:
    try:
        with _get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM email_verification_tokens WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            return dict(row) if row else None
    except sqlite3.Error as e:
        logger.error(f"Error fetching email verification token: {e}")
        raise


def mark_email_verification_token_used(token_id: str) -> None:
    try:
        with _get_connection() as conn:
            conn.execute(
                "UPDATE email_verification_tokens SET used_at = ? WHERE id = ? AND used_at IS NULL",
                (_iso_now(), token_id),
            )
            conn.commit()
    except sqlite3.Error as e:
        logger.error(f"Error marking verification token {token_id} used: {e}")
        raise


def update_user_password(user_id: str, password_hash: str, salt: str) -> bool:
    """Replaces a user's password hash and invalidates unused reset tokens."""
    now = _iso_now()
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET password_hash = ?, salt = ?, updated_at = ? WHERE id = ?",
                (password_hash, salt, now, user_id),
            )
            conn.execute(
                "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
                (now, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0
    except sqlite3.Error as e:
        logger.error(f"Error updating password for user {user_id}: {e}")
        raise


def set_user_email_verified(user_id: str, verified: bool = True) -> bool:
    try:
        with _get_connection() as conn:
            cursor = conn.execute(
                "UPDATE users SET email_verified = ?, email_verified_at = ?, updated_at = ? WHERE id = ?",
                (1 if verified else 0, _iso_now() if verified else None, _iso_now(), user_id),
            )
            conn.commit()
            return cursor.rowcount > 0
    except sqlite3.Error as e:
        logger.error(f"Error setting email verification for user {user_id}: {e}")
        raise


def is_user_email_verified(user: Optional[Dict[str, Any]]) -> bool:
    """True only when the account has an explicit verified flag (NULL means no)."""
    if not user:
        return False
    try:
        return int(user.get("email_verified") or 0) == 1
    except (TypeError, ValueError):
        return False


def count_tasks_for_video(video_id: str) -> int:
    """How many task rows (any user) still point at a lecture's study pack."""
    try:
        with _get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM tasks WHERE video_id = ?", (video_id,)
            ).fetchone()
            return int(row[0]) if row else 0
    except sqlite3.Error as e:
        logger.error(f"Error counting tasks for video {video_id}: {e}")
        raise


def delete_user_account(user_id: str) -> Dict[str, Any]:
    """
    Deletes a user and everything owned by them: task rows, learning activity,
    and outstanding account tokens. Returns the deleted task ids and video ids
    so the caller can remove generated files that no other user still owns.
    """
    try:
        with _get_connection() as conn:
            task_rows = conn.execute(
                "SELECT task_id, video_id FROM tasks WHERE user_id = ?", (user_id,)
            ).fetchall()
            task_ids = [row["task_id"] for row in task_rows]
            video_ids = sorted({row["video_id"] for row in task_rows if row["video_id"]})

            conn.execute("DELETE FROM tasks WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM user_learning_activity WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM password_reset_tokens WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM email_verification_tokens WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
            logger.info(
                f"Deleted account {user_id} with {len(task_ids)} tasks and {len(video_ids)} videos."
            )
            return {"task_ids": task_ids, "video_ids": video_ids}
    except sqlite3.Error as e:
        logger.error(f"Error deleting account {user_id}: {e}")
        raise


def purge_expired_account_tokens() -> int:
    """Housekeeping: drops account tokens that expired more than a day ago."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    removed = 0
    try:
        with _get_connection() as conn:
            for table in ("password_reset_tokens", "email_verification_tokens"):
                cursor = conn.execute(f"DELETE FROM {table} WHERE expires_at < ?", (cutoff,))
                removed += cursor.rowcount or 0
            conn.commit()
            return removed
    except sqlite3.Error as e:
        logger.error(f"Error purging expired account tokens: {e}")
        return removed
