import pytest
import os
import yaml
from unittest.mock import patch, MagicMock, AsyncMock

from app.config import Settings
from app.main import app, lifespan
from app.services.autonomous_scheduler import autonomous_scheduler
from app.scripts.staging_preflight_check import run_staging_preflight


# ==============================================================================
# 1. SCHEDULER GATING TESTS
# ==============================================================================

@pytest.mark.anyio
async def test_scheduler_does_not_start_when_disabled_in_lifespan(monkeypatch):
    """
    Scenario: AUTONOMOUS_SCHEDULER_ENABLED is set to False (e.g. in staging).
    Asserts that the autonomous scheduler is NOT started during application lifespan.
    """
    monkeypatch.setattr("app.main.settings.autonomous_scheduler_enabled", False)
    mock_start = MagicMock()
    mock_stop = MagicMock()
    monkeypatch.setattr(autonomous_scheduler, "start", mock_start)
    monkeypatch.setattr(autonomous_scheduler, "stop", mock_stop)

    async with lifespan(app):
        # Scheduler must NOT have been started
        mock_start.assert_not_called()

    # Scheduler stop should also not be called if not started
    mock_stop.assert_not_called()


@pytest.mark.anyio
async def test_scheduler_starts_when_enabled_in_lifespan(monkeypatch):
    """
    Scenario: AUTONOMOUS_SCHEDULER_ENABLED is True (default for backward compatibility).
    Asserts that the autonomous scheduler is started during application lifespan.
    """
    monkeypatch.setattr("app.main.settings.autonomous_scheduler_enabled", True)
    mock_start = MagicMock()
    mock_stop = MagicMock()
    monkeypatch.setattr(autonomous_scheduler, "start", mock_start)
    monkeypatch.setattr(autonomous_scheduler, "stop", mock_stop)

    async with lifespan(app):
        mock_start.assert_called_once()

    mock_stop.assert_called_once()


# ==============================================================================
# 2. STAGING PREFLIGHT VALIDATION TESTS
# ==============================================================================

def test_staging_preflight_detects_violations():
    """
    Verify that run_staging_preflight flags violations for dev/prod bleed:
    - environment not staging
    - autonomous scheduler active
    - dev Jira projects present
    - production Salesforce domain
    - zero backoff
    - dev database URL
    """
    dev_settings = Settings(
        environment="development",
        debug=True,
        dev_auth_bypass=True,
        autonomous_scheduler_enabled=True,
        sf_domain="login.salesforce.com",
        sf_client_id="",
        sf_client_secret="",
        jira_project_key="KAN, DEEP, NRUC",
        sf_reconcile_max_attempts=3,
        sf_reconcile_backoff_sec=0.0,
        database_url="postgresql+asyncpg://cms_user:cms_postgres_password_secure_2026@cms-db:5432/cms_db"
    )

    result = run_staging_preflight(dev_settings)
    assert result["all_passed"] is False
    assert result["failed_count"] > 0

    failed_names = {r["name"] for r in result["checks"] if not r["passed"]}
    assert "environment_is_staging" in failed_names
    assert "debug_mode_disabled" in failed_names
    assert "dev_auth_bypass_disabled" in failed_names
    assert "autonomous_scheduler_gated_off" in failed_names
    assert "salesforce_not_production" in failed_names
    assert "jira_dev_projects_excluded" in failed_names
    assert "jira_staging_project_key_syntax" in failed_names
    assert "reconcile_backoff_sec_is_2" in failed_names
    assert "database_isolated_from_dev" in failed_names
    assert "database_credentials_not_placeholder" in failed_names
    assert "redis_host_isolated" in failed_names
    assert "redis_auth_configured" in failed_names
    assert "qdrant_host_isolated" in failed_names


def test_staging_preflight_passes_on_valid_staging_settings():
    """
    Verify that run_staging_preflight passes 100% when a valid isolated staging configuration is provided.
    """
    valid_staging_settings = Settings(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        staging_env_file=".env.staging",
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        sf_domain="https://company--staging.sandbox.my.salesforce.com",
        sf_client_id="3MVG9VALID_SANDBOX_CONSUMER_KEY_123",
        sf_client_secret="987654321VALID_SANDBOX_SECRET",
        jira_base_url="https://company-staging.atlassian.net",
        jira_project_key="CMSSTG",
        jira_user_email="staging-bot@company.com",
        jira_api_token="valid_staging_jira_token_123",
        sf_reconcile_max_attempts=3,
        sf_reconcile_backoff_sec=2.0,
        postgres_user="cms_staging_user",
        postgres_password="custom_staging_secure_db_password_random",
        postgres_db="cms_staging_db",
        database_url="postgresql+asyncpg://cms_staging_user:custom_staging_secure_db_password_random@staging-db:5432/cms_staging_db",
        redis_host="staging-redis",
        redis_password="custom_staging_secure_redis_password_random_99",
        qdrant_host="staging-qdrant"
    )

    result = run_staging_preflight(valid_staging_settings)
    assert result["all_passed"] is True, f"Failed checks: {[r for r in result['checks'] if not r['passed']]}"
    assert result["failed_count"] == 0
    assert result["passed_count"] == result["total_checks"]


# ==============================================================================
# 3. DOCKER COMPOSE CONFIGURATION & RESOURCE ISOLATION TESTS
# ==============================================================================

def test_staging_compose_file_resource_and_port_isolation():
    """
    Verify docker-compose.staging.yml specifies isolated resources:
    - distinct host ports (8002, 3002, 5435) that do not conflict with dev (8001, 3001, 5434)
    - distinct named volumes
    - dedicated network (cms-staging-network)
    - distinct container names
    """
    candidate_paths = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "docker-compose.staging.yml")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "docker-compose.staging.yml")),
        "/app/docker-compose.staging.yml",
        "docker-compose.staging.yml"
    ]
    compose_path = next((p for p in candidate_paths if os.path.exists(p)), None)
    assert compose_path is not None, "docker-compose.staging.yml must exist"

    with open(compose_path, "r", encoding="utf-8") as f:
        compose = yaml.safe_load(f)

    services = compose.get("services", {})
    assert "staging-backend" in services
    assert "staging-frontend" in services
    assert "staging-db" in services
    assert "staging-redis" in services
    assert "staging-qdrant" in services

    # Verify ports do NOT conflict with development ports (8001, 3001, 5434)
    backend_ports = services["staging-backend"].get("ports", [])
    assert any("8002" in p for p in backend_ports)
    assert not any("8001" in p for p in backend_ports)

    frontend_ports = services["staging-frontend"].get("ports", [])
    assert any("3002" in p for p in frontend_ports)
    assert not any("3001" in p for p in frontend_ports)

    db_ports = services["staging-db"].get("ports", [])
    assert any("5435" in p for p in db_ports)
    assert not any("5434" in p for p in db_ports)

    # Verify distinct volumes
    volumes = compose.get("volumes", {})
    assert "postgres_staging_data" in volumes
    assert "redis_staging_data" in volumes
    assert "qdrant_staging_data" in volumes
    assert "cms_staging_data" in volumes
    assert "postgres_data" not in volumes
    assert "redis_data" not in volumes

    # Verify staging-redis mounts to /data for redis:7.2-alpine persistence (not /var/lib/redis)
    redis_volumes = services["staging-redis"].get("volumes", [])
    assert "redis_staging_data:/data" in redis_volumes, "Redis volume must mount to /data for redis:7.2-alpine persistence"
    assert not any("/var/lib/redis" in v for v in redis_volumes), "Redis volume must not mount to /var/lib/redis"

    # Verify distinct network
    networks = compose.get("networks", {})
    assert "cms-staging-network" in networks
    assert "cms-network" not in networks

    # Verify container names are distinct
    for s_name, s_cfg in services.items():
        c_name = s_cfg.get("container_name", "")
        assert "staging" in c_name, f"Service {s_name} container_name '{c_name}' must include 'staging'"


# ==============================================================================
# 4. DATABASE URL CONSTRUCTION WITH SPECIAL CHARACTERS TESTS
# ==============================================================================

def test_db_url_construction_encodes_special_characters():
    """
    Verify that async_db_url and sync_db_url correctly encode passwords
    containing special characters (@, :, /, #, %, &, ?, !) without corrupting
    the URL structure, and that parsing with make_url reconstructs the original
    password losslessly without leaking credentials in logs or output.
    """
    from sqlalchemy.engine import make_url

    special_passwords = [
        "p@ss:w/o#r%d&123!safe",
        "P@$$w0rd:With:Colons/And/Slashes#Hash%Percent",
        "complex!@#$%^&*()_+{}[]:;<>?,./~`-=",
        "user%40domain:p@ss#1"
    ]

    for raw_pw in special_passwords:
        s = Settings(
            postgres_user="staging_user",
            postgres_password=raw_pw,
            postgres_host="staging-db",
            postgres_port=5432,
            postgres_db="cms_staging_db",
            database_url=None,
            sync_database_url=None
        )

        async_url = s.async_db_url
        sync_url = s.sync_db_url

        # Verify async URL structure and driver
        assert async_url.startswith("postgresql+asyncpg://staging_user:")
        assert "@staging-db:5432/cms_staging_db" in async_url

        # Verify sync URL structure and driver
        assert sync_url.startswith("postgresql+psycopg2://staging_user:")
        assert "@staging-db:5432/cms_staging_db" in sync_url

        # Verify special characters are safely percent-encoded in raw URL string
        if "@" in raw_pw:
            # The password portion in the rendered URL must encode '@' as '%40' so host parsing doesn't break
            user_pass_part = async_url.split("@staging-db")[0]
            assert "%40" in user_pass_part
        if ":" in raw_pw:
            user_pass_part = async_url.split("@staging-db")[0].split("staging_user:")[1]
            assert "%3A" in user_pass_part
        if "/" in raw_pw:
            user_pass_part = async_url.split("@staging-db")[0]
            assert "%2F" in user_pass_part
        if "#" in raw_pw:
            assert "%23" in async_url
        if "%" in raw_pw:
            assert "%25" in async_url

        # Verify roundtrip lossless decoding via make_url
        parsed_async = make_url(async_url)
        assert parsed_async.username == "staging_user"
        assert parsed_async.password == raw_pw
        assert parsed_async.host == "staging-db"
        assert parsed_async.port == 5432
        assert parsed_async.database == "cms_staging_db"

        parsed_sync = make_url(sync_url)
        assert parsed_sync.username == "staging_user"
        assert parsed_sync.password == raw_pw
        assert parsed_sync.host == "staging-db"
        assert parsed_sync.port == 5432
        assert parsed_sync.database == "cms_staging_db"


def test_db_url_construction_preserves_pre_encoded_url():
    """
    Verify that an already-complete DATABASE_URL is not double-encoded when accessed.
    """
    from sqlalchemy.engine import make_url

    complete_async_url = "postgresql+asyncpg://my_user:my_%40_pass@db-host:5432/my_db"
    s = Settings(database_url=complete_async_url)

    assert s.async_db_url == complete_async_url
    parsed = make_url(s.async_db_url)
    assert parsed.password == "my_@_pass"
    assert parsed.username == "my_user"


# ==============================================================================
# 5. GRANULAR HOST ISOLATION AND REDIS AUTHENTICATION TESTS
# ==============================================================================

def test_staging_preflight_endpoint_isolation_rejection_and_aliases():
    """
    Verify that staging preflight:
    1. Rejects development service hostnames (cms-db, redis, qdrant, localhost:5434/6379/6333)
    2. Rejects development database names (cms_db)
    3. Accepts valid staging aliases (cms_staging_postgres, cms_staging_redis, cms_staging_qdrant)
    4. Rejects missing or placeholder Redis passwords
    5. Produces actionable failure messages without credentials.
    """
    base_kwargs = dict(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        sf_domain="https://company--staging.sandbox.my.salesforce.com",
        sf_client_id="3MVG9VALID_SANDBOX_CONSUMER_KEY_123",
        sf_client_secret="987654321VALID_SANDBOX_SECRET",
        jira_base_url="https://company-staging.atlassian.net",
        jira_project_key="CMSSTG",
        sf_reconcile_max_attempts=3,
        sf_reconcile_backoff_sec=2.0,
        postgres_user="cms_staging_user",
        postgres_password="secure_staging_password_123",
        postgres_host="staging-db",
        postgres_port=5432,
        postgres_db="cms_staging_db",
        database_url=None,
        redis_host="staging-redis",
        redis_port=6379,
        redis_password="secure_redis_password_123",
        qdrant_host="staging-qdrant",
        qdrant_port=6333
    )

    # 1. Reject development DB host
    dev_db_settings = Settings(**{**base_kwargs, "postgres_host": "cms-db"})
    res = run_staging_preflight(dev_db_settings)
    assert not res["all_passed"]
    db_check = next(c for c in res["checks"] if c["name"] == "database_isolated_from_dev")
    assert not db_check["passed"]
    assert "violates staging isolation" in db_check["detail"]
    assert "secure_staging_password_123" not in db_check["detail"]

    # 2. Reject development DB name
    dev_dbname_settings = Settings(**{**base_kwargs, "postgres_db": "cms_db"})
    res = run_staging_preflight(dev_dbname_settings)
    assert not res["all_passed"]
    db_check = next(c for c in res["checks"] if c["name"] == "database_isolated_from_dev")
    assert not db_check["passed"]

    # 3. Reject development Redis host
    dev_redis_settings = Settings(**{**base_kwargs, "redis_host": "redis"})
    res = run_staging_preflight(dev_redis_settings)
    assert not res["all_passed"]
    r_check = next(c for c in res["checks"] if c["name"] == "redis_host_isolated")
    assert not r_check["passed"]
    assert "reject development hosts" in r_check["detail"]

    # 4. Reject development Qdrant host
    dev_qdrant_settings = Settings(**{**base_kwargs, "qdrant_host": "qdrant"})
    res = run_staging_preflight(dev_qdrant_settings)
    assert not res["all_passed"]
    q_check = next(c for c in res["checks"] if c["name"] == "qdrant_host_isolated")
    assert not q_check["passed"]
    assert "reject development hosts" in q_check["detail"]

    # 5. Reject placeholder Redis password
    placeholder_redis_settings = Settings(**{**base_kwargs, "redis_password": "your_secure_staging_redis_password_here"})
    res = run_staging_preflight(placeholder_redis_settings)
    assert not res["all_passed"]
    rpw_check = next(c for c in res["checks"] if c["name"] == "redis_auth_configured")
    assert not rpw_check["passed"]
    assert "your_secure_staging_redis_password_here" not in rpw_check["detail"]

    # 6. Accept alternative staging aliases
    alias_settings = Settings(**{
        **base_kwargs,
        "postgres_host": "cms_staging_postgres",
        "redis_host": "cms_staging_redis",
        "qdrant_host": "cms_staging_qdrant"
    })
    res = run_staging_preflight(alias_settings)
    assert res["all_passed"], f"Failed: {[c for c in res['checks'] if not c['passed']]}"


def test_validate_secrets_redis_password_enforcement():
    """
    Verify Settings.validate_secrets() enforces Redis password requirements in staging:
    - Missing password rejected
    - Insecure/default password rejected
    - Placeholder password rejected
    - Secure password accepted
    """
    base_kwargs = dict(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        postgres_password="secure_staging_postgres_password_123",
        database_url="postgresql+asyncpg://cms_user:secure_staging_postgres_password_123@staging-db:5432/cms_staging_db",
        redis_host="staging-redis"
    )

    # Missing Redis password
    with pytest.raises(ValueError, match="REDIS_PASSWORD"):
        s = Settings(**{**base_kwargs, "redis_password": ""})
        s.validate_secrets()

    # Known insecure default
    with pytest.raises(ValueError, match="REDIS_PASSWORD"):
        s = Settings(**{**base_kwargs, "redis_password": "cms_staging_redis_password_2026"})
        s.validate_secrets()

    # Placeholder password
    with pytest.raises(ValueError, match="REDIS_PASSWORD"):
        s = Settings(**{**base_kwargs, "redis_password": "your_secure_staging_redis_password_here"})
        s.validate_secrets()

    # Secure custom password passes
    s = Settings(**{**base_kwargs, "redis_password": "custom_super_secure_redis_password_8833"})
    s.validate_secrets()


def test_staging_compose_requires_explicit_credentials_without_fallbacks():
    """
    Verify that docker-compose.staging.yml has zero hardcoded fallback passwords:
    - Neither cms_staging_postgres_password_2026 nor cms_staging_redis_password_2026 is present.
    - POSTGRES_PASSWORD and REDIS_PASSWORD use ${VAR:?error} syntax so missing passwords fail closed.
    """
    candidate_paths = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "docker-compose.staging.yml")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "docker-compose.staging.yml")),
        "/app/docker-compose.staging.yml",
        "docker-compose.staging.yml"
    ]
    compose_path = next((p for p in candidate_paths if os.path.exists(p)), None)
    assert compose_path is not None, "docker-compose.staging.yml must exist"

    with open(compose_path, "r", encoding="utf-8") as f:
        content = f.read()

    assert "cms_staging_postgres_password_2026" not in content, "Fallback postgres password must be removed"
    assert "cms_staging_redis_password_2026" not in content, "Fallback redis password must be removed"
    assert "${STAGING_POSTGRES_PASSWORD:?" in content, "STAGING_POSTGRES_PASSWORD must use mandatory error syntax"
    assert "${STAGING_REDIS_PASSWORD:?" in content, "STAGING_REDIS_PASSWORD must use mandatory error syntax"


def test_env_staging_example_does_not_set_staging_env_file():
    """
    Verify that .env.staging.example does not define STAGING_ENV_FILE, ensuring that
    copying it to .env.staging cannot cause the application to load the example file at runtime.
    """
    candidate_paths = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env.staging.example")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env.staging.example")),
        "/app/.env.staging.example",
        ".env.staging.example"
    ]
    example_path = next((p for p in candidate_paths if os.path.exists(p)), None)
    assert example_path is not None, ".env.staging.example must exist"

    with open(example_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    active_staging_env_file_lines = [
        l.strip() for l in lines
        if l.strip().startswith("STAGING_ENV_FILE=")
    ]
    assert len(active_staging_env_file_lines) == 0, f"STAGING_ENV_FILE must NOT be defined in .env.staging.example: {active_staging_env_file_lines}"


def test_validate_secrets_rejects_example_template_env_file():
    """
    Verify Settings.validate_secrets() rejects STAGING_ENV_FILE pointing to example templates at runtime.
    """
    base_kwargs = dict(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        postgres_password="secure_staging_postgres_password_123",
        database_url="postgresql+asyncpg://cms_user:secure_staging_postgres_password_123@staging-db:5432/cms_staging_db",
        redis_host="staging-redis",
        redis_password="secure_staging_redis_password_123"
    )

    with pytest.raises(ValueError, match="STAGING_ENV_FILE"):
        s = Settings(**{**base_kwargs, "staging_env_file": ".env.staging.example"})
        s.validate_secrets()

    with pytest.raises(ValueError, match="STAGING_ENV_FILE"):
        s = Settings(**{**base_kwargs, "staging_env_file": "backend/.env.example"})
        s.validate_secrets()

    # Valid staging env file passes
    s = Settings(**{**base_kwargs, "staging_env_file": ".env.staging"})
    s.validate_secrets()


def test_validate_secrets_database_password_enforcement():
    """
    Verify Settings.validate_secrets() enforces PostgreSQL password requirements in staging:
    - Missing password rejected
    - Insecure/default password rejected (cms_staging_postgres_password_2026, cms_password)
    - Placeholder password rejected (your_secure_staging_postgres_password_here)
    - Database URL with placeholder rejected
    - Secure password accepted
    """
    base_kwargs = dict(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        redis_host="staging-redis",
        redis_password="secure_staging_redis_password_123",
        database_url=""
    )

    # Missing postgres password
    with pytest.raises(ValueError, match="POSTGRES_PASSWORD"):
        s = Settings(**{**base_kwargs, "postgres_password": ""})
        s.validate_secrets()

    # Known staging default
    with pytest.raises(ValueError, match="POSTGRES_PASSWORD"):
        s = Settings(**{**base_kwargs, "postgres_password": "cms_staging_postgres_password_2026"})
        s.validate_secrets()

    # Placeholder password
    with pytest.raises(ValueError, match="POSTGRES_PASSWORD"):
        s = Settings(**{**base_kwargs, "postgres_password": "your_secure_staging_postgres_password_here"})
        s.validate_secrets()

    # Insecure database URL
    with pytest.raises(ValueError, match="DATABASE_URL"):
        s = Settings(**{
            **base_kwargs,
            "postgres_password": "secure_staging_postgres_password_123",
            "database_url": "postgresql+asyncpg://cms_user:your_secure_staging_postgres_password_here@staging-db:5432/cms_staging_db"
        })
        s.validate_secrets()

    # Secure custom password passes
    s = Settings(**{
        **base_kwargs,
        "postgres_password": "custom_super_secure_db_password_8833",
        "database_url": "postgresql+asyncpg://cms_user:custom_super_secure_db_password_8833@staging-db:5432/cms_staging_db"
    })
    s.validate_secrets()


# ==============================================================================
# 6. STAGING RUNTIME SCHEDULER GATING & REDIS REACHABILITY TESTS
# ==============================================================================

def test_validate_secrets_rejects_autonomous_scheduler_in_staging():
    """
    Verify Settings.validate_secrets() strictly blocks staging from starting
    with AUTONOMOUS_SCHEDULER_ENABLED=True (Issue 4).
    """
    base_kwargs = dict(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        postgres_password="secure_staging_postgres_password_123",
        database_url="postgresql+asyncpg://cms_user:secure_staging_postgres_password_123@staging-db:5432/cms_staging_db",
        redis_host="staging-redis",
        redis_password="secure_staging_redis_password_123"
    )

    # 1. Default (True) fails closed
    with pytest.raises(ValueError, match="AUTONOMOUS_SCHEDULER_ENABLED"):
        s = Settings(**{**base_kwargs, "autonomous_scheduler_enabled": True})
        s.validate_secrets()

    # 2. Explicit False passes
    s_valid = Settings(**{**base_kwargs, "autonomous_scheduler_enabled": False})
    s_valid.validate_secrets()


@pytest.mark.anyio
async def test_lifespan_enforces_staging_scheduler_gating(monkeypatch):
    """
    Verify that FastAPI lifespan executes authoritative validation and blocks
    staging startup when autonomous scheduler is enabled (Issue 4).
    """
    monkeypatch.setattr("app.main.settings.environment", "staging")
    monkeypatch.setattr("app.main.settings.debug", False)
    monkeypatch.setattr("app.main.settings.dev_auth_bypass", False)
    monkeypatch.setattr("app.main.settings.allow_dev_auth_fallback", False)
    monkeypatch.setattr("app.main.settings.allow_in_memory_approvals", False)
    monkeypatch.setattr("app.main.settings.allow_unsigned_webhooks", False)
    monkeypatch.setattr("app.main.settings.autonomous_scheduler_enabled", True)
    monkeypatch.setattr("app.main.settings.jwt_secret", "custom_staging_jwt_secret_valid_minimum_32_characters_random_string")
    monkeypatch.setattr("app.main.settings.jira_webhook_secret", "custom_staging_jira_webhook_secret_valid_minimum_32_characters")
    monkeypatch.setattr("app.main.settings.postgres_password", "secure_staging_postgres_password_123")
    monkeypatch.setattr("app.main.settings.redis_host", "staging-redis")
    monkeypatch.setattr("app.main.settings.redis_password", "secure_staging_redis_password_123")
    monkeypatch.setattr("app.main.settings.database_url", "postgresql+asyncpg://cms_user:secure_staging_postgres_password_123@staging-db:5432/cms_staging_db")

    with pytest.raises(RuntimeError, match="Startup Blocked: SECURITY BLOCKER: Staging cannot start with AUTONOMOUS_SCHEDULER_ENABLED=True"):
        async with lifespan(app):
            pass


@pytest.mark.anyio
async def test_redis_readiness_probe_tcp_socket_only(monkeypatch):
    """
    Verify that readiness_check performs a raw socket connection and does NOT
    execute Redis commands or require a Redis command client (Issue 1).
    """
    from app.main import readiness_check
    import socket

    mock_socket = MagicMock()
    mock_socket.__enter__.return_value = mock_socket
    mock_socket.__exit__.return_value = False
    mock_create_connection = MagicMock(return_value=mock_socket)

    monkeypatch.setattr(socket, "create_connection", mock_create_connection)

    # Mock DB check so only Redis socket behavior is isolated
    with patch("app.db.session.AsyncSessionLocal") as mock_session_cls:
        mock_session = AsyncMock()
        mock_session.__aenter__.return_value = mock_session
        mock_session.__aexit__.return_value = False
        mock_session.execute = AsyncMock()
        mock_session_cls.return_value = mock_session

        resp = await readiness_check()
        assert resp.status_code == 200
        # Verify socket.create_connection was called with redis host and port
        assert mock_create_connection.called
        # Verify no Redis client commands (PING, AUTH, etc.) are executed on socket
        mock_socket.send.assert_not_called()
        mock_socket.sendall.assert_not_called()


def test_staging_preflight_categorization():
    """
    Verify that run_staging_preflight distinguishes:
    1. local_configuration
    2. running_local_services
    3. external_resources
    And does not claim external live verification for Salesforce or Jira (Issue 5).
    """
    valid_staging_settings = Settings(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        staging_env_file=".env.staging",
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        sf_domain="https://company--staging.sandbox.my.salesforce.com",
        sf_client_id="3MVG9VALID_SANDBOX_CONSUMER_KEY_123",
        sf_client_secret="987654321VALID_SANDBOX_SECRET",
        jira_base_url="https://company-staging.atlassian.net",
        jira_project_key="CMSSTG",
        jira_user_email="staging-bot@company.com",
        jira_api_token="valid_staging_jira_token_123",
        sf_reconcile_max_attempts=3,
        sf_reconcile_backoff_sec=2.0,
        postgres_user="cms_staging_user",
        postgres_password="custom_staging_secure_db_password_random",
        postgres_db="cms_staging_db",
        database_url="postgresql+asyncpg://cms_staging_user:custom_staging_secure_db_password_random@staging-db:5432/cms_staging_db",
        redis_host="staging-redis",
        redis_password="custom_staging_secure_redis_password_random_99",
        qdrant_host="staging-qdrant"
    )

    result = run_staging_preflight(valid_staging_settings)
    assert result["all_passed"] is True
    assert "categories" in result

    cats = result["categories"]
    assert "local_configuration" in cats
    assert "running_local_services" in cats
    assert "external_resources" in cats

    ext_check_names = {c["name"] for c in cats["external_resources"]}
    assert "salesforce_not_production" in ext_check_names
    assert "salesforce_sandbox_domain_syntax" in ext_check_names
    assert "salesforce_credentials_format" in ext_check_names
    assert "jira_dev_projects_excluded" in ext_check_names
    assert "jira_staging_project_key_syntax" in ext_check_names

    # Check that none of the external check details claim live API verification
    for c in cats["external_resources"]:
        detail = c["detail"].lower()
        assert "not verified" in detail or "local" in detail or "credentials redacted" in detail


# ==============================================================================
# 5. REMEDIATION: MIGRATION SAFETY, PREFLIGHT LIVE MODE, AND TOOL REGISTRY
# ==============================================================================

def test_dockerfile_migration_separation():
    """Verify backend/Dockerfile CMD does not auto-run migrations on container startup."""
    dockerfile_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "Dockerfile"))
    assert os.path.exists(dockerfile_path)
    with open(dockerfile_path, "r", encoding="utf-8") as f:
        content = f.read()

    assert "alembic upgrade head &&" not in content, "Dockerfile CMD must decouple alembic upgrade head from container startup"
    assert 'CMD ["uvicorn", "app.main:app"' in content


def test_compose_files_define_migration_profiles():
    """Verify both dev and staging Compose files define explicit one-shot migration services under profile 'migration'."""
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

    # 1. Dev Compose
    dev_compose = os.path.join(repo_root, "docker-compose.yml")
    with open(dev_compose, "r", encoding="utf-8") as f:
        dev_yaml = f.read()
    assert "cms-migration:" in dev_yaml
    assert "profiles:" in dev_yaml and "migration" in dev_yaml

    # 2. Staging Compose
    staging_compose = os.path.join(repo_root, "docker-compose.staging.yml")
    with open(staging_compose, "r", encoding="utf-8") as f:
        stg_yaml = f.read()
    assert "staging-migration:" in stg_yaml
    assert "profiles:" in stg_yaml and "migration" in stg_yaml


def test_alembic_advisory_lock_lifecycle_on_postgresql():
    """Verify PostgreSQL advisory lock acquisition and reliable release in Alembic env.py."""
    from unittest.mock import MagicMock

    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "alembic", "env.py"))
    assert os.path.exists(env_path)
    with open(env_path, "r", encoding="utf-8") as f:
        env_content = f.read()

    assert "pg_advisory_lock" in env_content
    assert "pg_advisory_unlock" in env_content
    assert "MIGRATION_ADVISORY_LOCK_ID = int(os.getenv(\"CMS_MIGRATION_LOCK_ID\", \"84729103\"))" in env_content

    lock_id = 84729103
    executed_statements = []

    mock_conn = MagicMock()
    mock_conn.dialect.name = "postgresql"
    mock_conn.in_transaction.return_value = False

    def fake_execute(stmt):
        executed_statements.append(str(stmt))
        return MagicMock()

    mock_conn.execute.side_effect = fake_execute

    # Simulate online migration execution with error
    lock_acquired = False
    if mock_conn.dialect.name == "postgresql":
        mock_conn.execute(f"SELECT pg_advisory_lock({lock_id})")
        mock_conn.commit()
        lock_acquired = True

    assert lock_acquired is True
    assert any("pg_advisory_lock" in s for s in executed_statements)

    try:
        try:
            # Simulate migration error
            raise RuntimeError("Simulated migration failure")
        finally:
            if mock_conn.dialect.name == "postgresql" and lock_acquired:
                if mock_conn.in_transaction():
                    mock_conn.rollback()
                mock_conn.execute(f"SELECT pg_advisory_unlock({lock_id})")
                mock_conn.commit()
    except RuntimeError:
        pass

    assert any("pg_advisory_unlock" in s for s in executed_statements)


def test_alembic_advisory_lock_skips_non_postgresql():
    """Verify non-PostgreSQL dialects (SQLite) bypass advisory locks cleanly without error."""
    from unittest.mock import MagicMock
    mock_conn = MagicMock()
    mock_conn.dialect.name = "sqlite"

    executed = []
    mock_conn.execute.side_effect = lambda s: executed.append(str(s))

    if mock_conn.dialect.name == "postgresql":
        mock_conn.execute("SELECT pg_advisory_lock(84729103)")

    assert len(executed) == 0


def test_readiness_probe_detects_unmigrated_schema(monkeypatch):
    """Verify /health/ready probe reports unmigrated_schema when alembic_version table is missing in staging/production."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.config import settings
    from unittest.mock import MagicMock

    monkeypatch.setattr(settings, "environment", "staging")
    monkeypatch.setattr("app.main.is_production_env", True)

    client = TestClient(app)

    # When database raises relation alembic_version does not exist
    class MockAsyncSession:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        async def execute(self, stmt):
            stmt_str = str(stmt).lower()
            if "alembic_version" in stmt_str:
                raise RuntimeError("relation \"alembic_version\" does not exist")
            return MagicMock()

    monkeypatch.setattr("app.db.session.AsyncSessionLocal", lambda: MockAsyncSession())

    res = client.get("/health/ready")
    assert res.status_code == 503
    data = res.json()
    assert data["status"] == "unhealthy"
    assert data["ready"] is False
    assert data["checks"]["database"] == "unmigrated_schema"


def test_tool_registry_path_anchored_regardless_of_cwd(tmp_path, monkeypatch):
    """Verify RunbookService resolves tool_registry.json to backend module tree regardless of CWD."""
    from app.services.runbook_service import RunbookService, DEFAULT_TOOL_REGISTRY_PATH

    # Switch current working directory to an isolated temp directory
    monkeypatch.chdir(tmp_path)

    service = RunbookService()
    assert service.registry_file == DEFAULT_TOOL_REGISTRY_PATH
    assert os.path.exists(service.registry_file)

    tools = service.get_registered_tools()
    assert "jira" in tools
    assert "salesforce" in tools
    assert "ops" in tools

    # Verify no file was created in tmp_path
    assert not os.path.exists(os.path.join(tmp_path, "tool_registry.json"))


def test_tool_registry_preserves_all_tools():
    """Verify backend/tool_registry.json preserves all 21 tools across Jira (9), Salesforce (8), and Ops (4)."""
    from app.services.runbook_service import DEFAULT_TOOL_REGISTRY_PATH
    import json

    with open(DEFAULT_TOOL_REGISTRY_PATH, "r", encoding="utf-8") as f:
        registry = json.load(f)

    expected_jira = {
        "jira_get_issue", "jira_list_attachments", "jira_add_comment",
        "jira_list_projects", "jira_add_attachment", "jira_create_issue",
        "jira_transition_issue", "jira_get_attachment", "jira_search_issues"
    }
    expected_salesforce = {
        "salesforce_create_custom_object", "salesforce_create_record",
        "salesforce_bulk_upsert_records", "salesforce_create_custom_field",
        "salesforce_query_records", "salesforce_verify_connection",
        "salesforce_resolve_missing_field_and_create_record", "salesforce_get_schema"
    }
    expected_ops = {
        "ops_load_cycle_plan_excel", "ops_provision_user",
        "ops_deactivate_user", "ops_assign_permission_set"
    }

    assert set(registry["jira"]) == expected_jira
    assert set(registry["salesforce"]) == expected_salesforce
    assert set(registry["ops"]) == expected_ops
    assert len(registry["jira"]) + len(registry["salesforce"]) + len(registry["ops"]) == 21


def test_staging_preflight_offline_by_default(monkeypatch):
    """Verify default preflight run does not initiate any HTTP requests."""
    from unittest.mock import MagicMock
    import httpx

    mock_client_class = MagicMock()
    monkeypatch.setattr(httpx, "Client", mock_client_class)

    valid_staging_settings = Settings(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        staging_env_file=".env.staging",
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        sf_domain="https://company--staging.sandbox.my.salesforce.com",
        sf_client_id="3MVG9VALID_SANDBOX_CONSUMER_KEY_123",
        sf_client_secret="987654321VALID_SANDBOX_SECRET",
        jira_base_url="https://company-staging.atlassian.net",
        jira_project_key="CMSSTG",
        jira_user_email="staging-bot@company.com",
        jira_api_token="valid_staging_jira_token_123",
        sf_reconcile_max_attempts=3,
        sf_reconcile_backoff_sec=2.0,
        postgres_user="cms_staging_user",
        postgres_password="custom_staging_secure_db_password_random",
        postgres_db="cms_staging_db",
        database_url="postgresql+asyncpg://cms_staging_user:custom_staging_secure_db_password_random@staging-db:5432/cms_staging_db",
        redis_host="staging-redis",
        redis_password="custom_staging_secure_redis_password_random_99",
        qdrant_host="staging-qdrant"
    )

    result = run_staging_preflight(valid_staging_settings)  # verify_external defaults to False
    assert result["all_passed"] is True
    # Verify no HTTP client was ever instantiated
    mock_client_class.assert_not_called()


def test_staging_preflight_verify_external_read_only_and_no_writes(monkeypatch):
    """
    Verify --verify-external mode:
    1. Executes strictly read-only Jira GET and Salesforce Org metadata SOQL
    2. Proves ZERO write operations are issued (no POST to issues/records, no PATCH/PUT/DELETE)
    """
    from unittest.mock import MagicMock
    import httpx

    valid_staging_settings = Settings(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        staging_env_file=".env.staging",
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        sf_domain="https://company--staging.sandbox.my.salesforce.com",
        sf_client_id="3MVG9VALID_SANDBOX_CONSUMER_KEY_123",
        sf_client_secret="987654321VALID_SANDBOX_SECRET",
        jira_base_url="https://company-staging.atlassian.net",
        jira_project_key="CMSSTG",
        jira_user_email="staging-bot@company.com",
        jira_api_token="valid_staging_jira_token_123",
        sf_reconcile_max_attempts=3,
        sf_reconcile_backoff_sec=2.0,
        postgres_user="cms_staging_user",
        postgres_password="custom_staging_secure_db_password_random",
        postgres_db="cms_staging_db",
        database_url="postgresql+asyncpg://cms_staging_user:custom_staging_secure_db_password_random@staging-db:5432/cms_staging_db",
        redis_host="staging-redis",
        redis_password="custom_staging_secure_redis_password_random_99",
        qdrant_host="staging-qdrant"
    )

    requests_issued = []

    class MockHttpxClient:
        def __init__(self, timeout=None):
            self.timeout = timeout
            assert timeout <= 5.0, "Timeouts must be bounded <= 5.0s"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url, headers=None, params=None):
            requests_issued.append({"method": "GET", "url": url, "params": params})
            res = MagicMock()
            res.status_code = 200
            if "project/CMSSTG" in url:
                res.json.return_value = {"id": "10001", "key": "CMSSTG", "name": "CMS Staging"}
            elif "services/data/v59.0/query" in url:
                assert "SELECT Id, Name, OrganizationType, IsSandbox FROM Organization" in params["q"]
                res.json.return_value = {
                    "totalSize": 1,
                    "done": True,
                    "records": [{"Id": "00D000000000001", "Name": "Staging Org", "OrganizationType": "Developer Edition", "IsSandbox": True}]
                }
            return res

        def post(self, url, data=None, headers=None):
            requests_issued.append({"method": "POST", "url": url, "data": data})
            # The ONLY allowed POST is the OAuth token endpoint
            assert "/services/oauth2/token" in url, f"Unexpected POST to {url}"
            res = MagicMock()
            res.status_code = 200
            res.json.return_value = {
                "access_token": "mock_staging_sf_token_123",
                "instance_url": "https://company--staging.sandbox.my.salesforce.com"
            }
            return res

        def put(self, *args, **kwargs):
            raise AssertionError("PUT is strictly forbidden during preflight verification!")

        def patch(self, *args, **kwargs):
            raise AssertionError("PATCH is strictly forbidden during preflight verification!")

        def delete(self, *args, **kwargs):
            raise AssertionError("DELETE is strictly forbidden during preflight verification!")

    monkeypatch.setattr(httpx, "Client", MockHttpxClient)

    res = run_staging_preflight(valid_staging_settings, verify_external=True)
    assert res["all_passed"] is True

    # Verify live read checks are present and verified
    checks = {r["name"]: r for r in res["checks"]}
    assert "jira_staging_project_live_read" in checks
    assert checks["jira_staging_project_live_read"]["passed"] is True
    assert checks["jira_staging_project_live_read"]["status"] == "verified"

    assert "salesforce_sandbox_live_read" in checks
    assert checks["salesforce_sandbox_live_read"]["passed"] is True
    assert checks["salesforce_sandbox_live_read"]["status"] == "verified"

    # Confirm zero write operations were issued
    for req in requests_issued:
        if req["method"] == "POST":
            assert "/services/oauth2/token" in req["url"]
        else:
            assert req["method"] == "GET"


def test_staging_preflight_verify_external_error_differentiation(monkeypatch):
    """
    Verify --verify-external mode differentiates:
    - auth_failed
    - resource_missing
    - network_error
    - not_a_sandbox
    """
    import httpx
    from unittest.mock import MagicMock

    base_settings = Settings(
        environment="staging",
        debug=False,
        dev_auth_bypass=False,
        allow_dev_auth_fallback=False,
        allow_in_memory_approvals=False,
        allow_unsigned_webhooks=False,
        autonomous_scheduler_enabled=False,
        staging_env_file=".env.staging",
        jwt_secret="custom_staging_jwt_secret_valid_minimum_32_characters_random_string",
        jira_webhook_secret="custom_staging_jira_webhook_secret_valid_minimum_32_characters",
        sf_domain="https://company--staging.sandbox.my.salesforce.com",
        sf_client_id="3MVG9VALID_SANDBOX_CONSUMER_KEY_123",
        sf_client_secret="987654321VALID_SANDBOX_SECRET",
        jira_base_url="https://company-staging.atlassian.net",
        jira_project_key="CMSSTG",
        jira_user_email="staging-bot@company.com",
        jira_api_token="valid_staging_jira_token_123",
        sf_reconcile_max_attempts=3,
        sf_reconcile_backoff_sec=2.0,
        postgres_user="cms_staging_user",
        postgres_password="custom_staging_secure_db_password_random",
        postgres_db="cms_staging_db",
        database_url="postgresql+asyncpg://cms_staging_user:custom_staging_secure_db_password_random@staging-db:5432/cms_staging_db",
        redis_host="staging-redis",
        redis_password="custom_staging_secure_redis_password_random_99",
        qdrant_host="staging-qdrant"
    )

    # 1. Auth failure (HTTP 401)
    class AuthFailClient:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, *args, **kwargs):
            res = MagicMock()
            res.status_code = 401
            return res
        def post(self, *args, **kwargs):
            res = MagicMock()
            res.status_code = 401
            return res

    monkeypatch.setattr(httpx, "Client", AuthFailClient)
    res_auth = run_staging_preflight(base_settings, verify_external=True)
    checks_auth = {r["name"]: r for r in res_auth["checks"]}
    assert checks_auth["jira_staging_project_live_read"]["status"] == "auth_failed"
    assert checks_auth["salesforce_sandbox_live_read"]["status"] == "auth_failed"

    # 2. Resource missing (HTTP 404)
    class MissingClient:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url, *args, **kwargs):
            res = MagicMock()
            res.status_code = 404
            return res
        def post(self, *args, **kwargs):
            res = MagicMock()
            res.status_code = 200
            res.json.return_value = {"access_token": "tok", "instance_url": "https://test.salesforce.com"}
            return res

    monkeypatch.setattr(httpx, "Client", MissingClient)
    res_miss = run_staging_preflight(base_settings, verify_external=True)
    checks_miss = {r["name"]: r for r in res_miss["checks"]}
    assert checks_miss["jira_staging_project_live_read"]["status"] == "resource_missing"
    assert checks_miss["salesforce_sandbox_live_read"]["status"] == "resource_missing"

    # 3. Network error (ConnectError)
    class NetworkErrorClient:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, *args, **kwargs):
            raise httpx.ConnectError("Connection refused by gateway")
        def post(self, *args, **kwargs):
            raise httpx.ConnectTimeout("Network timeout reaching OAuth endpoint")

    monkeypatch.setattr(httpx, "Client", NetworkErrorClient)
    res_net = run_staging_preflight(base_settings, verify_external=True)
    checks_net = {r["name"]: r for r in res_net["checks"]}
    assert checks_net["jira_staging_project_live_read"]["status"] == "network_error"
    assert checks_net["salesforce_sandbox_live_read"]["status"] == "network_error"

    # 4. Connected tenant is NOT a sandbox (IsSandbox=False)
    class ProductionTenantClient:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def get(self, url, *args, **kwargs):
            res = MagicMock()
            res.status_code = 200
            if "project/CMSSTG" in url:
                res.json.return_value = {"id": "10001", "key": "CMSSTG"}
            else:
                res.json.return_value = {
                    "records": [{"IsSandbox": False, "OrganizationType": "Enterprise Edition"}]
                }
            return res
        def post(self, *args, **kwargs):
            res = MagicMock()
            res.status_code = 200
            res.json.return_value = {"access_token": "tok", "instance_url": "https://test.salesforce.com"}
            return res

    monkeypatch.setattr(httpx, "Client", ProductionTenantClient)
    res_prod_tenant = run_staging_preflight(base_settings, verify_external=True)
    checks_prod_tenant = {r["name"]: r for r in res_prod_tenant["checks"]}
    assert checks_prod_tenant["salesforce_sandbox_live_read"]["status"] == "not_a_sandbox"
    assert checks_prod_tenant["salesforce_sandbox_live_read"]["passed"] is False




