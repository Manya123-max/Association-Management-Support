"""
Regression tests for S5 (Reject known default secrets in EVERY environment):
1. Known default webhook, Postgres, Redis, and JWT secrets are rejected in both
   development and production environments.
2. Known default passwords embedded in DATABASE_URL / REDIS_URL are rejected.
3. db/session.py does not hardcode cms_postgres_password_secure_2026 as a default fallback.
"""

from pathlib import Path
import pytest
from app.config import Settings


@pytest.mark.parametrize("env_name", ["development", "staging", "production"])
@pytest.mark.parametrize(
    "field_name,bad_value",
    [
        ("jira_webhook_secret", "cms_webhook_secret_secure_2026"),
        ("jira_webhook_secret", "nexusops_jira_webhook_secret_2026"),
        ("jira_webhook_secret", "your_jira_webhook_hmac_secret_here"),
        ("github_webhook_secret", "ams_github_webhook_secret_2026"),
        ("github_webhook_secret", "cms_webhook_secret_secure_2026"),
        ("postgres_password", "cms_password"),
        ("postgres_password", "cms_postgres_password_secure_2026"),
        ("postgres_password", "your_postgres_password_here"),
        ("redis_password", "cms_redis_password"),
        ("redis_password", "cms_redis_password_secure_2026"),
        ("redis_password", "your_redis_password_here"),
        ("jwt_secret", "nexusops_secure_jwt_secret_key_2026"),
        ("jwt_secret", "your_jwt_secret_key_change_in_production"),
    ],
)
def test_known_default_secrets_rejected_in_every_environment(monkeypatch, env_name, field_name, bad_value):
    monkeypatch.setenv("ENVIRONMENT", env_name)
    # Supply strong non-default baselines for other checked fields
    monkeypatch.setenv("JWT_SECRET", "custom_strong_test_jwt_secret_at_least_32_chars_ok")
    monkeypatch.setenv("JIRA_WEBHOOK_SECRET", "custom_strong_jira_webhook_secret_value")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "custom_strong_github_webhook_secret_value")
    monkeypatch.setenv("POSTGRES_PASSWORD", "custom_strong_postgres_password_value")
    monkeypatch.setenv("REDIS_PASSWORD", "custom_strong_redis_password_value")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "")

    env_map = {
        "jira_webhook_secret": "JIRA_WEBHOOK_SECRET",
        "github_webhook_secret": "GITHUB_WEBHOOK_SECRET",
        "postgres_password": "POSTGRES_PASSWORD",
        "redis_password": "REDIS_PASSWORD",
        "jwt_secret": "JWT_SECRET",
    }
    monkeypatch.setenv(env_map[field_name], bad_value)

    s = Settings()
    with pytest.raises(ValueError, match="SECURITY BLOCKER"):
        s.validate_secrets()


def test_default_postgres_and_redis_passwords_rejected_in_urls(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("POSTGRES_PASSWORD", "custom_strong_postgres_password_value")
    monkeypatch.setenv("REDIS_PASSWORD", "custom_strong_redis_password_value")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://cms_user:cms_postgres_password_secure_2026@localhost:5434/cms_db")
    with pytest.raises(ValueError, match="SECURITY BLOCKER"):
        Settings().validate_secrets()

    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "redis://:cms_redis_password_secure_2026@localhost:6379/0")
    with pytest.raises(ValueError, match="SECURITY BLOCKER"):
        Settings().validate_secrets()


def test_session_py_has_no_hardcoded_default_postgres_password():
    session_src = (
        Path(__file__).resolve().parents[1] / "app" / "db" / "session.py"
    ).read_text(encoding="utf-8")
    assert "cms_postgres_password_secure_2026" not in session_src
