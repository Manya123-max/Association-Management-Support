import pytest
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient

from app.core.auth import get_current_user
from app.core.crypto import encrypt_secret, decrypt_secret
from app.main import app


@pytest.fixture(autouse=True)
def _clear_dependency_overrides():
    yield
    app.dependency_overrides.clear()


def _override_user(role: str, user_id: str, email: str):
    async def _fake_user():
        return {
            "id": user_id,
            "username": f"{role}_user",
            "email": email,
            "role": role,
            "tenant_id": "tenant_default",
            "must_change_password": False,
        }

    app.dependency_overrides[get_current_user] = _fake_user


def test_crypto_round_trip():
    secret = "00D_test_access_token_xyz_123456"
    encrypted = encrypt_secret(secret)
    assert encrypted is not None
    assert encrypted != secret
    assert decrypt_secret(encrypted) == secret
    assert decrypt_secret(None) is None
    assert encrypt_secret(None) is None


def test_profile_get_and_patch_blocks_role_escalation(monkeypatch):
    from app.config import settings
    from app.api.v1 import profile as profile_router
    from app.models.db_models import UserProfileSetting

    monkeypatch.setattr(settings, "environment", "development")

    fake_record = UserProfileSetting(
        id="usr_operator_01",
        tenant_id="tenant_default",
        username="operator_user",
        email="operator@company.com",
        full_name="Operator User",
        job_title="L1 Support Specialist",
        department="Support",
        timezone="UTC",
        role="operator",
        salesforce_profile_name="Standard Support Engineer",
        preferences={"email_notifications": True, "sse_alerts": True, "default_env": "sandbox"},
    )

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def commit(self):
            return None

        async def refresh(self, obj):
            return None

    async def _fake_get_or_create(session, current_user, tenant_id):
        return fake_record

    monkeypatch.setattr(profile_router, "AsyncSessionLocal", lambda: _FakeSession())
    monkeypatch.setattr(profile_router, "_get_or_create_profile", _fake_get_or_create)

    _override_user("operator", "usr_operator_01", "operator@company.com")
    client = TestClient(app)
    headers = {}

    res = client.get("/api/v1/profile/me", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["role"] == "operator"
    assert body["permissions"]["approve_l2_l3"] is False

    # Attempt PATCH with disallowed role field + valid field updates
    patch_res = client.patch(
        "/api/v1/profile/me",
        headers=headers,
        json={
            "full_name": "Alex Chen Updated",
            "timezone": "Asia/Kolkata",
            "role": "admin",
            "preferences": {"default_env": "production", "sse_alerts": False},
        },
    )
    assert patch_res.status_code == 200
    patched = patch_res.json()
    assert patched["full_name"] == "Alex Chen Updated"
    assert patched["timezone"] == "Asia/Kolkata"
    assert patched["role"] == "operator"
    assert patched["preferences"]["default_env"] == "production"
    assert patched["preferences"]["sse_alerts"] is False
