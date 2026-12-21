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
raw_cors = os.getenv("CORS_ORIGINS", "*")
CORS_ORIGINS = [o.strip() for o in raw_cors.split(",") if o.strip()]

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
