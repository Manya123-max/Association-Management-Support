"""
Failing-first tests for Phase 6 (EC2 production deployment, HTTPS/Caddy, health & startup,
Qdrant-optional system health, secrets/backup scripts, first admin bootstrap, DEPLOY.md).
"""
import os
import subprocess
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from httpx import ASGITransport, AsyncClient


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"


def test_p6_compose_prod_and_caddy_hardening():
    compose_path = REPO_ROOT / "docker-compose.prod.yml"
    caddy_path = REPO_ROOT / "deploy" / "Caddyfile"
    assert compose_path.exists(), "P6-1: docker-compose.prod.yml must exist"
    assert caddy_path.exists(), "P6-2: deploy/Caddyfile must exist"

    data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = data.get("services") or {}

    assert "qdrant" not in services, "P6-1: production compose must not run Qdrant"
    for req_svc in ("caddy", "cms-frontend", "cms-backend", "cms-db", "redis"):
        assert req_svc in services, f"P6-1: missing service {req_svc}"
        assert services[req_svc].get("restart") in ("unless-stopped", "always")

    # Only ports 80 and 443 may be published publicly on Caddy; no ports on internal services
    assert set(services["caddy"].get("ports") or []) == {"80:80", "443:443"}
    for internal_svc in ("cms-frontend", "cms-backend", "cms-db", "redis"):
        assert not services[internal_svc].get("ports"), f"P6-1: {internal_svc} must not expose host ports in prod"

    # No source mounts in backend/frontend production containers
    backend_vols = [str(v) for v in (services["cms-backend"].get("volumes") or [])]
    frontend_vols = [str(v) for v in (services["cms-frontend"].get("volumes") or [])]
    assert not any("./backend" in v or "./frontend" in v for v in backend_vols + frontend_vols)

    # Required production environment flags
    backend_env = services["cms-backend"].get("environment") or []
    env_text = "\n".join(str(e) for e in backend_env) if isinstance(backend_env, list) else str(backend_env)
    assert "ENVIRONMENT=production" in env_text
    assert "ALLOW_MOCKS=false" in env_text
    assert "ALLOW_DEV_AUTH_FALLBACK=false" in env_text
    assert "QDRANT_ENABLED=false" in env_text

    # Persistent volumes declared
    top_vols = data.get("volumes") or {}
    for vol_name in ("postgres_data", "redis_data", "cms_data", "caddy_data"):
        assert vol_name in top_vols

    # Caddy unbuffered SSE + API proxy
    caddy_txt = caddy_path.read_text(encoding="utf-8")
    assert "flush_interval -1" in caddy_txt, "P6-2: Caddy must keep live SSE event stream unbuffered"
    assert "/api/*" in caddy_txt
    assert "cms-backend:8000" in caddy_txt
    assert "cms-frontend:80" in caddy_txt


def test_p6_configurable_urls_and_redirects(monkeypatch):
    from app.config import Settings
    from app.services.identity.salesforce_oauth_service import SalesforceOAuthService

    cfg = Settings(
        ams_public_url="https://ams.acme.example.com",
        approval_console_base_url="https://ams.acme.example.com",
        allowed_origins="https://ams.acme.example.com,https://admin.acme.example.com",
        sf_oauth_enabled=True,
        sf_oauth_client_id="cid_prod",
        sf_oauth_redirect_uri="",
        sf_redirect_uri="",
        jira_redirect_uri="",
    )
    assert cfg.resolved_sf_oauth_redirect_uri == "https://ams.acme.example.com/api/v1/auth/salesforce/callback"
    assert cfg.resolved_sf_redirect_uri == "https://ams.acme.example.com/api/v1/connectors/salesforce/callback"
    assert cfg.resolved_jira_redirect_uri == "https://ams.acme.example.com/api/v1/connectors/jira/callback"
    assert cfg.allowed_origins_list == ["https://ams.acme.example.com", "https://admin.acme.example.com"]

    from app.services.identity import salesforce_oauth_service as sfo_mod
    monkeypatch.setattr(sfo_mod, "settings", cfg)
    oauth = SalesforceOAuthService()
    auth_url = oauth.build_authorize_url("/tickets")
    assert "https%3A%2F%2Fams.acme.example.com%2Fapi%2Fv1%2Fauth%2Fsalesforce%2Fcallback" in auth_url


@pytest.mark.asyncio
async def test_p6_health_checks_postgres_and_redis_and_startup_requires_db():
    from app.main import app, _verify_database_on_startup

    # Healthy when both Postgres and Redis succeed
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        ok_res = await ac.get("/health")
    assert ok_res.status_code == 200, ok_res.json()
    body = ok_res.json()
    assert body["status"] == "healthy"
    assert body["checks"]["database"]["status"] == "healthy"
    assert body["checks"]["redis"]["status"] == "healthy"

    # Unhealthy (503) when Redis fails
    with patch("app.main._check_redis_health", new=AsyncMock(return_value={"status": "unhealthy", "detail": "down"})):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            bad_redis = await ac.get("/health")
    assert bad_redis.status_code == 503
    assert bad_redis.json()["status"] == "unhealthy"

    # Unhealthy (503) when Postgres fails
    with patch("app.main._check_database_health", new=AsyncMock(return_value={"status": "unhealthy", "detail": "down"})):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            bad_db = await ac.get("/health")
    assert bad_db.status_code == 503
    assert bad_db.json()["status"] == "unhealthy"

    # Startup check fails loudly when database cannot be reached
    broken_engine = MagicMock()
    broken_engine.connect.side_effect = RuntimeError("connection refused")
    with pytest.raises(RuntimeError, match="connection refused"):
        await _verify_database_on_startup(engine=broken_engine, max_attempts=1, delay_seconds=0)


@pytest.mark.asyncio
async def test_p6_system_health_without_qdrant_not_an_error(monkeypatch):
    from app.config import settings
    from app.core.auth import get_current_user
    from app.main import app

    monkeypatch.setattr(settings, "qdrant_enabled", False)
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "u1", "email": "admin@example.com", "role": "admin", "tenant_id": "tenant_default"
    }
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/api/v1/analytics/health")
        assert res.status_code == 200
        data = res.json()
        assert data["overall_status"] == "operational"
        q_svc = data["services"]["qdrant"]
        assert q_svc["status"] == "disabled"
        assert "error" not in q_svc["status"].lower()
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    dash_src = (FRONTEND_DIR / "src" / "pages" / "DashboardPage.jsx").read_text(encoding="utf-8")
    assert "disabled" in dash_src, "P6-7: DashboardPage must handle disabled optional Qdrant without error badge"


def test_p6_aws_secrets_backup_restore_scripts_and_deploy_doc():
    for rel in ("scripts/load-secrets.sh", "scripts/backup-to-s3.sh", "scripts/restore-from-s3.sh", "DEPLOY.md"):
        p = REPO_ROOT / rel
        assert p.exists(), f"P6: missing required file {rel}"
        if rel.endswith(".sh"):
            chk = subprocess.run(["sh", "-n", str(p)], capture_output=True, text=True)
            assert chk.returncode == 0, f"Shell syntax error in {rel}: {chk.stderr}"

    deploy_txt = (REPO_ROOT / "DEPLOY.md").read_text(encoding="utf-8")
    assert "docker-compose.prod.yml" in deploy_txt
    assert "Secrets Manager" in deploy_txt or "load-secrets.sh" in deploy_txt
    assert "create_admin" in deploy_txt
    assert "restore-from-s3.sh" in deploy_txt


@pytest.mark.asyncio
async def test_p6_create_first_admin_cli(monkeypatch):
    from app.config import settings
    from app.db.session import AsyncSessionLocal
    from app.models.db_models import User
    from app.services.identity.create_admin import create_admin_account
    from sqlalchemy import delete

    monkeypatch.setattr(settings, "auth_allow_self_signup", False)
    monkeypatch.setattr(settings, "allow_dev_auth_fallback", False)

    email = f"first.admin.{uuid.uuid4().hex[:6]}@example.com"
    try:
        res = await create_admin_account(
            email=email,
            full_name="First Admin",
            password="InitialStrongPassword#2026!",
            require_password_change=True,
        )
        assert res["email"] == email
        assert res["role"] == "admin"
        assert res["must_change_password"] is True
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(delete(User).where(User.email == email))
            await session.commit()
