import threading
import time
import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException

from app.main import app
from app.config import settings, Settings
from app.core.auth import create_jwt_token, decode_jwt_token, get_jwt_secret, get_jwt_algorithm
from app.services.approval_store import approval_store

client = TestClient(app)


# ==============================================================================
# GROUP 1: AUTHENTICATION AND CONFIGURATION (Scenarios 1-10)
# ==============================================================================

def test_01_unauthenticated_request_returns_401():
    """Scenario 1: An unauthenticated request to protected endpoints returns HTTP 401."""
    protected_endpoints = [
        ("GET", "/api/v1/tickets"),
        ("GET", "/api/v1/tickets/projects"),
        ("GET", "/api/v1/agents"),
        ("GET", "/api/v1/agents/runs"),
        ("GET", "/api/v1/mcp/tools"),
        ("GET", "/api/v1/jira/health"),
        ("GET", "/api/v1/salesforce/status"),
        ("GET", "/api/v1/notifications"),
        ("GET", "/api/v1/webhooks/jira/recent"),
    ]
    for method, path in protected_endpoints:
        if method == "GET":
            res = client.get(path)
        else:
            res = client.post(path, json={})
        assert res.status_code == 401, f"Expected 401 for {method} {path}, got {res.status_code}"


def test_02_invalid_or_incorrectly_signed_token_rejected():
    """Scenario 2: An invalid or incorrectly signed token is rejected with HTTP 401."""
    # 1. Token signed with wrong secret
    tampered_token = create_jwt_token(
        "usr_bad_01", "bad_user", "bad@company.com", "admin",
        secret="completely_wrong_untrusted_signing_secret_32chars"
    )
    res_tampered = client.get("/api/v1/tickets", headers={"Authorization": f"Bearer {tampered_token}"})
    assert res_tampered.status_code == 401

    # 2. Malformed token string
    res_malformed = client.get("/api/v1/tickets", headers={"Authorization": "Bearer not.a.valid.jwt"})
    assert res_malformed.status_code == 401


def test_03_expired_token_rejected():
    """Scenario 3: An expired token is rejected with HTTP 401."""
    expired_token = create_jwt_token(
        "usr_exp_01", "expired_user", "expired@company.com", "admin",
        expires_in=-300
    )
    res = client.get("/api/v1/tickets", headers={"Authorization": f"Bearer {expired_token}"})
    assert res.status_code == 401
    assert "expired" in res.json().get("detail", "").lower()


def test_04_user_without_required_permission_receives_403():
    """Scenario 4: A user without the required permission receives HTTP 403."""
    viewer_token = create_jwt_token("usr_vw_01", "viewer", "viewer@company.com", "viewer")
    operator_token = create_jwt_token("usr_op_01", "operator", "operator@company.com", "operator")

    # Admin-only endpoint
    res_view_admin = client.post(
        "/api/v1/tickets/projects/KAN/enable",
        headers={"Authorization": f"Bearer {viewer_token}"},
        json={"enabled": True}
    )
    assert res_view_admin.status_code == 403

    # Approver/Admin required endpoint
    res_op_approve = client.post(
        "/api/v1/tickets/KAN-1/approve",
        headers={"Authorization": f"Bearer {operator_token}"},
        json={"plan_hash": "a" * 64}
    )
    assert res_op_approve.status_code == 403


def test_05_dev_auth_bypass_disabled_by_default():
    """Scenario 5: Development authentication bypass is disabled by default."""
    default_cfg = Settings()
    assert default_cfg.dev_auth_bypass is False
    assert default_cfg.dev_user_role == "viewer"


def test_06_production_startup_rejects_auth_bypass():
    """Scenario 6: Production startup categorically rejects any enabled authentication bypass."""
    valid_prod_kwargs = {
        "environment": "production",
        "jwt_secret": "prod_super_secure_random_key_min_32_characters!",
        "jira_webhook_secret": "prod_secure_jira_webhook_secret_custom_2026",
        "postgres_password": "custom_prod_postgres_db_password_9988",
    }
    # DEV_AUTH_BYPASS enabled in production
    with pytest.raises(ValueError, match="DEV_AUTH_BYPASS"):
        s = Settings(**valid_prod_kwargs, dev_auth_bypass=True)
        s.validate_secrets()

    # ALLOW_DEV_AUTH_FALLBACK enabled in production
    with pytest.raises(ValueError, match="ALLOW_DEV_AUTH_FALLBACK"):
        s = Settings(**valid_prod_kwargs, allow_dev_auth_fallback=True)
        s.validate_secrets()


def test_07_production_startup_rejects_missing_or_insecure_jwt_secrets():
    """Scenario 7: Production startup rejects missing, default, or short JWT signing secrets."""
    base_kwargs = {
        "environment": "production",
        "allow_dev_auth_fallback": False,
        "dev_auth_bypass": False,
        "jira_webhook_secret": "prod_secure_jira_webhook_secret_custom_2026",
        "postgres_password": "custom_prod_postgres_db_password_9988",
    }
    # Known default secret
    with pytest.raises(ValueError, match="JWT_SECRET"):
        s = Settings(**base_kwargs, jwt_secret="nexusops_secure_jwt_secret_key_2026")
        s.validate_secrets()

    # Secret too short (< 32 chars)
    with pytest.raises(ValueError, match="JWT_SECRET"):
        s = Settings(**base_kwargs, jwt_secret="short_key_123")
        s.validate_secrets()

    # Unsupported / unconfigured algorithm
    with pytest.raises(ValueError, match="JWT_ALGORITHM"):
        s = Settings(**base_kwargs, jwt_secret="a" * 32, jwt_algorithm="none")
        s.validate_secrets()


def test_08_production_startup_rejects_debug_mode():
    """Scenario 8: Production startup rejects debug mode."""
    valid_prod_kwargs = {
        "environment": "production",
        "allow_dev_auth_fallback": False,
        "dev_auth_bypass": False,
        "jwt_secret": "prod_super_secure_random_key_min_32_characters!",
        "jira_webhook_secret": "prod_secure_jira_webhook_secret_custom_2026",
        "postgres_password": "custom_prod_postgres_db_password_9988",
    }
    with pytest.raises(ValueError, match="DEBUG"):
        s = Settings(**valid_prod_kwargs, debug=True)
        s.validate_secrets()


def test_09_production_startup_rejects_insecure_database_configuration():
    """Scenario 9: Missing or default database configuration in production is handled safely."""
    base_kwargs = {
        "environment": "production",
        "allow_dev_auth_fallback": False,
        "dev_auth_bypass": False,
        "jwt_secret": "prod_super_secure_random_key_min_32_characters!",
        "jira_webhook_secret": "prod_secure_jira_webhook_secret_custom_2026",
    }
    # Insecure default postgres password
    with pytest.raises(ValueError, match="POSTGRES_PASSWORD"):
        s = Settings(**base_kwargs, postgres_password="cms_password")
        s.validate_secrets()

    # Insecure password inside database_url
    with pytest.raises(ValueError, match="DATABASE_URL"):
        s = Settings(
            **base_kwargs,
            postgres_password="custom_secure_password_9999",
            database_url="postgresql+asyncpg://cms_user:cms_postgres_password_secure_2026@cms-db:5432/cms_db"
        )
        s.validate_secrets()


def test_10_public_health_endpoints_remain_available_without_secrets():
    """Scenario 10: Public health probes remain accessible without auth and disclose no credentials."""
    res_live = client.get("/health/live")
    assert res_live.status_code == 200
    live_json = res_live.json()
    assert live_json.get("status") == "healthy"
    assert "password" not in str(live_json).lower()
    assert "secret" not in str(live_json).lower()

    res_ready = client.get("/health/ready")
    assert res_ready.status_code in (200, 503)
    ready_json = res_ready.json()
    assert "password" not in str(ready_json).lower()
    assert "jwt" not in str(ready_json).lower()


# ==============================================================================
# GROUP 2: APPROVAL PERSISTENCE AND EXECUTION (Scenarios 11-17)
# ==============================================================================


def test_11_database_failure_in_production_fails_closed_on_staging(monkeypatch):
    """Production staging must fail closed when PostgreSQL is unavailable."""
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "allow_in_memory_approvals", False)

    def fail_db_session():
        raise RuntimeError("Simulated PostgreSQL outage")

    monkeypatch.setattr(
        "app.services.approval_store.SyncSessionLocal",
        fail_db_session,
    )

    plan_data = {
        "family": "identity",
        "requester_id": "usr_op_01",
        "requester_email": "op@company.com",
        "operations": [
            {
                "op": "ASSIGN_PERM_SET",
                "username_or_email": "target@company.com",
            }
        ],
    }

    with pytest.raises(HTTPException) as exc_info:
        approval_store.stage_pending_plan("PROD-TEST-FAIL-01", plan_data)

    assert exc_info.value.status_code == 503
    assert "Correlation ID" in exc_info.value.detail


def test_12_database_failure_in_production_fails_closed_on_recording(monkeypatch):
    """Production approval recording must fail closed when PostgreSQL is unavailable."""
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "allow_in_memory_approvals", False)

    def fail_db_session():
        raise RuntimeError("Simulated PostgreSQL outage")

    monkeypatch.setattr(
        "app.services.approval_store.SyncSessionLocal",
        fail_db_session,
    )

    with pytest.raises(HTTPException) as exc_info:
        approval_store.record_approval(
            issue_key="PROD-TEST-FAIL-02",
            reviewer_id="usr_appr_01",
            reviewer_email="appr@company.com",
            client_plan_hash="a" * 64,
        )

    assert exc_info.value.status_code == 503
    assert "Correlation ID" in exc_info.value.detail



def test_13_expired_and_rejected_approvals_cannot_authorize(monkeypatch):
    """Scenario 13: Expired and rejected approvals cannot authorize execution."""
    monkeypatch.setattr(settings, "allow_in_memory_approvals", True)
    issue_exp = "KAN-TEST-EXP-01"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_op_01",
        "requester_email": "op@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    exp_hash = approval_store.stage_pending_plan(issue_exp, plan_data, ttl_seconds=-10)

    # Attempting to approve an expired plan
    with pytest.raises(HTTPException) as exc_exp:
        approval_store.record_approval(issue_exp, "usr_appr_01", "appr@company.com", exp_hash)
    assert exc_exp.value.status_code == 409
    assert "Expired" in exc_exp.value.detail

    # Attempting to approve a rejected plan
    issue_rej = "KAN-TEST-REJ-01"
    rej_hash = approval_store.stage_pending_plan(issue_rej, plan_data, ttl_seconds=3600)
    approval_store.reject_approval(issue_rej, "usr_appr_01", "appr@company.com", "Risk too high")

    with pytest.raises(HTTPException) as exc_rej:
        approval_store.record_approval(issue_rej, "usr_appr_02", "appr2@company.com", rej_hash)
    assert exc_rej.value.status_code == 409


def test_14_approval_for_one_plan_cannot_authorize_modified_plan(monkeypatch):
    """Scenario 14: An approval for one plan cannot authorize a modified or different plan."""
    monkeypatch.setattr(settings, "allow_in_memory_approvals", True)
    issue_key = "KAN-TEST-MISMATCH-01"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_op_01",
        "requester_email": "op@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    approval_store.stage_pending_plan(issue_key, plan_data, ttl_seconds=3600)

    # Attempting to approve with a forged/mismatched hash
    forged_hash = "f" * 64
    with pytest.raises(HTTPException) as exc_mismatch:
        approval_store.record_approval(issue_key, "usr_appr_01", "appr@company.com", forged_hash)
    assert exc_mismatch.value.status_code == 409
    assert "Plan Hash Mismatch" in exc_mismatch.value.detail


def test_15_concurrent_single_use_approval_consumption_safe(monkeypatch):
    """Scenario 15: Concurrent attempts to consume a single-use approval result in at most one success."""
    monkeypatch.setattr(settings, "allow_in_memory_approvals", True)
    issue_key = "KAN-CONCURRENT-01"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_op_01",
        "requester_email": "op@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    plan_hash = approval_store.stage_pending_plan(issue_key, plan_data, ttl_seconds=3600)

    results = []
    errors = []

    def attempt_approve(reviewer_num: int):
        try:
            res = approval_store.record_approval(
                issue_key=issue_key,
                reviewer_id=f"usr_appr_{reviewer_num}",
                reviewer_email=f"appr_{reviewer_num}@company.com",
                client_plan_hash=plan_hash
            )
            results.append(res)
        except HTTPException as e:
            errors.append(e)

    threads = [threading.Thread(target=attempt_approve, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Exactly 1 request succeeds
    assert len(results) == 1, f"Expected exactly 1 successful approval, got {len(results)}"
    # Exactly 9 requests are rejected with 409 Conflict
    assert len(errors) == 9
    assert all(e.status_code == 409 for e in errors)


def test_16_legitimate_approval_lifecycle_with_verifier_marking(monkeypatch):
    """Scenario 16: Legitimate approval workflows correctly progress through verified states."""
    monkeypatch.setattr(settings, "allow_in_memory_approvals", True)
    issue_key = "KAN-LEGIT-01"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_op_01",
        "requester_email": "op@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    plan_hash = approval_store.stage_pending_plan(issue_key, plan_data, ttl_seconds=3600)
    assert plan_hash is not None

    appr_res = approval_store.record_approval(issue_key, "usr_appr_01", "appr@company.com", plan_hash)
    assert appr_res.get("status") == "approved"

    # Mark verified True -> cleans up pending plan and burns hash
    approval_store.mark_execution_result(issue_key, verified=True, exec_result={"success": True, "verified": True})
    assert approval_store.get_pending_plan(issue_key) is None


def test_17_test_only_memory_storage_cannot_be_enabled_in_production(monkeypatch):
    """Scenario 17: Test-only memory storage cannot be enabled in production environments."""
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(ValueError, match="In-memory mode cannot be enabled"):
        approval_store.set_in_memory_mode(True)

    # In production, is_memory_fallback_allowed is strictly False
    assert approval_store.is_memory_fallback_allowed() is False


# ==============================================================================
# GROUP 3: SECRET HYGIENE (Scenarios 18-20)
# ==============================================================================

def test_18_development_credentials_cannot_authenticate_in_production(monkeypatch):
    """Scenario 18: Tracked development API keys cannot authenticate when running in production."""
    monkeypatch.setattr(settings, "environment", "production")
    res = client.get("/api/v1/tickets", headers={"X-API-Key": "nexus_admin_key_2026"})
    assert res.status_code == 401
    assert "Development credentials cannot authenticate in production" in res.json().get("detail", "")


def test_19_production_settings_reject_embedded_defaults():
    """Scenario 19: Production settings cannot fall back to embedded default credentials."""
    for default_pw in ["cms_password", "cms_postgres_password_secure_2026", "your_postgres_password_here"]:
        with pytest.raises(ValueError):
            s = Settings(
                environment="production",
                allow_dev_auth_fallback=False,
                dev_auth_bypass=False,
                jwt_secret="a" * 32,
                jira_webhook_secret="b" * 32,
                postgres_password=default_pw
            )
            s.validate_secrets()


def test_20_sensitive_values_redacted_from_error_messages(monkeypatch):
    """Scenario 20: Sensitive secrets and passwords are redacted from application exceptions."""
    secret_val = "SUPER_SECRET_VALUE_DO_NOT_LEAK_998877"
    monkeypatch.setattr(settings, "jwt_secret", secret_val)
    res = client.get("/api/v1/tickets", headers={"Authorization": "Bearer bad.token.here"})
    assert res.status_code == 401
    assert secret_val not in res.text
