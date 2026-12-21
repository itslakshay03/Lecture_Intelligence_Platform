import os
import sys

import pytest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Configure an isolated database before pytest imports application modules.
# Without this guard, module-level TestClient setup writes synthetic tasks and
# users into the live development database used by the Library page.
PYTEST_RUNTIME_DIR = Path(
    os.getenv("LECTRAAI_TEST_RUNTIME_DIR", str(BASE_DIR / "data" / "test_runtime"))
)
PYTEST_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
os.environ["DATABASE_URL"] = str(PYTEST_RUNTIME_DIR / f"tasks-{os.getpid()}.db")

# The rate limiter is off for the suite: hundreds of auth calls run from one
# client IP, which a real per-IP limit would (correctly) reject. The rate-limit
# tests switch the limiter back on for their own requests.
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


@pytest.fixture
def wait_for_lecture_slot():
    """Block until no lecture job is in flight for any user.

    POST /youtube allows one queued lecture per account, and a stubbed worker
    frees that slot asynchronously, so tests that submit twice in a row must
    wait for the first job to finish.
    """
    import time as _time

    import main as _main

    def _wait(timeout: float = 5.0) -> None:
        deadline = _time.time() + timeout
        while _time.time() < deadline and _main._inflight_by_user:
            _time.sleep(0.005)

    return _wait
