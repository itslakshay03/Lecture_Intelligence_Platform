import os
import hmac
import hashlib
import logging
import secrets
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, Tuple
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from config import (
    JWT_SECRET_KEY,
    JWT_ALGORITHM,
    ACCESS_TOKEN_EXPIRE_DAYS,
    DEMO_USER_EMAIL,
    DEMO_USER_NAME,
    DEMO_USER_PASSWORD,
    DEMO_USER_ID,
)
from services.task_repository import (
    get_user_by_id,
    create_or_update_legacy_demo_user,
)

logger = logging.getLogger("auth_service")
logger.setLevel(logging.INFO)

# Security scheme for FastAPI OpenAPI docs and Bearer token parsing
http_bearer = HTTPBearer(auto_error=True)
optional_http_bearer = HTTPBearer(auto_error=False)

# PBKDF2 parameters per OWASP recommendation
PBKDF2_ITERATIONS = 600_000
HASH_NAME = "sha256"


# =====================================================================
# 1. Password Hashing & Verification
# =====================================================================

def validate_password_strength(password: str) -> None:
    """
    Validates basic password criteria.
    Raises ValueError if criteria are not met.
    """
    if not password:
        raise ValueError("Password cannot be empty.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise ValueError("Password must not exceed 128 characters.")


def hash_password(password: str, salt: Optional[str] = None) -> Tuple[str, str]:
    """
    Computes a salted PBKDF2-HMAC-SHA256 password hash.

    Args:
        password: Raw plaintext password.
        salt: Optional 32-character hex salt. If None, a new cryptographically secure salt is generated.

    Returns:
        Tuple of (hash_hex, salt_hex).
    """
    if not salt:
        salt_bytes = os.urandom(16)
        salt_hex = salt_bytes.hex()
    else:
        salt_hex = salt
        salt_bytes = bytes.fromhex(salt_hex)

    derived = hashlib.pbkdf2_hmac(
        HASH_NAME,
        password.encode("utf-8"),
        salt_bytes,
        PBKDF2_ITERATIONS,
    )
    return derived.hex(), salt_hex


def verify_password(password: str, stored_hash: str, stored_salt: str) -> bool:
    """
    Verifies a plaintext password against a stored hash and salt using constant-time comparison.
    """
    if not password or not stored_hash or not stored_salt:
        return False
    try:
        salt_bytes = bytes.fromhex(stored_salt)
        derived = hashlib.pbkdf2_hmac(
            HASH_NAME,
            password.encode("utf-8"),
            salt_bytes,
            PBKDF2_ITERATIONS,
        )
        return hmac.compare_digest(stored_hash, derived.hex())
    except (ValueError, TypeError):
        return False


# =====================================================================
# 2. Token Authentication (JWT)
# =====================================================================

def create_access_token(
    user_id: str,
    email: str,
    name: str,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """
    Generates a signed JWT access token.
    """
    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)

    payload = {
        "sub": str(user_id),
        "email": email.strip().lower(),
        "name": name.strip(),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
        "type": "access",
    }
    encoded = jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    return encoded


def decode_access_token(token: str) -> Dict[str, Any]:
    """
    Decodes and validates a JWT access token.
    Raises HTTPException(401) on expired, malformed, or invalid tokens.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    expired_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token has expired",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(
            token,
            JWT_SECRET_KEY,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat"]},
        )
        user_id: str = payload.get("sub")
        if not user_id or payload.get("type") != "access":
            raise credentials_exception
        return payload
    except jwt.ExpiredSignatureError:
        logger.warning("Token verification failed: signature expired.")
        raise expired_exception
    except jwt.PyJWTError as e:
        logger.warning(f"Token verification failed: {e}")
        raise credentials_exception


# =====================================================================
# 3. Current User Dependency
# =====================================================================

async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(http_bearer),
) -> Dict[str, Any]:
    """
    FastAPI dependency that validates the Bearer token in the Authorization header
    and retrieves the corresponding user record from SQLite.
    """
    token = credentials.credentials
    payload = decode_access_token(token)
    user_id = payload.get("sub")

    user = get_user_by_id(user_id, include_secrets=False)
    if not user:
        logger.warning(f"Authentication rejected: User {user_id} not found in database.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found or deactivated.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_optional_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_http_bearer),
) -> Optional[Dict[str, Any]]:
    """
    FastAPI dependency for optional authentication.
    Returns the authenticated user dict if a valid token is provided, else None.
    """
    if not credentials or not credentials.credentials:
        return None
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = payload.get("sub")
        if user_id:
            return get_user_by_id(user_id, include_secrets=False)
    except HTTPException:
        return None
    return None


# =====================================================================
# 4. Account Lifecycle Tokens (password reset, email verification)
# =====================================================================

def generate_account_token() -> str:
    """A URL-safe, single-use secret for reset and verification links."""
    return secrets.token_urlsafe(32)


def hash_account_token(token: str) -> str:
    """SHA-256 of the token. Only this hash is stored, never the token itself."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def account_token_expiry(minutes: int = 30) -> str:
    """ISO timestamp `minutes` from now (UTC), for token expiry columns."""
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def is_expired(iso_timestamp: Optional[str]) -> bool:
    """True when an ISO timestamp is in the past or unparseable."""
    if not iso_timestamp:
        return True
    try:
        parsed = datetime.fromisoformat(iso_timestamp)
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed <= datetime.now(timezone.utc)


# =====================================================================
# 5. Legacy Data Preservation & Demo User Seeding
# =====================================================================

DEMO_SEEDED_LECTURES = [
    {
        "task_id": "00000000-0000-4000-8000-000000000011",
        "video_id": "RUnKT887X30",
        "title": "Introduction to Artificial Intelligence and Intelligent Agents",
        "url": "https://youtube.com/watch?v=RUnKT887X30",
        "created_at": "2026-09-18T10:00:00Z",
    },
    {
        "task_id": "00000000-0000-4000-8000-000000000012",
        "video_id": "5fs1ldO6B5c",
        "title": "Three Schema Architecture in DBMS",
        "url": "https://youtube.com/watch?v=5fs1ldO6B5c",
        "created_at": "2026-09-19T11:30:00Z",
    },
    {
        "task_id": "00000000-0000-4000-8000-000000000013",
        "video_id": "1msEo8PIcbw",
        "title": "OSI Model in Computer Networking",
        "url": "https://youtube.com/watch?v=1msEo8PIcbw",
        "created_at": "2026-09-20T14:15:00Z",
    },
    {
        "task_id": "00000000-0000-4000-8000-000000000014",
        "video_id": "3MqyDWDpZoI",
        "title": "Multi-Programmed vs. Multi-Tasking Operating Systems",
        "url": "https://youtube.com/watch?v=3MqyDWDpZoI",
        "created_at": "2026-09-21T09:00:00Z",
    },
]


def ensure_demo_user() -> Dict[str, Any]:
    """
    Idempotently ensures that the configured demo user and curated demo lectures
    exist in SQLite. Existing user-created lectures are always preserved.
    """
    from services.task_repository import _get_connection
    from config import OUTPUT_DIR
    try:
        p_hash, salt = hash_password(DEMO_USER_PASSWORD)
        user = create_or_update_legacy_demo_user(
            email=DEMO_USER_EMAIL,
            name=DEMO_USER_NAME,
            password_hash=p_hash,
            salt=salt,
            user_id=DEMO_USER_ID,
        )
        # The seeded demo account is trusted by definition; it should never show
        # the "verify your email" banner in a presentation or demo.
        from services.task_repository import set_user_email_verified
        set_user_email_verified(user["id"], True)

        # Seed curated demo lectures idempotently. Never prune other rows here:
        # Demo Student is an actual interactive account in local deployments,
        # so non-curated rows may be genuine user-created Study Packs.
        with _get_connection() as conn:
            for lec in DEMO_SEEDED_LECTURES:
                pdf_file = OUTPUT_DIR / f"{lec['video_id']}.pdf"
                pdf_path = str(pdf_file) if pdf_file.exists() else None
                conn.execute(
                    """
                    INSERT OR IGNORE INTO tasks (
                        task_id, user_id, status, video_id, title, pdf_path, message, created_at, updated_at
                    ) VALUES (?, ?, 'completed', ?, ?, ?, 'Study notes PDF successfully generated!', ?, ?)
                    """,
                    (
                        lec["task_id"],
                        DEMO_USER_ID,
                        lec["video_id"],
                        lec["title"],
                        pdf_path,
                        lec["created_at"],
                        lec["created_at"],
                    )
                )
            conn.commit()

        return user
    except Exception as e:
        logger.error(f"Error during legacy demo user initialization: {e}")
        raise
