import os
import sys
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

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
