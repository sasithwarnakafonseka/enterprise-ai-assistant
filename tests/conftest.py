"""Test configuration: fully offline (fake LLM, local hybrid index, temp databases)."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp()
os.environ.update({
    "LLM_PROVIDER": "fake", "VECTOR_BACKEND": "local", "EMBEDDING_PROVIDER": "local", "LANGSMITH_TRACING": "false",
    "SQLITE_PATH": f"{_tmp}/assistant.db", "INDEX_DIR": f"{_tmp}/index", "LOG_LEVEL": "WARNING",
})

import pytest  # noqa: E402

from app.core import chaos  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_chaos():
    chaos.disable()
    yield
    chaos.disable()


USERS = {
    "viewer": {"user_id": "viewer", "name": "Nimal Perera", "role": "viewer", "department": "retail"},
    "analyst": {"user_id": "analyst", "name": "Ayesha Fernando", "role": "analyst", "department": "payments"},
    "admin": {"user_id": "admin", "name": "Kasun Silva", "role": "admin", "department": "technology"},
}


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Each test starts with full token buckets (the limiter itself is tested in test_security)."""
    from app.security.rate_limit import InMemoryBucketStore, limiter

    if isinstance(limiter.store, InMemoryBucketStore):
        limiter.store._buckets.clear()
    yield
