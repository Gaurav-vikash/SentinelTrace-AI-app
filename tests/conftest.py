import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Point the app at a fresh seeded DB BEFORE app.config is imported.
_TMP = tempfile.mkdtemp(prefix="sentinel_test_")
os.environ["DB_PATH"] = str(Path(_TMP) / "test.db")
os.environ["POLICY_PATH"] = str(ROOT / "data" / "policies.md")

from db.seed import connect, init_db, seed  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def seeded_db():
    conn = connect(os.environ["DB_PATH"])
    init_db(conn)
    seed(conn)
    conn.close()
    yield
