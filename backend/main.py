import os
import sys
import uuid
import re
import logging
import json
import threading
from pathlib import Path
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Any, Optional
from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends, Request, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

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
from config import (
    RATE_LIMIT_ENABLED,
    AUTH_RATE_LIMIT,
    YOUTUBE_RATE_LIMIT,
    MAX_CONCURRENT_LECTURES,
    MAX_IN_FLIGHT_PER_USER,
    PASSWORD_RESET_TOKEN_MINUTES,
    EMAIL_VERIFICATION_TOKEN_HOURS,
    TRANSCRIPT_BACKFILL_ENABLED,
)
from services import email_service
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
    count_tasks_for_video,
    create_password_reset_token,
    get_password_reset_token,
    mark_password_reset_token_used,
    create_email_verification_token,
    get_email_verification_token,
    mark_email_verification_token_used,
    update_user_password,
    set_user_email_verified,
    is_user_email_verified,
    delete_user_account,
    purge_expired_account_tokens,
)
from services.auth_service import (
    hash_password,
    verify_password,
    validate_password_strength,
    create_access_token,
    get_current_user,
    ensure_demo_user,
    decode_access_token,
    generate_account_token,
    hash_account_token,
    account_token_expiry,
    is_expired,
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
        purge_expired_account_tokens()
    except Exception as e:
        logger.warning(f"Failed to purge expired account tokens on startup: {e}")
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
    # Queued lectures are not started after shutdown; running ones finish or die
    # with the process. Their tasks are reset to failed on the next startup.
    _lecture_executor.shutdown(wait=False, cancel_futures=True)

app = FastAPI(
    title="Lecture Intelligence Platform API",
    description="Asynchronous API to convert YouTube videos to study notes",
    lifespan=lifespan
)


# --------------------------------------------------------------------------
# Abuse protection
#
# Credential endpoints are limited per client IP; starting a lecture is limited
# per authenticated user. Both return a JSON 429 with a Retry-After header.
# `RATE_LIMIT_ENABLED=false` turns the limiter off (the test suite does this so
# the tests are not flaky and stay independent of the wall clock).
# --------------------------------------------------------------------------
def _retry_after_seconds(detail: str) -> int:
    lowered = str(detail).lower()
    if "day" in lowered:
        return 86400
    if "hour" in lowered:
        return 3600
    if "second" in lowered:
        return 10
    return 60


def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """One clear 429 body for every limited endpoint."""
    detail = getattr(exc, "detail", "") or "rate limit exceeded"
    retry_after = _retry_after_seconds(detail)
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={
            "detail": f"Too many requests ({detail}). Please wait before trying again.",
            "retry_after_seconds": retry_after,
        },
        headers={"Retry-After": str(retry_after)},
    )


def user_or_ip_key(request: Request) -> str:
    """Rate-limit key: the authenticated user when a valid JWT is present, else the IP."""
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        try:
            payload = decode_access_token(token)
            user_id = payload.get("sub")
            if user_id:
                return f"user:{user_id}"
        except HTTPException:
            pass
    return f"ip:{get_remote_address(request)}"


# headers_enabled stays False: it makes slowapi write X-RateLimit-* headers onto
# a Response object the endpoint must accept and return, and every endpoint here
# returns a plain dict. The 429 body and its Retry-After header still carry
# everything a client needs.
limiter = Limiter(
    key_func=get_remote_address,
    enabled=RATE_LIMIT_ENABLED,
    headers_enabled=False,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)

# Lectures run on a bounded pool: at most MAX_CONCURRENT_LECTURES at a time
# across the whole server, so a small host cannot be OOM'd by a queue of
# lecture jobs. Extra requests wait in the pool's queue, not in memory-heavy
# parallel workers.
_lecture_executor = ThreadPoolExecutor(
    max_workers=MAX_CONCURRENT_LECTURES,
    thread_name_prefix="lecture-worker",
)

# Per-user in-flight accounting. A lecture slot is reserved before the job is
# queued and released when the job finishes, so one account can never have more
# than MAX_IN_FLIGHT_PER_USER lectures queued or running. Counted in memory on
# purpose: a task row left "pending" by a crash must not block the account
# forever after a restart.
_inflight_lock = threading.Lock()
_inflight_by_user: Dict[str, int] = {}


def _inflight_count(user_id: str) -> int:
    with _inflight_lock:
        return _inflight_by_user.get(user_id, 0)


def _reserve_lecture_slot(user_id: str) -> bool:
    """Claim one in-flight slot for a user. False when the cap is reached."""
    with _inflight_lock:
        current = _inflight_by_user.get(user_id, 0)
        if current >= MAX_IN_FLIGHT_PER_USER:
            return False
        _inflight_by_user[user_id] = current + 1
        return True


def _release_lecture_slot(user_id: str) -> None:
    with _inflight_lock:
        remaining = _inflight_by_user.get(user_id, 0) - 1
        if remaining > 0:
            _inflight_by_user[user_id] = remaining
        else:
            _inflight_by_user.pop(user_id, None)


def _too_many_lectures_in_flight() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=(
            "You already have a lecture processing. Wait for it to finish "
            "before starting another."
        ),
        headers={"Retry-After": "60"},
    )


def _run_lecture_job(worker, task_id: str, url: str, force_refresh: bool, user_id: str) -> None:
    """Runs one lecture on the pool thread and always frees the user's slot.

    `worker` is passed in rather than looked up when the thread starts, so the
    exact pipeline captured when the job was queued is the one that runs.
    """
    try:
        worker(task_id, url, force_refresh, user_id)
    finally:
        _release_lecture_slot(user_id)

# CORS middleware configuration.
# The default is an explicit list of local development origins, never the "*"
# wildcard: a wildcard lets any website call this API from a visitor's browser.
# Deployments set CORS_ORIGINS to their real frontend origin(s).
# allow_credentials stays False because the API authenticates with a Bearer
# token rather than cookies.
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


class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class VerifyEmailRequest(BaseModel):
    token: str


class DeleteAccountRequest(BaseModel):
    password: str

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


@app.get("/health")
def health_check():
    """
    Liveness + readiness probe. Confirms the process is up and SQLite answers
    a query, which is what every other endpoint depends on.
    """
    try:
        from services.task_repository import _get_connection
        with _get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
    except Exception as exc:  # noqa: BLE001 - any DB failure means "not ready"
        logger.error("Health check failed: database ping error: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "degraded", "database": "unavailable"},
        )
    return {"status": "ok", "database": "ok"}


# --------------------------------------------------------------------------
# Account helpers (safe profile shape, verification mail)
# --------------------------------------------------------------------------

def _public_user(user: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The only user fields the API ever returns."""
    if not user:
        return None
    return {
        "id": user.get("id"),
        "name": user.get("name"),
        "email": user.get("email"),
        "created_at": user.get("created_at"),
        "updated_at": user.get("updated_at"),
        "email_verified": is_user_email_verified(user),
    }


def _issue_verification_email(user: Dict[str, Any]) -> bool:
    """
    Creates a single-use verification token and tries to mail the link.
    A mail failure is logged, never raised: registration must still succeed
    because email verification is deliberately non-blocking.
    """
    try:
        token = generate_account_token()
        create_email_verification_token(
            user["id"],
            hash_account_token(token),
            account_token_expiry(EMAIL_VERIFICATION_TOKEN_HOURS * 60),
        )
        return email_service.send_verification_email(
            user["email"],
            user["name"],
            email_service.build_verify_url(token),
            EMAIL_VERIFICATION_TOKEN_HOURS,
        )
    except Exception as exc:  # noqa: BLE001 - mail/token problems are non-fatal
        logger.warning("Could not issue verification email for %s: %s", user.get("email"), exc)
        return False


def _remove_orphaned_lecture_files(video_ids: List[str]) -> int:
    """
    Deletes generated study-pack files for videos that no account references
    any more. A study pack is shared by video id, so a file is only removed
    once no remaining task row points at it.
    """
    import shutil
    removed = 0
    for video_id in video_ids:
        try:
            if count_tasks_for_video(video_id) > 0:
                continue
            for suffix in (".json", ".pdf"):
                path = OUTPUT_DIR / f"{video_id}{suffix}"
                if path.exists():
                    path.unlink()
                    removed += 1
            frames_dir = OUTPUT_DIR / "frames" / video_id
            if frames_dir.is_dir():
                shutil.rmtree(frames_dir, ignore_errors=True)
        except OSError as exc:
            logger.warning("Could not remove generated files for video %s: %s", video_id, exc)
    return removed


# --------------------------------------------------------------------------
# Authentication Endpoints (Phase 2)
# --------------------------------------------------------------------------

@app.post("/auth/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(AUTH_RATE_LIMIT)
def register_user(request: Request, payload: RegisterRequest):
    """
    Registers a new user account and returns an access token with safe profile.

    Email verification is non-blocking: the account is usable immediately and a
    verification link is mailed in the background. The UI shows a banner until
    the address is confirmed.
    """
    name = payload.name.strip()
    email = payload.email.strip().lower()
    password = payload.password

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

    verification_sent = _issue_verification_email(user)
    token = create_access_token(user["id"], user["email"], user["name"])
    return {
        "token": token,
        "token_type": "bearer",
        "user": _public_user(user),
        "verification_email_sent": verification_sent,
    }


@app.post("/auth/login")
@limiter.limit(AUTH_RATE_LIMIT)
def login_user(request: Request, payload: LoginRequest):
    """
    Authenticates user credentials and returns an access token with safe profile.
    """
    email = payload.email.strip().lower()
    password = payload.password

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

    token = create_access_token(user["id"], user["email"], user["name"])
    return {
        "token": token,
        "token_type": "bearer",
        "user": _public_user(user),
    }


@app.get("/auth/me")
def get_current_user_profile(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns the currently authenticated user's safe profile.
    """
    return {"user": _public_user(current_user)}


@app.post("/auth/logout")
def logout_user(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Stateless JWT logout acknowledgment. Client removes local token.
    """
    return {"message": "Logged out successfully."}


@app.post("/auth/forgot-password")
@limiter.limit(AUTH_RATE_LIMIT)
def forgot_password(request: Request, payload: ForgotPasswordRequest):
    """
    Starts the password reset flow. Always answers with the same generic
    message so the endpoint cannot be used to discover which emails exist.
    """
    generic = {"message": "If an account with that email exists, a reset link has been sent."}
    email = (payload.email or "").strip().lower()
    if not email or "@" not in email:
        return generic

    user = get_user_by_email(email)
    if not user:
        logger.info("Password reset requested for unknown email.")
        return generic

    try:
        token = generate_account_token()
        create_password_reset_token(
            user["id"],
            hash_account_token(token),
            account_token_expiry(PASSWORD_RESET_TOKEN_MINUTES),
        )
        email_service.send_password_reset_email(
            user["email"],
            user["name"],
            email_service.build_reset_url(token),
            PASSWORD_RESET_TOKEN_MINUTES,
        )
    except Exception as exc:  # noqa: BLE001 - never leak internals to the caller
        logger.error("Password reset flow failed for user %s: %s", user.get("id"), exc)

    return generic


@app.post("/auth/reset-password")
@limiter.limit(AUTH_RATE_LIMIT)
def reset_password(request: Request, payload: ResetPasswordRequest):
    """
    Completes the reset flow with a single-use token. Tokens are stored hashed,
    expire after PASSWORD_RESET_TOKEN_MINUTES, and are invalidated on use.
    """
    token = (payload.token or "").strip()
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This reset link is invalid or has expired. Request a new one.",
    )
    if not token:
        raise invalid

    try:
        validate_password_strength(payload.new_password)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))

    row = get_password_reset_token(hash_account_token(token))
    if not row or row.get("used_at") or is_expired(row.get("expires_at")):
        raise invalid

    p_hash, salt = hash_password(payload.new_password)
    if not update_user_password(row["user_id"], p_hash, salt):
        raise invalid
    mark_password_reset_token_used(row["id"])
    logger.info("Password reset completed for user %s.", row["user_id"])
    return {"message": "Password updated. You can sign in with your new password."}


@app.post("/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Changes the password of the signed-in user after verifying the current one.
    """
    user = get_user_by_id(current_user["id"], include_secrets=True)
    if not user or not verify_password(
        payload.current_password, user.get("password_hash", ""), user.get("salt", "")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Your current password is incorrect.",
        )

    try:
        validate_password_strength(payload.new_password)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))

    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The new password must be different from the current one.",
        )

    p_hash, salt = hash_password(payload.new_password)
    update_user_password(user["id"], p_hash, salt)
    return {"message": "Password changed successfully."}


@app.post("/auth/verify-email")
@limiter.limit(AUTH_RATE_LIMIT)
def verify_email(request: Request, payload: VerifyEmailRequest):
    """
    Confirms an email address with a single-use verification token.
    """
    token = (payload.token or "").strip()
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This verification link is invalid or has expired. Request a new one.",
    )
    if not token:
        raise invalid

    row = get_email_verification_token(hash_account_token(token))
    if not row or row.get("used_at") or is_expired(row.get("expires_at")):
        raise invalid

    if not set_user_email_verified(row["user_id"], True):
        raise invalid
    mark_email_verification_token_used(row["id"])
    user = get_user_by_id(row["user_id"])
    return {"message": "Email verified.", "user": _public_user(user)}


@app.post("/auth/resend-verification")
@limiter.limit("3/hour", key_func=user_or_ip_key)
def resend_verification(
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Sends a fresh verification link to the signed-in user.
    """
    if is_user_email_verified(current_user):
        return {
            "message": "This email address is already verified.",
            "email_verified": True,
            "email_sent": False,
        }
    sent = _issue_verification_email(current_user)
    return {
        "message": (
            "Verification email sent."
            if sent
            else "Could not send the verification email right now. Please try again later."
        ),
        "email_verified": False,
        "email_sent": sent,
    }


@app.post("/auth/account/delete")
def delete_account(
    payload: DeleteAccountRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Permanently deletes the account: the user row, their lectures, learning
    activity, outstanding tokens, and generated study-pack files that no other
    account still uses. Requires the password as confirmation.
    """
    user = get_user_by_id(current_user["id"], include_secrets=True)
    if not user or not verify_password(
        payload.password, user.get("password_hash", ""), user.get("salt", "")
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password is incorrect. Account was not deleted.",
        )

    removed = delete_user_account(user["id"])
    deleted_files = _remove_orphaned_lecture_files(removed["video_ids"])
    logger.info(
        "Account %s deleted: %s tasks, %s videos, %s files removed.",
        user["id"],
        len(removed["task_ids"]),
        len(removed["video_ids"]),
        deleted_files,
    )
    return {
        "message": "Your account and its data have been deleted.",
        "deleted_lectures": len(removed["task_ids"]),
        "deleted_files": deleted_files,
    }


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
@limiter.limit(YOUTUBE_RATE_LIMIT, key_func=user_or_ip_key)
def start_notes_generation(
    request: Request,
    payload: YouTubeRequest,
    background_tasks: BackgroundTasks,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Endpoint that accepts YouTube URL requests and initializes background execution.
    Returns task tracker ID immediately to prevent request timeouts.
    Requires authentication; task is associated with current_user.

    Two guards protect a small host: a per-user daily limit on starting
    lectures, and a per-user in-flight cap so one account cannot queue an
    unlimited number of jobs.
    """
    task_id = str(uuid.uuid4())
    logger.info(f"Received request for URL: {payload.url} from user {current_user['id']}. Created task: {task_id}")

    from services.transcript import extract_video_id
    try:
        video_id = extract_video_id(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Reopening an already-generated video must not create another library
    # card. Reuse the owner's completed task while its verified cache exists.
    if not payload.force_refresh:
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

    if _inflight_count(current_user["id"]) >= MAX_IN_FLIGHT_PER_USER:
        raise _too_many_lectures_in_flight()

    try:
        create_task(
            task_id,
            status="pending",
            url=payload.url,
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
        if not payload.force_refresh and cached_pack is not None:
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

    # Queue the work on the bounded pool so the response returns immediately
    # while the server never runs more than MAX_CONCURRENT_LECTURES jobs at
    # once. Jobs beyond that wait in the queue with status "pending".
    # Reserve the account's slot here, at the last moment before the job is
    # queued: every earlier return (library reuse, cache hit) must not consume
    # it, and a rejected reservation must not leave a task row behind.
    if not _reserve_lecture_slot(current_user["id"]):
        update_task(
            task_id,
            status="failed",
            error="Another lecture was already in flight.",
            message="Another lecture is already processing.",
            user_id=current_user["id"],
        )
        raise _too_many_lectures_in_flight()

    try:
        _lecture_executor.submit(
            _run_lecture_job,
            process_youtube_video,
            task_id,
            payload.url,
            payload.force_refresh,
            current_user["id"],
        )
    except RuntimeError as exc:  # pool already shut down (server stopping)
        _release_lecture_slot(current_user["id"])
        update_task(
            task_id,
            status="failed",
            error="Server is shutting down.",
            message="Task could not be queued.",
            user_id=current_user["id"],
        )
        logger.error("Could not queue lecture task %s: %s", task_id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The server is shutting down. Try again in a moment.",
        ) from exc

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
    if TRANSCRIPT_BACKFILL_ENABLED and (
        not study_pack.get("channel") or is_generic_lecture_title(study_pack.get("title"))
    ):
        from services.transcript import get_video_metadata
        source_metadata = get_video_metadata(video_id)
    before_snapshot = json.dumps(study_pack, sort_keys=True, ensure_ascii=False)
    study_pack = enrich_study_pack_metadata(study_pack, source_metadata)
    study_pack = ensure_study_pack_flashcards(study_pack)
    study_pack = sanitize_study_pack_display_content(study_pack)
    try:
        if TRANSCRIPT_BACKFILL_ENABLED:
            study_pack = repair_study_pack_timestamps(study_pack, video_id)
        else:
            # Deployments where YouTube blocks this host: never wait on a
            # caption fetch for a lecture that is already complete.
            study_pack = enrich_study_pack_content_map(study_pack)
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
