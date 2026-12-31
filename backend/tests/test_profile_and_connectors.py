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

    try:
        client = TestClient(app)

        res = client.get("/api/v1/profile/me")
        assert res.status_code == 200
        body = res.json()
        assert body["role"] == "operator"
        assert body["permissions"]["approve_l2_l3"] is False

        # Attempt PATCH with disallowed role field + valid field updates
        patch_res = client.patch(
            "/api/v1/profile/me",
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
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_salesforce_authorize_url_and_invalid_callback_state(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "sf_client_id", "test_client_id_123")
    monkeypatch.setattr(settings, "sf_client_secret", "test_client_secret_456")

    _override_user("admin", "usr_admin_01", "admin@company.com")

    try:
        client = TestClient(app)

        res_sb = client.get("/api/v1/connectors/salesforce/authorize?env=sandbox")
        assert res_sb.status_code == 200
        url_sb = res_sb.json()["authorize_url"]
        assert url_sb.startswith("https://test.salesforce.com/services/oauth2/authorize?")
        assert "client_id=test_client_id_123" in url_sb

        res_prod = client.get("/api/v1/connectors/salesforce/authorize?env=production")
        assert res_prod.status_code == 200
        url_prod = res_prod.json()["authorize_url"]
        assert url_prod.startswith("https://login.salesforce.com/services/oauth2/authorize?")

        # Invalid state on callback redirects cleanly with status=error instead of 500
        cb_res = client.get(
            "/api/v1/connectors/salesforce/callback?code=fake&state=invalid_state",
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        assert "connected=salesforce" in cb_res.headers["location"]
        assert "status=error" in cb_res.headers["location"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_valid_salesforce_oauth_callback_stores_encrypted_tokens(monkeypatch):
    from urllib.parse import urlparse, parse_qs
    from app.config import settings
    from app.api.v1 import connectors as conn_router
    from app.services.salesforce_service import salesforce_service

    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "sf_client_id", "sf_cid")
    monkeypatch.setattr(settings, "sf_client_secret", "sf_csec")

    saved_records = []

    class _FakeExecResult:
        def scalar_one_or_none(self):
            return None

        def scalars(self):
            return self

        def all(self):
            return []

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, stmt):
            return _FakeExecResult()

        def add(self, obj):
            saved_records.append(obj)

        async def flush(self):
            return None

        async def get(self, model, key):
            return next((r for r in saved_records if isinstance(r, model) and r.id == key), None)

        async def commit(self):
            return None

    class _FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None, json=None):
            return _FakeResp(
                200,
                {
                    "access_token": "sf_live_access_tok",
                    "refresh_token": "sf_live_refresh_tok",
                    "instance_url": "https://demo-sandbox.my.salesforce.com",
                    "id": "https://test.salesforce.com/id/00DXX/005XX",
                    "scope": "api refresh_token id",
                },
            )

        async def get(self, url, headers=None):
            return _FakeResp(
                200,
                {
                    "organization_id": "00DXX0000001234",
                    "email": "sfdc.admin@company.com",
                    "display_name": "Company Sandbox Org",
                },
            )

    monkeypatch.setattr(conn_router, "AsyncSessionLocal", lambda: _FakeSession())
    monkeypatch.setattr(conn_router.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(salesforce_service, "set_runtime_oauth", lambda *a, **kw: True)
    _override_user("admin", "usr_admin_01", "admin@company.com")

    try:
        client = TestClient(app)
        auth_res = client.get("/api/v1/connectors/salesforce/authorize?env=sandbox")
        assert auth_res.status_code == 200
        state = parse_qs(urlparse(auth_res.json()["authorize_url"]).query)["state"][0]

        cb_res = client.get(
            f"/api/v1/connectors/salesforce/callback?code=auth_code_999&state={state}",
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        assert "connected=salesforce" in cb_res.headers["location"]
        assert "status=success" in cb_res.headers["location"]
        assert len(saved_records) == 1
        rec = saved_records[0]
        assert rec.provider == "salesforce"
        assert rec.external_org_id == "00DXX0000001234"
        assert rec.encrypted_access_token != "sf_live_access_tok"
        assert decrypt_secret(rec.encrypted_access_token) == "sf_live_access_tok"
        assert decrypt_secret(rec.encrypted_refresh_token) == "sf_live_refresh_tok"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_valid_jira_oauth_callback_and_refresh(monkeypatch):
    from urllib.parse import urlparse, parse_qs
    from app.config import settings
    from app.api.v1 import connectors as conn_router
    from app.services.jira_service import jira_service

    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "atlassian_client_id", "atl_cid")
    monkeypatch.setattr(settings, "atlassian_client_secret", "atl_csec")

    saved_records = []

    class _FakeExecResult:
        def scalar_one_or_none(self):
            return None

        def scalars(self):
            return self

        def all(self):
            return []

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, stmt):
            return _FakeExecResult()

        def add(self, obj):
            saved_records.append(obj)

        async def flush(self):
            return None

        async def get(self, model, key):
            return next((r for r in saved_records if isinstance(r, model) and r.id == key), None)

        async def commit(self):
            return None

    class _FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, data=None):
            if json and json.get("grant_type") == "refresh_token":
                return _FakeResp(
                    200,
                    {"access_token": "jira_refreshed_tok", "refresh_token": "jira_rotated_refresh"},
                )
            return _FakeResp(
                200,
                {
                    "access_token": "jira_live_tok",
                    "refresh_token": "jira_refresh_tok",
                    "scope": "read:jira-work write:jira-work offline_access",
                },
            )

        async def get(self, url, headers=None):
            if "accessible-resources" in url:
                return _FakeResp(200, [{"id": "cloud_xyz", "url": "https://acme.atlassian.net", "name": "Acme Jira"}])
            if headers and headers.get("Authorization") == "Bearer jira_live_tok":
                return _FakeResp(200, {"displayName": "Jira Admin", "emailAddress": "jira.admin@acme.com", "accountId": "acc1"})
            if headers and headers.get("Authorization") == "Bearer jira_refreshed_tok":
                return _FakeResp(200, {"displayName": "Jira Admin", "emailAddress": "jira.admin@acme.com", "accountId": "acc1"})
            return _FakeResp(401, {"message": "Unauthorized"})

    from app.services import jira_service as jira_svc_mod
    monkeypatch.setattr(conn_router, "AsyncSessionLocal", lambda: _FakeSession())
    monkeypatch.setattr(conn_router.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr(jira_svc_mod.httpx, "AsyncClient", _FakeAsyncClient)
    _override_user("admin", "usr_admin_01", "admin@company.com")

    try:
        client = TestClient(app)
        auth_res = client.get("/api/v1/connectors/jira/authorize")
        assert auth_res.status_code == 200
        state = parse_qs(urlparse(auth_res.json()["authorize_url"]).query)["state"][0]

        cb_res = client.get(
            f"/api/v1/connectors/jira/callback?code=atl_code_111&state={state}",
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        assert "connected=jira" in cb_res.headers["location"]
        assert "status=success" in cb_res.headers["location"]
        grant, conn = saved_records
        assert decrypt_secret(grant.encrypted_access_token) == "jira_live_tok"
        assert conn.oauth_grant_id == grant.id
        assert conn.encrypted_access_token is None, "Tokens shared by several sites are stored once"
        assert jira_service._override_token == "jira_live_tok"

        # Simulate expired bearer token -> test_connection triggers 401 refresh_oauth_token
        jira_service._override_token = "expired_tok"
        import asyncio
        health = asyncio.run(jira_service.test_connection())
        assert health["connected"] is True
        assert jira_service._override_token == "jira_refreshed_tok"
        assert jira_service._override_refresh_token == "jira_rotated_refresh"
    finally:
        jira_service.clear_runtime_credentials()
        app.dependency_overrides.pop(get_current_user, None)


def test_salesforce_refresh_runtime_oauth(monkeypatch):
    import httpx
    from types import SimpleNamespace
    from app.config import settings
    from app.services.salesforce_service import salesforce_service

    monkeypatch.setattr(settings, "sf_client_id", "sf_cid")
    monkeypatch.setattr(settings, "sf_client_secret", "sf_csec")

    class _FakeResp:
        status_code = 200
        text = "ok"

        def json(self):
            return {
                "access_token": "sf_new_access_token",
                "instance_url": "https://demo-sandbox.my.salesforce.com",
            }

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, data=None):
            assert data["grant_type"] == "refresh_token"
            assert data["refresh_token"] == "sf_refresh_999"
            return _FakeResp()

    import simple_salesforce
    monkeypatch.setattr(httpx, "Client", _FakeClient)
    monkeypatch.setattr(simple_salesforce, "Salesforce", lambda **kw: SimpleNamespace(sf_instance="demo-sandbox.my.salesforce.com", **kw))

    salesforce_service._runtime_instance_url = "https://demo-sandbox.my.salesforce.com"
    salesforce_service._runtime_access_token = "sf_expired_tok"
    salesforce_service._runtime_refresh_token = "sf_refresh_999"
    salesforce_service._runtime_env = "sandbox"

    ok = salesforce_service.connect(force=True)
    assert ok is True
    assert salesforce_service._runtime_access_token == "sf_new_access_token"
    salesforce_service.clear_runtime_oauth()

