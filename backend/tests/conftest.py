import sys
import os
import pytest

backend_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

from app.config import settings
from sqlalchemy.pool import NullPool
from app.db.session import async_engine

@pytest.fixture(autouse=True)
def configure_test_environment(monkeypatch):
    """
    Authoritative test suite fixture ensuring isolated, safe test configuration:
    - environment set to 'test'
    - dev_auth_bypass disabled by default
    - allow_in_memory_approvals enabled strictly within test fixtures
    - NullPool for async_engine to prevent cross-loop connection contamination in TestClient
    """
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "dev_auth_bypass", False)
    monkeypatch.setattr(settings, "allow_in_memory_approvals", True)
    if not isinstance(async_engine.pool, NullPool):
        async_engine.pool = NullPool(async_engine.pool._creator)
