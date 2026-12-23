"""
Regression tests for C6 (ALLOW_DEV_AUTH_FALLBACK safety & loopback binding):
1. ALLOW_DEV_AUTH_FALLBACK defaults to False and BACKEND_HOST defaults to 127.0.0.1.
2. validate_secrets rejects ALLOW_DEV_AUTH_FALLBACK=True outside localhost/development.
3. get_current_user never grants admin via dev fallback on non-local / public requests.
4. docker-compose.yml binds the development backend port to 127.0.0.1 and .env.example keeps safe defaults.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import HTTPException

from app.config import Settings, settings
from app.core.auth import get_current_user


def _fake_request(host="localhost:8001", client_host="127.0.0.1", headers=None):
    hdrs = {"host": host}
    if headers:
        hdrs.update(headers)
    return SimpleNamespace(
        cookies={},
        headers=hdrs,
        client=SimpleNamespace(host=client_host) if client_host else None,
    )


def test_defaults_safe_for_dev_auth_and_backend_host(monkeypatch):
    monkeypatch.delenv("ALLOW_DEV_AUTH_FALLBACK", raising=False)
    monkeypatch.delenv("BACKEND_HOST", raising=False)
    s = Settings()
    assert s.allow_dev_auth_fallback is False
    assert s.backend_host == "127.0.0.1"


def test_validate_secrets_blocks_dev_auth_fallback_on_public_url(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("ALLOW_DEV_AUTH_FALLBACK", "true")
    monkeypatch.setenv("AMS_PUBLIC_URL", "https://demo.company.com")
    s = Settings()
    with pytest.raises(ValueError, match="ALLOW_DEV_AUTH_FALLBACK"):
        s.validate_secrets()


def test_get_current_user_blocks_dev_fallback_on_public_server_signals(monkeypatch):
    monkeypatch.setattr(settings, "allow_dev_auth_fallback", True)

    # 1. Public server AMS_PUBLIC_URL even in development
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "ams_public_url", "https://demo.example.com")
    with pytest.raises(HTTPException) as exc1:
        asyncio.run(get_current_user(_fake_request(), bearer=None))
    assert exc1.value.status_code == 401

    # 2. Public Host / X-Forwarded-Host header
    monkeypatch.setattr(settings, "ams_public_url", "http://localhost:3001")
    with pytest.raises(HTTPException) as exc2:
        asyncio.run(get_current_user(_fake_request(host="app.example.com"), bearer=None))
    assert exc2.value.status_code == 401

    with pytest.raises(HTTPException) as exc3:
        asyncio.run(
            get_current_user(
                _fake_request(headers={"x-forwarded-host": "public.example.com"}),
                bearer=None,
            )
        )
    assert exc3.value.status_code == 401

    # 3. Public client IP or public X-Forwarded-For
    with pytest.raises(HTTPException) as exc4:
        asyncio.run(get_current_user(_fake_request(client_host="203.0.113.10"), bearer=None))
    assert exc4.value.status_code == 401

    with pytest.raises(HTTPException) as exc5:
        asyncio.run(
            get_current_user(
                _fake_request(headers={"x-forwarded-for": "198.51.100.7"}),
                bearer=None,
            )
        )
    assert exc5.value.status_code == 401

    # 4. Non-development environment never grants admin
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(HTTPException) as exc6:
        asyncio.run(get_current_user(_fake_request(), bearer=None))
    assert exc6.value.status_code == 401


def test_compose_and_env_example_bind_loopback_and_disable_dev_fallback():
    repo_root = Path(__file__).resolve().parents[2]
    compose_text = (repo_root / "docker-compose.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:8001:8000"' in compose_text

    env_example = (repo_root / "backend" / ".env.example").read_text(encoding="utf-8")
    assert "ALLOW_DEV_AUTH_FALLBACK=false" in env_example
    assert "BACKEND_HOST=127.0.0.1" in env_example
