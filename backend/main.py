import os
import sys
import uuid
import re
import logging
import json
import threading
from pathlib import Path
from contextlib import asynccontextmanager
from typing import List, Dict, Any, Optional
from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends, status
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Setup system-wide logger configuration (Server Reloaded)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("main")

DEGRADED_LECTURE_NOTICE = (
    "This study pack was generated without the AI notes model. It is a raw extract of the "
    "lecture transcript, not structured notes. Regenerate the lecture before studying from it."
)


def is_degraded_task(task: Optional[Dict[str, Any]]) -> bool:
    """True when a lecture's notes came from the non-AI fallback, not the model."""
    return bool(task) and task.get("generation_method") == "offline_fallback"

_video_lock_guard = threading.Lock()
_video_locks: Dict[str, threading.Lock] = {}


def _video_lock(video_id: str) -> threading.Lock:
    """Serialize cache publication for the same video, never across videos."""
    with _video_lock_guard:
        return _video_locks.setdefault(video_id, threading.Lock())


def _atomic_write_json(path: Path, payload: Dict[str, Any], task_id: str) -> None:
    temporary = path.with_name(f".{path.name}.{task_id}.tmp")
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _load_verified_cache(video_id: str, *, require_provenance: bool) -> Optional[Dict[str, Any]]:
    """Return a complete cache only when its embedded lecture id is valid."""
    from utils.lecture_identity import validate_study_pack_identity

    json_path = OUTPUT_DIR / f"{video_id}.json"
    pdf_path = OUTPUT_DIR / f"{video_id}.pdf"
    if not json_path.exists() or not pdf_path.exists():
        return None
    try:
        with open(json_path, "r", encoding="utf-8") as handle:
            study_pack = json.load(handle)
        validate_study_pack_identity(
            study_pack, video_id, require_provenance=require_provenance
        )
        return study_pack
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("Ignoring unsafe cache for video_id=%s: %s", video_id, exc)
        return None

# Central config variables
from config import OUTPUT_DIR, BASE_DIR, CORS_ORIGINS
from services.transcript import get_transcript
from services.ai import generate_notes
from services import frames as frame_notes_service


def frame_notes_enabled() -> bool:
    """True only when the optional on-screen frame stage is switched on."""
    return frame_notes_service.frames_enabled()


def frame_image_resolver(url: str):
    """Inlines an on-screen frame so the rendered PDF is self-contained."""
    return frame_notes_service.image_resolver_for_pdf(url)
from services.pdf import generate_pdf
from services.task_repository import (
    initialize_database,
    create_task,
    update_task,
    get_task,
    log_stage_event,  # Phase 4 research instrumentation
    create_user,
    get_user_by_id,
    get_user_by_email,
    list_user_tasks,
    get_task_for_user,
    claim_unowned_tasks,
    get_user_dashboard_stats,
    record_learning_activity,
    get_user_learning_progress,
    get_cached_study_pack_title,
    resolve_task_title,
)
from services.auth_service import (
    hash_password,
    verify_password,
    validate_password_strength,
    create_access_token,
    get_current_user,
    ensure_demo_user,
)
from prompts.smart import PROMPT_VERSION  # Phase 4 research instrumentation

def is_valid_uuid(val: str) -> bool:
    """
    Validates if a string is a valid UUID format to prevent injection/path traversal attempts.
    """
    try:
        uuid.UUID(str(val))
        return True
    except ValueError:
        return False

# Startup lifecycle context manager (resolves DB table checks automatically)
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting up FastAPI application...")
    initialize_database()
    try:
        from services.auth_service import ensure_demo_user
        ensure_demo_user()
    except Exception as e:
        logger.warning(f"Failed ensuring demo user on startup: {e}")
    try:
        from services.task_repository import _get_connection
        with _get_connection() as conn:
            cursor = conn.execute("UPDATE tasks SET status='failed', error='Server restarted while task was processing' WHERE status='processing'")
            conn.commit()
            if cursor.rowcount > 0:
                logger.info(f"Reset {cursor.rowcount} interrupted processing tasks to failed status.")
    except Exception as e:
        logger.warning(f"Failed to reset interrupted tasks on startup: {e}")
    yield
    logger.info("Shutting down FastAPI application...")

app = FastAPI(
    title="Lecture Intelligence Platform API",
    description="Asynchronous API to convert YouTube videos to study notes",
    lifespan=lifespan
)

# CORS middleware configuration.
# allow_credentials must stay False while allow_origins is the "*" wildcard:
# the combination makes Starlette echo any caller's Origin back with
# Access-Control-Allow-Credentials: true. This API uses no cookies/auth, so the
# token-less frontend is unaffected. To use cookie auth later, replace "*" with
# an explicit origin allow-list and set allow_credentials=True.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

logger.info(f"Target PDF output directory: {OUTPUT_DIR}")

# Mount static frontend build at /app if present
from fastapi.staticfiles import StaticFiles
frontend_dist = (BASE_DIR.parent / "frontend" / "dist").resolve()
if frontend_dist.exists():
    logger.info(f"Mounting production frontend build from: {frontend_dist}")
    app.mount("/app", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")

# On-screen frames are served from disk so notes can embed the real picture.
# These are frames of a public YouTube video, never user documents, so a plain
# static mount (like /app above) is enough; paths are contained to FRAMES_DIR.
from services.frames import FRAMES_DIR as FRAMES_STATIC_DIR
FRAMES_STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/frames", StaticFiles(directory=str(FRAMES_STATIC_DIR)), name="frames")

class YouTubeRequest(BaseModel):
    url: str
    force_refresh: bool = False

class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str

class LoginRequest(BaseModel):
    email: str
    password: str

class ClaimLocalRequest(BaseModel):
    task_ids: List[str]

class LearningActivityRequest(BaseModel):
    activity_type: str
    task_id: Optional[str] = None
    score: Optional[float] = None
    correct_count: Optional[int] = None
    total_count: Optional[int] = None
    metadata: Optional[Dict[str, Any]] = None


def repair_study_pack_timestamps(
    study_pack: Dict[str, Any],
    video_id: str,
    transcript_fetcher=None,
    topic_aligner=None,
) -> Dict[str, Any]:
    """Upgrades old study packs using real caption boundaries.

    Existing notes and study tools are preserved. Caption data is fetched only
    when the cached pack predates transcript segment storage.
    """
    from utils.study_pack import (
        apply_topic_timestamp_alignment,
        enrich_study_pack_metadata,
        rebuild_study_pack_content_map,
    )
    from utils.timestamps import normalize_transcript_segments
    from utils.lecture_identity import validate_study_pack_identity

    # Never attach transcript B to notes A during metadata/timestamp repair.
    validate_study_pack_identity(study_pack, video_id)

    duration = float(study_pack.get("video_duration") or 0)
    segments = normalize_transcript_segments(
        study_pack.get("transcript_segments") or [],
        duration or None,
    )

    if not segments:
        fetcher = transcript_fetcher or get_transcript
        transcript_result = fetcher(f"https://www.youtube.com/watch?v={video_id}")
        fetched_video_id = transcript_result[2] if len(transcript_result) >= 3 else None
        if fetched_video_id != video_id:
            raise ValueError(
                f"Transcript fetch returned video {fetched_video_id!r}; expected {video_id!r}."
            )
        fetched_duration = float(transcript_result[3] or 0) if len(transcript_result) >= 4 else 0.0
        source_metadata = transcript_result[4] if len(transcript_result) >= 5 and isinstance(transcript_result[4], dict) else {}
        fetched_segments = transcript_result[5] if len(transcript_result) >= 6 and isinstance(transcript_result[5], list) else []
        if fetched_duration > 0:
            study_pack["video_duration"] = fetched_duration
            study_pack["video_duration_formatted"] = (
                f"{int(fetched_duration) // 3600}:"
                f"{(int(fetched_duration) % 3600) // 60:02d}:"
                f"{int(fetched_duration) % 60:02d}"
                if fetched_duration >= 3600
                else f"{int(fetched_duration) // 60:02d}:{int(fetched_duration) % 60:02d}"
            )
        study_pack = enrich_study_pack_metadata(study_pack, source_metadata)
        duration = float(study_pack.get("video_duration") or 0)
        segments = normalize_transcript_segments(fetched_segments, duration or None)
        study_pack["transcript_segments"] = segments

    if not segments:
        return study_pack

    study_pack = rebuild_study_pack_content_map(study_pack)
    topics = study_pack.get("topics") if isinstance(study_pack.get("topics"), list) else []
    def comparable_label(value: Any) -> str:
        return re.sub(r"^[^A-Za-z0-9]+", "", str(value or "")).strip().lower()

    timed_labels = {
        comparable_label(item.get("label"))
        for item in study_pack.get("content_map") or []
        if isinstance(item, dict) and item.get("start_seconds") is not None
    }
    unmatched = []
    for index, topic in enumerate(topics):
        title = str(topic.get("title") or "").strip()
        if title and comparable_label(title) not in timed_labels:
            unmatched.append({
                "topic_index": index,
                "title": title,
                "key_points": topic.get("key_points") or [],
            })

    # A semantic pass is needed only for captions whose wording/language does
    # not lexically match the already-generated English study notes. Packs whose
    # times came from model-copied cue markers are never re-aligned: an
    # ungrounded topic stays untimed instead of being given a plausible guess.
    cue_grounded = study_pack.get("timestamp_mode") == "generation_cue"
    if unmatched and not cue_grounded and study_pack.get("timestamp_alignment_version") != 1:
        if topic_aligner is None:
            from services.ai import align_topics_to_transcript
            topic_aligner = align_topics_to_transcript
        alignments = topic_aligner(unmatched, segments)
        study_pack = apply_topic_timestamp_alignment(study_pack, alignments)
        study_pack["timestamp_alignment_version"] = 1

    study_pack["timestamp_backfill_version"] = 1
    return study_pack

def process_youtube_video(task_id: str, url: str, force_refresh: bool = False, user_id: Optional[str] = None):
    """
    Worker pipeline executed inside a background thread pool.
    Guarantees task reaches terminal state and exposes step-by-step progress.
    Preserves task ownership by user_id.
    """
    logger.info(f"Starting background processing for task: {task_id} (force_refresh={force_refresh}, user_id={user_id})")
    try:
        try:
            update_task(task_id, status="processing", message="Initializing task processing...", user_id=user_id)
        except Exception as db_err:
            logger.error(f"Failed to set task {task_id} to processing: {db_err}")
            return  # Exit early since state cannot be tracked

        # 1. Extract video ID to check local file caches
        from services.transcript import extract_video_id
        try:
            video_id = extract_video_id(url)
        except ValueError as ve:
            logger.warning(f"Validation failure for task {task_id}: {ve}")
            update_task(task_id, status="failed", error=str(ve), message="Invalid YouTube URL.", user_id=user_id)
            return

        task_record = get_task(task_id)
        recorded_video_id = task_record.get("video_id") if task_record else None
        if recorded_video_id and recorded_video_id != video_id:
            raise ValueError(
                f"Task identity mismatch: task has {recorded_video_id!r}, URL has {video_id!r}."
            )

        cached_pdf_path = OUTPUT_DIR / f"{video_id}.pdf"
        
        # Check Caching Block
        cached_pack = _load_verified_cache(video_id, require_provenance=True)
        if not force_refresh and cached_pack is not None:
            logger.info(f"Cache Hit! Serving cached PDF: {video_id}.pdf")
            update_task(
                task_id,
                status="completed",
                message="PDF found in cache! Ready for download.",
                video_id=video_id,
                pdf_path=str(cached_pdf_path),
                title=cached_pack.get("title"),
                user_id=user_id,
            )
            return

        # 2. Cache Miss -> Execute main pipeline
        steps = 4 if frame_notes_enabled() else 3
        logger.info(f"Cache Miss. Fetching video transcript: {video_id}")
        update_task(task_id, status="processing", message=f"Fetching video transcript (Step 1/{steps})...", user_id=user_id)
        log_stage_event(task_id, "transcript_fetch", "start")  # Phase 4 instrumentation
        transcript_res = get_transcript(url)
        log_stage_event(task_id, "transcript_fetch", "end")  # Phase 4 instrumentation
        video_metadata = {}
        transcript_segments = []
        if len(transcript_res) >= 4:
            transcript_text, target_pages, transcript_video_id, video_duration = transcript_res[:4]
            if len(transcript_res) >= 5 and isinstance(transcript_res[4], dict):
                video_metadata = transcript_res[4]
            if len(transcript_res) >= 6 and isinstance(transcript_res[5], list):
                transcript_segments = transcript_res[5]
        else:
            transcript_text, target_pages, transcript_video_id = transcript_res[:3]
            video_duration = 0.0
        if transcript_video_id != video_id:
            raise ValueError(
                f"Transcript identity mismatch: got {transcript_video_id!r}, expected {video_id!r}."
            )

        # Phase 4 instrumentation: record transcript size now, independent of
        # whether the AI/PDF stages below succeed or fail.
        update_task(
            task_id,
            status="processing",
            transcript_char_count=len(transcript_text) if transcript_text else 0,
            user_id=user_id,
        )

        logger.info(f"Generating AI study notes for video: {video_id} (Duration: {video_duration:.0f}s)")
        update_task(task_id, status="processing", message=f"Generating study notes with AI (Step 2/{steps})...", user_id=user_id)
        log_stage_event(task_id, "ai_generation", "start")  # Phase 4 instrumentation
        generation_metadata: dict = {}  # Phase 4 instrumentation
        notes = generate_notes(transcript_text, target_pages, metadata=generation_metadata)
        log_stage_event(task_id, "ai_generation", "end")  # Phase 4 instrumentation
        # A degraded (non-AI) pack is still delivered, but it is never allowed to
        # look like a normal one: the flag is persisted on the task and returned
        # by every endpoint that exposes this lecture.
        degraded = bool(generation_metadata.get("degraded"))
        if degraded:
            logger.warning(
                "Task %s completed with DEGRADED notes (%s).",
                task_id,
                generation_metadata.get("degraded_reason"),
            )
        update_task(
            task_id,
            status="processing",
            generation_method=generation_metadata.get("generation_method"),
            model_name_used=generation_metadata.get("model_name_used"),
            prompt_version=generation_metadata.get("prompt_version") or PROMPT_VERSION,
            user_id=user_id,
        )

        # Optional on-screen stage: real frames of what the lecturer showed.
        # It only ever adds to the notes, and a failure here must not fail the
        # lecture, so every error is logged and the text-only notes are kept.
        frame_placements: List[Dict[str, Any]] = []
        if frame_notes_enabled():
            update_task(
                task_id,
                status="processing",
                message=f"Reading on-screen slides and diagrams (Step 3/{steps})...",
                user_id=user_id,
            )
            log_stage_event(task_id, "frames", "start")
            try:
                frame_records = frame_notes_service.prepare(video_id, video_duration)
                notes, frame_placements = frame_notes_service.insert_into_notes(
                    notes, frame_records, video_id
                )
                if frame_placements:
                    logger.info(
                        "Attached %s on-screen diagram(s) to %s.",
                        len(frame_placements),
                        video_id,
                    )
            except Exception as frame_error:  # noqa: BLE001 - never fail the lecture
                logger.warning("On-screen frame stage skipped for %s: %s", video_id, frame_error)
            log_stage_event(task_id, "frames", "end")

        # Save structured study pack JSON alongside PDF
        log_stage_event(task_id, "transformation", "start")  # Phase 4 instrumentation
        lecture_title = None
        try:
            from utils.lecture_diagram import extract_diagram_spec
            from utils.study_pack import parse_notes_to_study_pack, resnap_note_cues
            from utils.lecture_identity import (
                stamp_study_pack_identity,
                validate_study_pack_identity,
            )
            extracted = extract_diagram_spec(notes)
            notes = extracted["notes_md"]
            notes = resnap_note_cues(notes, transcript_segments)
            study_pack = parse_notes_to_study_pack(
                notes,
                video_id,
                duration=video_duration,
                transcript_text=transcript_text,
                transcript_segments=transcript_segments,
                metadata=video_metadata,
                # Times must come from the cue markers the model copied out of the
                # transcript, never from keyword matching against topic titles.
                strict_timestamps=True,
            )
            if extracted.get("spec"):
                study_pack["lecture_diagram"] = extracted["spec"]
            # Which writer produced these notes, and what the grounding check
            # found: a written point that the lecture does not support is logged
            # as a defect, not left to be discovered by a student.
            study_pack["notes_mode"] = generation_metadata.get("notes_mode")
            study_pack["prompt_version"] = generation_metadata.get("prompt_version")
            grounding = generation_metadata.get("grounding_audit") or {}
            if grounding:
                study_pack["grounding_audit"] = grounding
                if not grounding.get("ok", True):
                    logger.error(
                        "Task %s GROUNDING DEFECTS: %s point(s) claim something the lecture does not say.",
                        task_id,
                        grounding.get("defect_count"),
                    )
                    for defect in (grounding.get("defects") or [])[:10]:
                        logger.error(
                            "  [%s] at %s: %s | %s",
                            defect.get("kind"),
                            defect.get("cue") or "no cue",
                            defect.get("detail"),
                            defect.get("text", "")[:120],
                        )
            study_pack = stamp_study_pack_identity(
                study_pack,
                video_id,
                transcript_text,
                generation_task_id=task_id,
            )
            study_pack = repair_study_pack_timestamps(study_pack, video_id)
            validate_study_pack_identity(study_pack, video_id, require_provenance=True)
            lecture_title = study_pack.get("title")
            if frame_placements:
                study_pack["frames"] = frame_placements
            audit = study_pack.get("timestamp_audit") or {}
            if audit.get("ungrounded_topics") or audit.get("points_without_cue"):
                logger.warning(
                    "Task %s timestamp defects: %s ungrounded topic(s) %s, %s/%s bullet(s) without a cue.",
                    task_id,
                    len(audit.get("ungrounded_topics") or []),
                    audit.get("ungrounded_topics"),
                    audit.get("points_without_cue"),
                    audit.get("points_total"),
                )
            cached_json_path = OUTPUT_DIR / f"{video_id}.json"
            logger.info(
                "Prepared Study Pack task_id=%s video_id=%s transcript_sha256=%s",
                task_id,
                video_id,
                study_pack["lecture_identity"]["transcript_sha256"],
            )
        except Exception as json_err:
            raise ValueError(f"Study Pack identity/transformation failed: {json_err}") from json_err
        log_stage_event(task_id, "transformation", "end")  # Phase 4 instrumentation

        logger.info(f"Rendering HTML notes to PDF file: {cached_pdf_path}")
        update_task(task_id, status="processing", message=f"Rendering PDF document (Step {steps}/{steps})...", user_id=user_id)
        log_stage_event(task_id, "pdf_render", "start")  # Phase 4 instrumentation
        temporary_pdf = cached_pdf_path.with_name(f".{cached_pdf_path.name}.{task_id}.tmp")
        with _video_lock(video_id):
            try:
                if frame_placements:
                    generate_pdf(
                        study_pack.get("notes_markdown") or notes,
                        str(temporary_pdf),
                        image_resolver=frame_image_resolver,
                        study_pack=study_pack,
                    )
                else:
                    generate_pdf(
                        study_pack.get("notes_markdown") or notes,
                        str(temporary_pdf),
                        study_pack=study_pack,
                    )
                _atomic_write_json(cached_json_path, study_pack, task_id)
                os.replace(temporary_pdf, cached_pdf_path)
            finally:
                if temporary_pdf.exists():
                    temporary_pdf.unlink()
        log_stage_event(task_id, "pdf_render", "end")  # Phase 4 instrumentation

        update_task(
            task_id,
            status="completed",
            message=(
                "Notes generated without AI (degraded transcript extract). Regenerate this lecture before studying."
                if degraded
                else "Study notes PDF successfully generated!"
            ),
            video_id=video_id,
            pdf_path=str(cached_pdf_path),
            title=lecture_title,
            user_id=user_id,
        )
        logger.info(f"Task {task_id} successfully completed.")

    except ValueError as ve:
        logger.warning(f"Business logic validation failure for task {task_id}: {ve}")
        try:
            update_task(task_id, status="failed", error=str(ve), message="Task processing failed.", user_id=user_id)
        except Exception as e:
            logger.error(f"Double fault: failed updating state to failed: {e}")
    except Exception as e:
        logger.error(f"Unexpected execution exception on task {task_id}: {e}", exc_info=True)
        try:
            update_task(task_id, status="failed", error=f"Task execution failed: {type(e).__name__}: {str(e)}", message="Task execution error.", user_id=user_id)
        except Exception as db_ex:
            logger.error(f"Double fault: failed updating state to failed: {db_ex}")

@app.get("/")
def home():
    return {"message": "Lecture Intelligence Platform API Running 🚀"}


# --------------------------------------------------------------------------
# Authentication Endpoints (Phase 2)
# --------------------------------------------------------------------------

@app.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register_user(request: RegisterRequest):
    """
    Registers a new user account and returns an access token with safe profile.
    """
    name = request.name.strip()
    email = request.email.strip().lower()
    password = request.password

    if not name or len(name) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Name must be at least 2 characters long."
        )
    
    if not email or "@" not in email or "." not in email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid email address is required."
        )

    try:
        validate_password_strength(password)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))

    existing = get_user_by_email(email)
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists."
        )

    p_hash, salt = hash_password(password)
    try:
        user = create_user(email=email, name=name, password_hash=p_hash, salt=salt)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ve))

    token = create_access_token(user["id"], user["email"], user["name"])
    return {
        "token": token,
        "token_type": "bearer",
        "user": user,
    }


@app.post("/auth/login")
def login_user(request: LoginRequest):
    """
    Authenticates user credentials and returns an access token with safe profile.
    """
    email = request.email.strip().lower()
    password = request.password

    if not email or not password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = get_user_by_email(email, include_secrets=True)
    if not user or not verify_password(password, user.get("password_hash", ""), user.get("salt", "")):
        logger.warning(f"Login failed for email '{email}'.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    safe_user = {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "created_at": user["created_at"],
        "updated_at": user.get("updated_at"),
    }
    token = create_access_token(user["id"], user["email"], user["name"])
    return {
        "token": token,
        "token_type": "bearer",
        "user": safe_user,
    }


@app.get("/auth/me")
def get_current_user_profile(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns the currently authenticated user's safe profile.
    """
    return {"user": current_user}


@app.post("/auth/logout")
def logout_user(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Stateless JWT logout acknowledgment. Client removes local token.
    """
    return {"message": "Logged out successfully."}


# --------------------------------------------------------------------------
# Lecture History & Tenant Data Management (Phase 2)
# --------------------------------------------------------------------------

@app.get("/lectures")
def list_user_lectures(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns completed, playable study packs owned by the authenticated user.
    Strictly isolated: does not return tasks belonging to other users.
    """
    from services.task_repository import deduplicate_lecture_tasks
    tasks = deduplicate_lecture_tasks(list_user_tasks(current_user["id"], limit=200))
    lectures = []
    for t in tasks:
        # The library is a collection of generated Study Packs, not a task
        # history screen. Failed/pending jobs and malformed legacy/test rows
        # have no usable lecture content and must never become library cards.
        if t.get("status") != "completed":
            continue
        vid = t.get("video_id")
        if not vid or not (OUTPUT_DIR / f"{vid}.json").exists():
            continue
        # Upgrade old fixed-size flashcard decks when the owner opens their
        # library.  This is intentionally local to the user's own completed
        # packs and makes the variable, topic-based decks available without
        # requiring every lecture to be reprocessed from YouTube.
        cached_json_path = OUTPUT_DIR / f"{vid}.json"
        try:
            with open(cached_json_path, "r", encoding="utf-8") as cached_file:
                study_pack = json.load(cached_file)
            before_snapshot = json.dumps(study_pack, sort_keys=True, ensure_ascii=False)
            from utils.study_pack import (
                ensure_study_pack_flashcards,
                sanitize_study_pack_display_content,
            )
            study_pack = ensure_study_pack_flashcards(study_pack)
            study_pack = sanitize_study_pack_display_content(study_pack)
            if json.dumps(study_pack, sort_keys=True, ensure_ascii=False) != before_snapshot:
                _atomic_write_json(cached_json_path, study_pack, t["task_id"])
        except Exception as exc:
            # A single legacy cache should never hide the remaining library.
            logger.warning("Flashcard upgrade skipped for %s: %s", vid, exc)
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
            "degraded": is_degraded_task(t),
            "resources": ["notes", "quiz", "flashcards", "revision", "interview"]
        })

    return {"lectures": lectures, "count": len(lectures)}


@app.post("/lectures/claim-local")
def claim_local_lectures(
    request: ClaimLocalRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Associates unowned tasks (user_id IS NULL) with the authenticated user.
    Enforces that already-owned tasks cannot be stolen or overwritten.
    """
    valid_task_ids = [tid for tid in request.task_ids if is_valid_uuid(tid)]
    if not valid_task_ids:
        return {"claimed_count": 0, "claimed_task_ids": []}

    claimed = claim_unowned_tasks(valid_task_ids, current_user["id"])
    logger.info(f"User {current_user['id']} claimed {len(claimed)} tasks out of {len(valid_task_ids)} submitted.")
    return {
        "claimed_count": len(claimed),
        "claimed_task_ids": claimed,
    }


@app.get("/dashboard/stats")
def get_dashboard_statistics(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns the authenticated user's dashboard statistics:
    - total_lectures: count of successfully completed lectures
    - total_study_tools: sum of verified study tool categories across completed lectures
    - last_activity: timestamp of the user's latest completed lecture (or None)
    - recent_lectures: up to 5 most recent completed lectures
    Strictly isolated to current_user.
    """
    return get_user_dashboard_stats(current_user["id"])


# --------------------------------------------------------------------------
# Real User Learning Progress & Activity (Phase 7)
# --------------------------------------------------------------------------

@app.post("/learning/activity", status_code=201)
def track_learning_activity(
    request: LearningActivityRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Records an authenticated user's learning interaction (e.g. quiz attempt, flashcard review).
    User identity is strictly derived from the verified JWT.
    """
    if request.task_id and not is_valid_uuid(request.task_id):
        raise HTTPException(status_code=400, detail="Invalid task_id format. Must be a valid UUID.")

    # Activity may only reference one of the caller's own lectures.
    if request.task_id and not get_task_for_user(request.task_id, current_user["id"]):
        raise HTTPException(status_code=404, detail="Task not found.")

    try:
        activity = record_learning_activity(
            user_id=current_user["id"],
            activity_type=request.activity_type,
            task_id=request.task_id,
            score=request.score,
            correct_count=request.correct_count,
            total_count=request.total_count,
            metadata=request.metadata,
        )
        return {"activity": activity}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Error recording learning activity: {e}")
        raise HTTPException(status_code=500, detail="Failed to record learning activity.")


@app.get("/learning/progress")
def get_learning_progress(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns the authenticated user's verified learning progress and study metrics:
    - quiz: { attempts, questions_answered, correct_answers, accuracy, average_score }
    - flashcards: { reviewed, mastered }
    - activity: { total_activities, active_days, current_streak, last_active }
    Strictly isolated to current_user.
    """
    try:
        return get_user_learning_progress(current_user["id"])
    except Exception as e:
        logger.error(f"Error fetching learning progress: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch learning progress.")


# --------------------------------------------------------------------------
# Task Processing & Retrieval Endpoints (Protected with get_current_user)
# --------------------------------------------------------------------------

@app.post("/youtube", status_code=202)
def start_notes_generation(
    request: YouTubeRequest,
    background_tasks: BackgroundTasks,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Endpoint that accepts YouTube URL requests and initializes background execution.
    Returns task tracker ID immediately to prevent request timeouts.
    Requires authentication; task is associated with current_user.
    """
    task_id = str(uuid.uuid4())
    logger.info(f"Received request for URL: {request.url} from user {current_user['id']}. Created task: {task_id}")

    from services.transcript import extract_video_id
    try:
        video_id = extract_video_id(request.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Reopening an already-generated video must not create another library
    # card. Reuse the owner's completed task while its verified cache exists.
    if not request.force_refresh:
        from services.task_repository import get_latest_completed_task_for_user_video
        existing_task = get_latest_completed_task_for_user_video(current_user["id"], video_id)
        cached_pack = _load_verified_cache(video_id, require_provenance=True)
        if existing_task and cached_pack is not None:
            logger.info(
                "Reusing completed task %s for user %s video %s",
                existing_task["task_id"], current_user["id"], video_id,
            )
            return {
                "task_id": existing_task["task_id"],
                "status": "completed",
                "message": "This lecture is already in your library.",
                "status_url": f"/tasks/{existing_task['task_id']}",
            }

    try:
        create_task(
            task_id,
            status="pending",
            url=request.url,
            user_id=current_user["id"],
            video_id=video_id,
        )
    except Exception as e:
        logger.error(f"Failed to create task entry in database: {e}")
        raise HTTPException(status_code=500, detail="Database write failure.")

    # Synchronous cache check pre-flight optimization
    try:
        cached_pdf_path = OUTPUT_DIR / f"{video_id}.pdf"
        
        cached_pack = _load_verified_cache(video_id, require_provenance=True)
        if not request.force_refresh and cached_pack is not None:
            logger.info(f"Sync Cache Hit! Video {video_id} already cached. Completing task immediately.")
            update_task(
                task_id,
                status="completed",
                message="PDF found in cache! Ready for download.",
                video_id=video_id,
                pdf_path=str(cached_pdf_path),
                title=cached_pack.get("title"),
                user_id=current_user["id"],
            )
            return {
                "task_id": task_id,
                "status": "completed",
                "message": "PDF found in cache! Ready for download.",
                "status_url": f"/tasks/{task_id}"
            }
    except Exception as ce:
        # Ignore check exceptions (malformed URLs will be validated in background worker)
        logger.debug(f"Pre-flight cache check skipped: {ce}")

    # Launch background worker in a detached daemon thread so POST /youtube returns instantly (2ms)
    # without tying execution to Starlette/AnyIO request lifecycle
    import threading
    thread = threading.Thread(
        target=process_youtube_video,
        args=(task_id, request.url, request.force_refresh, current_user["id"]),
        daemon=True
    )
    thread.start()
    
    return {
        "task_id": task_id,
        "status": "pending",
        "message": "Task queued for processing...",
        "status_url": f"/tasks/{task_id}"
    }

@app.get("/tasks/{task_id}")
def get_task_status(
    task_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Status polling endpoint checking SQLite database records.
    Verifies that the requested task belongs to the authenticated user.
    """
    if not is_valid_uuid(task_id):
        logger.warning(f"Status check rejected: Invalid UUID format '{task_id}'")
        raise HTTPException(status_code=400, detail="Invalid task ID format. Must be a valid UUID.")

    logger.info(f"Fetching status details for task: {task_id} by user {current_user['id']}")
    try:
        task = get_task_for_user(task_id, current_user["id"])
    except Exception as e:
        logger.error(f"Error querying task status for {task_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch task status.")

    if not task:
        logger.warning(f"Task {task_id} not found or not owned by user {current_user['id']}.")
        raise HTTPException(status_code=404, detail="Task not found.")
    
    response = {
        "task_id": task_id,
        "video_id": task.get("video_id"),
        "status": task["status"],
        "message": task.get("message"),
        "degraded": is_degraded_task(task),
    }
    if response["degraded"]:
        response["warning"] = DEGRADED_LECTURE_NOTICE
    if task["status"] == "completed":
        response["download_url"] = f"/download/{task_id}"
    elif task["status"] == "failed":
        response["error"] = task.get("error")
        
    return response

@app.get("/download/{task_id}")
def download_pdf(
    task_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Downloads the completed PDF notes.
    Verifies task ownership before accessing file storage.
    """
    if not is_valid_uuid(task_id):
        logger.warning(f"Download request rejected: Invalid UUID format '{task_id}'")
        raise HTTPException(status_code=400, detail="Invalid task ID format. Must be a valid UUID.")

    logger.info(f"File download request for task: {task_id} by user {current_user['id']}")
    try:
        task = get_task_for_user(task_id, current_user["id"])
    except Exception as e:
        logger.error(f"Error querying task file path for {task_id}: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch download details.")

    if not task:
        logger.warning(f"Download task {task_id} not found or not owned by user {current_user['id']}.")
        raise HTTPException(status_code=404, detail="Task not found.")
        
    if task["status"] != "completed":
        logger.warning(f"Download requested for non-completed task {task_id}. Status: {task['status']}")
        raise HTTPException(status_code=400, detail="PDF is not ready or task failed.")
    
    pdf_path = task.get("pdf_path")
    if not pdf_path or not os.path.exists(pdf_path):
        logger.error(f"Target PDF file missing from filesystem: {pdf_path}")
        raise HTTPException(status_code=404, detail="PDF output file is missing on storage.")

    video_id = task.get("video_id")
    cached_pack = _load_verified_cache(video_id, require_provenance=False) if video_id else None
    unverified_offline_pack = (
        task.get("generation_method") == "offline_fallback"
        and cached_pack is not None
        and not cached_pack.get("lecture_identity")
    )
    if not video_id or cached_pack is None or unverified_offline_pack:
        logger.error("Blocked PDF with missing/mismatched Study Pack task_id=%s", task_id)
        raise HTTPException(
            status_code=409,
            detail="This PDF failed lecture identity validation. Regenerate the lecture before downloading.",
        )
        
    return FileResponse(
        path=pdf_path,
        filename="study_notes.pdf",
        media_type="application/pdf"
    )

@app.get("/tasks/{task_id}/content")
def get_task_content(
    task_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Returns the complete structured Study Pack JSON (notes, topics, quiz, flashcards, revision plan, interview questions).
    Verifies task ownership before returning study pack content.
    """
    if not is_valid_uuid(task_id):
        logger.warning(f"Content request rejected: Invalid UUID format '{task_id}'")
        raise HTTPException(status_code=400, detail="Invalid task ID format. Must be a valid UUID.")

    task = get_task_for_user(task_id, current_user["id"])
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
        
    if task["status"] != "completed":
        raise HTTPException(status_code=400, detail="Study pack is not ready or task failed.")

    video_id = task.get("video_id")
    if not video_id:
        raise HTTPException(status_code=404, detail="Video ID missing for task.")

    cached_json_path = OUTPUT_DIR / f"{video_id}.json"

    if not cached_json_path.exists():
        # A PDF is not a structured cache and cannot establish lecture
        # identity. Never fabricate generic JSON for a completed task.
        raise HTTPException(status_code=404, detail="Study pack data file missing on storage.")

    with open(cached_json_path, "r", encoding="utf-8") as f:
        study_pack = json.load(f)

    from utils.lecture_identity import LectureIdentityMismatch, validate_study_pack_identity
    try:
        validate_study_pack_identity(study_pack, video_id)
        # Legacy offline fallback packs used canned keyword templates and cannot
        # be proven to belong semantically to their source transcript.
        if task.get("generation_method") == "offline_fallback" and not study_pack.get("lecture_identity"):
            raise LectureIdentityMismatch(
                "Legacy offline-generated Study Pack has no verified transcript provenance."
            )
    except LectureIdentityMismatch as exc:
        logger.error(
            "Blocked Study Pack mismatch task_id=%s video_id=%s: %s",
            task_id,
            video_id,
            exc,
        )
        raise HTTPException(
            status_code=409,
            detail="This stored Study Pack failed lecture identity validation. Regenerate this lecture with Force fresh AI regeneration.",
        ) from exc

    # Older cached packs predate lecture metadata. Backfill once, then persist it
    # so subsequent opens remain fast and do not repeat the public metadata call.
    from utils.study_pack import (
        enrich_study_pack_content_map,
        enrich_study_pack_metadata,
        ensure_study_pack_flashcards,
        sanitize_study_pack_display_content,
    )
    source_metadata = {}
    from services.task_repository import is_generic_lecture_title
    if not study_pack.get("channel") or is_generic_lecture_title(study_pack.get("title")):
        from services.transcript import get_video_metadata
        source_metadata = get_video_metadata(video_id)
    before_snapshot = json.dumps(study_pack, sort_keys=True, ensure_ascii=False)
    study_pack = enrich_study_pack_metadata(study_pack, source_metadata)
    study_pack = ensure_study_pack_flashcards(study_pack)
    study_pack = sanitize_study_pack_display_content(study_pack)
    try:
        study_pack = repair_study_pack_timestamps(study_pack, video_id)
    except Exception as exc:
        # Keep the study pack usable when YouTube temporarily blocks captions.
        # The absence of a success marker makes a later open retry the repair.
        logger.warning("Timestamp backfill failed for %s: %s", video_id, exc)
        study_pack = enrich_study_pack_content_map(study_pack)
    after_snapshot = json.dumps(study_pack, sort_keys=True, ensure_ascii=False)
    if after_snapshot != before_snapshot:
        _atomic_write_json(cached_json_path, study_pack, task_id)

    # The response identity lets clients reject stale responses for another task.
    study_pack["task_id"] = task_id
    if is_degraded_task(task):
        study_pack["degraded"] = True
        study_pack["degraded_notice"] = DEGRADED_LECTURE_NOTICE
    else:
        study_pack["degraded"] = False
    return study_pack
