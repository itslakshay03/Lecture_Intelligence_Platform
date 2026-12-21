import os
from pathlib import Path
from dotenv import load_dotenv

# Load environmental variables from .env
load_dotenv()

# Project root path resolving
BASE_DIR = Path(__file__).resolve().parent

# PDF Caching Output Directory
env_output_path = os.getenv("OUTPUT_DIR_PATH")
if env_output_path:
    OUTPUT_DIR = Path(env_output_path).resolve()
else:
    OUTPUT_DIR = BASE_DIR / "output"

# Database path resolving
env_db_path = os.getenv("DATABASE_URL")
if env_db_path:
    DB_PATH = Path(env_db_path).resolve()
else:
    DB_PATH = BASE_DIR / "data" / "tasks.db"

DB_DIR = DB_PATH.parent

# API Keys
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# Environment & Deployment Mode
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()
IS_PRODUCTION = ENVIRONMENT == "production"

# Authentication Configuration
DEFAULT_DEV_JWT_SECRET = "lectraai-dev-secret-key-change-in-production-min-32-chars"
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", DEFAULT_DEV_JWT_SECRET)
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_DAYS = int(os.getenv("ACCESS_TOKEN_EXPIRE_DAYS", "7"))

if JWT_ALGORITHM not in {"HS256", "HS384", "HS512"}:
    raise RuntimeError("JWT_ALGORITHM must be one of HS256, HS384, or HS512.")

if IS_PRODUCTION and (JWT_SECRET_KEY == DEFAULT_DEV_JWT_SECRET or len(JWT_SECRET_KEY) < 32):
    raise RuntimeError(
        "Production requires a non-default JWT_SECRET_KEY of at least 32 characters."
    )

# CORS Configuration
# Never default to the "*" wildcard: that lets any website call this API with a
# visitor's browser. Local Vite/preview origins are allowed out of the box and
# production deployments set CORS_ORIGINS to their real frontend origin(s).
DEFAULT_DEV_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
raw_cors = os.getenv("CORS_ORIGINS", "")
CORS_ORIGINS = [o.strip() for o in raw_cors.split(",") if o.strip()] or list(DEFAULT_DEV_ORIGINS)

# ---------------------------------------------------------------------------
# Abuse protection: rate limits and processing concurrency. A small host must
# not be able to be OOM'd by one account queueing many lectures.
# ---------------------------------------------------------------------------
RATE_LIMIT_ENABLED = os.getenv("RATE_LIMIT_ENABLED", "true").lower() in ("true", "1", "yes")
# Per-IP limit for the credential endpoints (login, register, password reset).
AUTH_RATE_LIMIT = os.getenv("AUTH_RATE_LIMIT", "10/minute")
# Per-user limit for starting a new lecture (keys on the JWT subject).
YOUTUBE_RATE_LIMIT = os.getenv("YOUTUBE_RATE_LIMIT", "5/day")
# Lectures processed at the same time across the whole server.
MAX_CONCURRENT_LECTURES = max(1, int(os.getenv("MAX_CONCURRENT_LECTURES", "2")))
# Lectures one account may have queued or processing at the same time.
MAX_IN_FLIGHT_PER_USER = max(1, int(os.getenv("MAX_IN_FLIGHT_PER_USER", "1")))

# Network backfill for cached study packs (metadata + caption timestamps).
# On a host whose IP YouTube blocks, these calls only add latency to opening a
# lecture that is already complete, so production deployments turn them off.
# Default off in production: a completed lecture should open instantly, and a
# host whose IP YouTube blocks would otherwise spend ~30s per open on metadata
# and caption calls that cannot succeed. Set TRANSCRIPT_BACKFILL_ENABLED=true
# to force it back on.
_BACKFILL_DEFAULT = "false" if IS_PRODUCTION else "true"
TRANSCRIPT_BACKFILL_ENABLED = os.getenv(
    "TRANSCRIPT_BACKFILL_ENABLED", _BACKFILL_DEFAULT
).lower() in ("true", "1", "yes")

# ---------------------------------------------------------------------------
# Account emails (password reset, email verification).
# Brevo's SMTP relay (smtp-relay.brevo.com:587) works here; so does any other
# SMTP server. With no SMTP_* configured the app logs the message instead of
# sending it, so local development and the demo keep working without secrets.
# ---------------------------------------------------------------------------
PUBLIC_APP_URL = os.getenv("PUBLIC_APP_URL", "http://localhost:5173").rstrip("/")
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", "").strip()
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "LectraAI").strip() or "LectraAI"
SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() in ("true", "1", "yes")
EMAIL_DELIVERY_CONFIGURED = bool(SMTP_HOST and SMTP_FROM_EMAIL)

# Token lifetimes for the account flows.
PASSWORD_RESET_TOKEN_MINUTES = max(1, int(os.getenv("PASSWORD_RESET_TOKEN_MINUTES", "30")))
EMAIL_VERIFICATION_TOKEN_HOURS = max(1, int(os.getenv("EMAIL_VERIFICATION_TOKEN_HOURS", "48")))

# Legacy / Demo User Configuration
DEMO_USER_EMAIL = os.getenv("DEMO_USER_EMAIL", "demo@lectra.ai").strip().lower()
DEMO_USER_NAME = os.getenv("DEMO_USER_NAME", "Demo Student")
DEMO_USER_PASSWORD = os.getenv("DEMO_USER_PASSWORD", "DemoPass123!")
DEMO_USER_ID = os.getenv("DEMO_USER_ID", "00000000-0000-4000-8000-000000000001")
AUTO_MIGRATE_LEGACY_TASKS = os.getenv("AUTO_MIGRATE_LEGACY_TASKS", "true").lower() in ("true", "1", "yes")

# ---------------------------------------------------------------------------
# On-screen frame notes (optional stage). Off by default: with the flag unset the
# pipeline behaves exactly as before. See services/frames.py.
# ---------------------------------------------------------------------------
FRAME_NOTES_ENABLED = os.getenv("FRAME_NOTES_ENABLED", "false").lower() in ("true", "1", "yes")
FRAME_NOTES_VIDEO_HEIGHT = int(os.getenv("FRAME_NOTES_VIDEO_HEIGHT", "480"))
FRAME_NOTES_MAX_FRAMES = int(os.getenv("FRAME_NOTES_MAX_FRAMES", "60"))
FRAME_NOTES_SCENE_THRESHOLD = float(os.getenv("FRAME_NOTES_SCENE_THRESHOLD", "0.30"))
FRAME_NOTES_MIN_INTERVAL_SECONDS = float(os.getenv("FRAME_NOTES_MIN_INTERVAL_SECONDS", "20"))
FRAME_NOTES_MIN_GAP_SECONDS = float(os.getenv("FRAME_NOTES_MIN_GAP_SECONDS", "5"))
FRAME_NOTES_MODEL = os.getenv("FRAME_NOTES_MODEL", "gemini-flash-lite-latest")
# Off by default: the full frame is what was actually on screen. Cropping to the
# drawing can cut labels that sit outside the detected box.
FRAME_NOTES_CROP = os.getenv("FRAME_NOTES_CROP", "false").lower() in ("true", "1", "yes")
