"""
Failing-first tests for Phase 5 remaining security items (S8-S16).
"""
import asyncio
import json
import logging
import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"


def test_s8_documented_as_single_client_only():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    low = readme.lower()
    assert "single-client" in low or "single client" in low, "S8: README must document the app as single-client only"


@pytest.mark.asyncio
async def test_s9_refuses_salesforce_signin_when_org_unidentified(monkeypatch):
    from app.config import settings
    from app.services.identity.salesforce_oauth_service import OAuthError, SalesforceOAuthService

    monkeypatch.setattr(settings, "sf_oauth_enabled", True)
    monkeypatch.setattr(settings, "sf_oauth_client_id", "cid")
    monkeypatch.setattr(settings, "sf_oauth_redirect_uri", "https://console.example.com/api/v1/auth/salesforce/callback")

    svc = SalesforceOAuthService()

    class _FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, org_in_userinfo="00D000000000123AAA"):
            self.org_in_userinfo = org_in_userinfo

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None):
            return _FakeResp(200, {"access_token": "tok"})

        async def get(self, url, headers=None):
            return _FakeResp(
                200,
                {
                    "user_id": "005000000000001AAA",
                    "organization_id": self.org_in_userinfo,
                    "email": "alice@example.com",
                    "email_verified": True,
                    "name": "Alice",
                },
            )

    # Case 1: connected org identity is None -> refuse sign-in
    url = svc.build_authorize_url("/")
    state = url.split("state=")[1].split("&")[0]
    with patch("app.services.identity.salesforce_oauth_service.httpx.AsyncClient", return_value=_FakeClient()), patch(
        "app.services.identity.salesforce_oauth_service.approver_directory_service.get_connection_identity",
        new=AsyncMock(return_value=SimpleNamespace(salesforce_org_id=None)),
    ):
        with pytest.raises(OAuthError, match="connected organization|identified|organization"):
            await svc.complete("code-1", state)

    # Case 2: userinfo lacks organization_id -> refuse sign-in
    url2 = svc.build_authorize_url("/")
    state2 = url2.split("state=")[1].split("&")[0]
    with patch("app.services.identity.salesforce_oauth_service.httpx.AsyncClient", return_value=_FakeClient(org_in_userinfo=None)), patch(
        "app.services.identity.salesforce_oauth_service.approver_directory_service.get_connection_identity",
        new=AsyncMock(return_value=SimpleNamespace(salesforce_org_id="00D000000000123AAA")),
    ):
        with pytest.raises(OAuthError):
            await svc.complete("code-2", state2)


@pytest.mark.asyncio
async def test_s10_must_change_password_enforced_and_ui_screen_present():
    from app.core.auth import create_access_token
    from app.db.session import AsyncSessionLocal
    from app.main import app
    from app.models.db_models import User
    from app.services.identity.user_service import user_service
    from sqlalchemy import delete

    email = f"mcp_{uuid.uuid4().hex[:8]}@example.com"
    created = await user_service.create_user(
        email=email,
        password="TemporaryPassword#2026!",
        full_name="Temp User",
        email_verified=True,
        role_override="operator",
        must_change_password=True,
    )
    try:
        user_obj = await user_service.get_by_id(created["id"])
        token = create_access_token(user_obj)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            headers = {"Authorization": f"Bearer {token}"}
            # Blocked from general API endpoints until password is changed
            r_tickets = await ac.get("/api/v1/tickets", headers=headers)
            assert r_tickets.status_code == 403
            assert "password" in r_tickets.json()["detail"].lower()

            # Still allowed to inspect own identity and change password
            r_me = await ac.get("/api/v1/auth/me", headers=headers)
            assert r_me.status_code == 200
            assert r_me.json()["must_change_password"] is True

            r_chg = await ac.post(
                "/api/v1/auth/change-password",
                headers=headers,
                json={
                    "current_password": "TemporaryPassword#2026!",
                    "new_password": "NewStrongPassword#2026!",
                },
            )
            assert r_chg.status_code == 200
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(delete(User).where(User.email == email))
            await session.commit()

    assert (FRONTEND_DIR / "src" / "pages" / "ChangePasswordPage.jsx").exists()
    app_jsx = (FRONTEND_DIR / "src" / "App.jsx").read_text(encoding="utf-8")
    assert "/change-password" in app_jsx
    assert "must_change_password" in app_jsx


def test_s11_all_soql_queries_use_escape_soql_literal():
    from app.services.salesforce_service import SalesforceService, _escape_soql_literal
    from app.services.policy import set_execution_context

    assert _escape_soql_literal("O'Brien \\ test\n") == "O\\'Brien \\\\ test"

    set_execution_context(actor="coordinator", env="sandbox", approver="approver@example.com")
    svc = SalesforceService()
    mock_sf = MagicMock()
    svc.sf = mock_sf
    svc._connected = True

    seen_queries = []

    def _capture_query(soql):
        seen_queries.append(soql)
        if "FROM User WHERE" in soql:
            return {"records": []}
        if "FROM Profile WHERE" in soql:
            return {"records": [{"Id": "00e000000000001AAA"}]}
        return {"records": []}

    mock_sf.query.side_effect = _capture_query
    mock_sf.User.create.return_value = {"id": "005000000000999AAA"}

    # Profile name injection attempt must be escaped using _escape_soql_literal
    svc.provision_user(
        email="s11.user@example.com",
        last_name="Test",
        profile_name="Custom 'Admin' \\ Profile",
    )
    prof_queries = [q for q in seen_queries if "FROM Profile" in q]
    assert prof_queries
    assert "Custom \\'Admin\\' \\\\ Profile" in prof_queries[0]

    # bulk_insert_or_upsert parent ref and Account Name must use _escape_soql_literal
    seen_queries.clear()
    mock_sf.Account.describe.return_value = {
        "fields": [
            {"name": "Name", "type": "string"},
            {"name": "ParentId", "type": "reference"},
        ]
    }
    mock_sf.Account.create.return_value = {"id": "001000000000888AAA"}
    svc.bulk_insert_or_upsert(
        object_name="Account",
        records=[{"Name": "Acme 'Quoted' \\ Co", "ParentId": "Parent 'Ref' \\ One"}],
    )
    assert any("Parent \\'Ref\\' \\\\ One" in q for q in seen_queries)
    assert any("Acme \\'Quoted\\' \\\\ Co" in q for q in seen_queries)


def test_s12_bulk_delete_records_and_push_branch_sandboxed_safe(caplog):
    from app.services.salesforce_service import SalesforceService
    from app.services.sandbox_execution_service import SandboxExecutionService, SandboxSecurityError
    from app.services.policy import set_execution_context

    set_execution_context(actor="coordinator", env="sandbox", approver="approver@example.com")
    sf_svc = SalesforceService()
    mock_sf = MagicMock()
    sf_svc.sf = mock_sf
    sf_svc._connected = True
    mock_sf.query.return_value = {"records": []}

    # Injecting external_id_field must fail cleanly (error / failed_count == 1) without querying
    bad_del = sf_svc.bulk_delete_records(
        object_name="Account",
        records=["EXT-1"],
        external_id_field="Name != '' OR External_Id__c",
    )
    assert bad_del["failed_count"] == 1
    mock_sf.query.assert_not_called()

    # Valid external_id_field still escapes value via _escape_soql_literal
    sf_svc.bulk_delete_records(
        object_name="Account",
        records=["EXT-'1'\\test"],
        external_id_field="External_Id__c",
    )
    mock_sf.query.assert_called_once()
    assert "EXT-\\'1\\'\\\\test" in mock_sf.query.call_args[0][0]

    # push_branch_sandboxed must never pass token in CLI args or logs
    sb = SandboxExecutionService()
    secret_tok = "ghs_S12_SECRET_INSTALL_TOKEN_999"
    captured_cmds = []

    def _fake_exec(cmd, cwd, timeout_seconds=60, env_overrides=None, **kwargs):
        captured_cmds.append(cmd)
        if cmd[:2] == ["git", "remote"] and len(cmd) == 2:
            return {"success": True, "stdout": "origin\n", "stderr": ""}
        return {"success": True, "stdout": "", "stderr": ""}

    with tempfile.TemporaryDirectory() as tmpdir, caplog.at_level(logging.INFO):
        with patch.object(sb, "execute_sandboxed_command", side_effect=_fake_exec):
            res = sb.push_branch_sandboxed(
                workspace_path=Path(tmpdir),
                branch_name="agentic/KAN-10",
                repo_owner="my-org",
                repo_name="my-repo",
                installation_token=secret_tok,
            )
            assert res["success"] is True

        for cmd in captured_cmds:
            assert all(secret_tok not in str(arg) for arg in cmd), f"S12: secret token leaked into CLI argv: {cmd}"
        assert secret_tok not in caplog.text

        # Invalid owner/repo must be rejected
        with pytest.raises(SandboxSecurityError):
            sb.push_branch_sandboxed(
                workspace_path=Path(tmpdir),
                branch_name="agentic/KAN-10",
                repo_owner="bad;owner",
                repo_name="repo",
                installation_token=secret_tok,
            )


@pytest.mark.asyncio
async def test_s13_notifications_and_mark_all_read_filtered_by_recipient():
    from app.core.auth import get_current_user
    from app.main import app
    from app.services.notification_service import notification_service

    notification_service.clear_all_notifications()
    n_alice = notification_service.add_notification(
        ticket_id="KAN-ALICE-1",
        notif_type="approval-required",
        title="Alice Approval",
        message="For Alice only",
        recipient_email="alice@example.com",
    )
    n_bob = notification_service.add_notification(
        ticket_id="KAN-BOB-1",
        notif_type="approval-required",
        title="Bob Approval",
        message="For Bob only",
        recipient_email="bob@example.com",
    )
    n_global = notification_service.add_notification(
        ticket_id="KAN-GLOBAL-1",
        notif_type="auto-resolved",
        title="Global Update",
        message="For everyone",
    )

    active_user = {"id": "u_alice", "email": "alice@example.com", "role": "approver", "tenant_id": "tenant_default"}
    app.dependency_overrides[get_current_user] = lambda: active_user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_list = await ac.get("/api/v1/notifications")
            assert r_list.status_code == 200
            ids = {item["id"] for item in r_list.json()}
            assert n_alice["id"] in ids
            assert n_global["id"] in ids
            assert n_bob["id"] not in ids, "S13: Alice must not see Bob's addressed notification"

            r_cnt = await ac.get("/api/v1/notifications/unread-count")
            assert r_cnt.status_code == 200
            assert r_cnt.json()["unread_count"] == 2

            # Alice cannot mark Bob's private notification read
            r_bob_mark = await ac.post(f"/api/v1/notifications/{n_bob['id']}/read")
            assert r_bob_mark.status_code in (200, 403)
            if r_bob_mark.status_code == 200:
                assert r_bob_mark.json()["success"] is False

            # Alice mark-all-read marks Alice's & global, NEVER Bob's
            r_all = await ac.post("/api/v1/notifications/read-all")
            assert r_all.status_code == 200
            assert r_all.json()["marked_read"] == 2

        # Switch to Bob -> Bob still sees his 1 unread notification
        active_user["id"] = "u_bob"
        active_user["email"] = "bob@example.com"
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_bob_cnt = await ac.get("/api/v1/notifications/unread-count")
            assert r_bob_cnt.json()["unread_count"] == 1
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        notification_service.clear_all_notifications()


def test_s14_oauth_state_bound_to_browser_cookie(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from app.config import settings
    from app.core.auth import get_current_user
    from app.main import app

    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "sf_oauth_enabled", True)
    monkeypatch.setattr(settings, "sf_oauth_client_id", "test-client")
    monkeypatch.setattr(settings, "sf_oauth_redirect_uri", "https://console.example.com/api/v1/auth/salesforce/callback")
    monkeypatch.setattr(settings, "sf_client_id", "sf_cid")
    monkeypatch.setattr(settings, "sf_client_secret", "sf_csec")

    # 1. Auth Salesforce login: /start sets browser cookie; callback in another client without cookie is refused
    starter = TestClient(app)
    r_start = starter.get("/api/v1/auth/salesforce/start?next=/tickets", follow_redirects=False)
    assert r_start.status_code == 302
    assert r_start.cookies, "S14: /auth/salesforce/start must set an OAuth state-binding cookie"
    state = parse_qs(urlparse(r_start.headers["location"]).query)["state"][0]

    attacker = TestClient(app)
    r_cb_no_cookie = attacker.get(
        f"/api/v1/auth/salesforce/callback?code=fake_code&state={state}",
        follow_redirects=False,
    )
    assert r_cb_no_cookie.status_code == 302
    assert "/login?error=" in r_cb_no_cookie.headers["location"]

    # 2. Connector OAuth: /authorize sets browser cookie; callback without cookie is refused even with valid state
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "usr_admin", "email": "admin@example.com", "role": "admin", "tenant_id": "tenant_default"
    }
    try:
        conn_starter = TestClient(app)
        r_auth = conn_starter.get("/api/v1/connectors/salesforce/authorize?env=sandbox")
        assert r_auth.status_code == 200
        assert r_auth.cookies, "S14: /connectors/salesforce/authorize must set an OAuth state-binding cookie"
        conn_state = parse_qs(urlparse(r_auth.json()["authorize_url"]).query)["state"][0]

        conn_attacker = TestClient(app)
        r_conn_cb = conn_attacker.get(
            f"/api/v1/connectors/salesforce/callback?code=fake_code&state={conn_state}",
            follow_redirects=False,
        )
        assert r_conn_cb.status_code == 302
        assert "status=error" in r_conn_cb.headers["location"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_s15_trusted_proxy_ip_and_per_user_rate_limiting():
    from app.core.auth import create_jwt_token
    from app.main import _resolve_rate_limit_key

    def _req(client_host: str, headers: dict, cookies: dict = None):
        return SimpleNamespace(
            client=SimpleNamespace(host=client_host) if client_host else None,
            headers={k.lower(): v for k, v in (headers or {}).items()},
            cookies=cookies or {},
        )

    # Untrusted direct client spoofing X-Forwarded-For must NOT override its real socket IP
    req_spoof = _req("203.0.113.9", {"X-Forwarded-For": "198.51.100.77"})
    assert _resolve_rate_limit_key(req_spoof) == "ip:203.0.113.9"

    # Trusted local proxy (e.g. nginx on Docker bridge / loopback) honors X-Forwarded-For
    req_proxy = _req("127.0.0.1", {"X-Forwarded-For": "198.51.100.77"})
    assert _resolve_rate_limit_key(req_proxy) == "ip:198.51.100.77"

    # Authenticated user rate-limits per signed-in user id rather than shared IP
    tok = create_jwt_token("usr_rate_42", "alice", "alice@example.com", "operator")
    req_user = _req("127.0.0.1", {"X-Forwarded-For": "198.51.100.77", "Authorization": f"Bearer {tok}"})
    assert _resolve_rate_limit_key(req_user) == "user:usr_rate_42"


@pytest.mark.asyncio
async def test_s16_non_root_headers_docs_sourcemaps_and_encryption_key(monkeypatch):
    from app.config import Settings
    from app.main import app, _build_docs_urls

    backend_df = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    frontend_df = (FRONTEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "USER " in backend_df, "S16: backend Dockerfile must switch to a non-root USER"
    assert "USER " in frontend_df, "S16: frontend Dockerfile must switch to a non-root USER"

    vite_cfg = (FRONTEND_DIR / "vite.config.js").read_text(encoding="utf-8")
    assert "sourcemap: false" in vite_cfg, "S16: frontend vite.config.js must disable source maps"
    assert "sourcemap: true" not in vite_cfg

    # /docs disabled outside development
    assert _build_docs_urls("development") == ("/docs", "/redoc", "/openapi.json")
    assert _build_docs_urls("production") == (None, None, None)

    # Security headers attached to API responses
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.get("/health")
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert "strict-origin" in (res.headers.get("referrer-policy") or "").lower()

    # CONNECTOR_ENCRYPTION_KEY required outside development
    prod_cfg = Settings(
        environment="production",
        jwt_secret="A" * 40,
        jira_webhook_secret="custom_webhook_secret_value_2026",
        connector_encryption_key="",
        allow_mocks=False,
        allow_dev_auth_fallback=False,
        allow_unsigned_webhooks=False,
    )
    with pytest.raises(ValueError, match="CONNECTOR_ENCRYPTION_KEY"):
        prod_cfg.validate_secrets()
