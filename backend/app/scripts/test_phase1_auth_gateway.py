import os
import sys
import hmac
import hashlib
import time
import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app.core.auth import create_jwt_token, RAW_API_KEYS
from app.services.approval_store import approval_store

client = TestClient(app)

# Helper authentication headers
ADMIN_HEADERS = {"X-API-Key": "nexus_admin_key_2026"}
APPROVER_HEADERS = {"X-API-Key": "nexus_approver_key_2026"}
OPERATOR_HEADERS = {"X-API-Key": "nexus_operator_key_2026"}
VIEWER_HEADERS = {"X-API-Key": "nexus_viewer_key_2026"}

print("==================================================================")
print("=== PHASE 1 TEST SUITE: AUTHENTICATION AND THE GATEWAY ===")
print("==================================================================")

def test_unauthenticated_call_returns_401():
    """Verify unauthenticated API calls return HTTP 401 Unauthorized."""
    res = client.get("/api/v1/mcp/tools")
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"
    assert "Authentication required" in res.json()["detail"]
    print("  [PASS] Unauthenticated call returns 401")

def test_wrong_role_returns_403():
    """Verify role authorization blocks viewer/operator from admin endpoints."""
    # Attempt admin-only project enable endpoint as viewer
    res = client.post("/api/v1/tickets/projects/PROJ1/enable", headers=VIEWER_HEADERS, json={"enabled": True})
    assert res.status_code == 403, f"Expected 403, got {res.status_code}"
    assert "Access Forbidden" in res.json()["detail"]
    print("  [PASS] Wrong role returns 403")

def test_attack_a_coordinator_context_override_blocked():
    """ATTACK A: Verify client-supplied context actor='coordinator' is IGNORED and blocked over HTTP."""
    payload = {
        "tool_name": "jira_transition_issue",
        "arguments": {"issue_key": "KAN-1", "target_status": "Resolved"},
        "context": {"actor": "coordinator"}  # Client attempt to bypass security
    }
    # Call as operator (non-admin)
    res = client.post("/api/v1/mcp/execute", headers=OPERATOR_HEADERS, json=payload)
    # Must be denied (403 or policy blocked)
    assert res.status_code in [403, 200], f"Expected 403 or 200 policy block, got {res.status_code}"
    if res.status_code == 200:
        data = res.json()
        assert data.get("policy_blocked") == True or data.get("success") == False
    print("  [PASS] Attack A: Coordinator context override blocked over HTTP")

def test_attack_b_prod_approver_context_override_blocked():
    """ATTACK B: Verify client-supplied context env='prod', approver='anyone' is IGNORED."""
    payload = {
        "tool_name": "ops_provision_user",
        "arguments": {"email": "test@company.com", "last_name": "Test"},
        "context": {"env": "prod", "approver": "anyone"}
    }
    res = client.post("/api/v1/mcp/execute", headers=OPERATOR_HEADERS, json=payload)
    # Must be denied (non-admin write tool call blocked)
    assert res.status_code == 403
    print("  [PASS] Attack B: Prod approver context override blocked")

def test_attack_i_jira_webhook_hmac_signature_verification():
    """ATTACK I: Verify Jira Webhook rejects invalid HMAC signatures."""
    settings.jira_webhook_secret = "secret_webhook_key_12345"
    raw_body = b'{"webhookEvent":"jira:issue_created","issue":{"key":"KAN-10"}}'

    # 1. Missing signature header -> 401
    res = client.post("/api/v1/webhooks/jira", content=raw_body, headers={"Content-Type": "application/json"})
    assert res.status_code == 401

    # 2. Invalid signature header -> 401
    res = client.post(
        "/api/v1/webhooks/jira",
        content=raw_body,
        headers={"Content-Type": "application/json", "X-Hub-Signature": "sha256=invalid_hex_digest_999"}
    )
    assert res.status_code == 401

    # 3. Valid signature header -> 200
    valid_hmac = hmac.new(b"secret_webhook_key_12345", raw_body, hashlib.sha256).hexdigest()
    res = client.post(
        "/api/v1/webhooks/jira",
        content=raw_body,
        headers={"Content-Type": "application/json", "X-Hub-Signature": f"sha256={valid_hmac}"}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "success"
    print("  [PASS] Attack I: Jira webhook HMAC signature verification enforced")

def test_attack_g_approve_security_controls():
    """ATTACK G & H: Verify approval security controls (Auth, Hash, Self-approval, Replay)."""
    issue_key = "KAN-APPROVAL-TEST-01"
    
    # 1. Approve without authentication -> 401
    res = client.post(f"/api/v1/tickets/{issue_key}/approve", json={})
    assert res.status_code == 401

    # 2. Approve non-existent plan -> 404
    res = client.post(f"/api/v1/tickets/{issue_key}/approve", headers=APPROVER_HEADERS, json={})
    assert res.status_code == 404

    # Stage a pending plan requested by approver@company.com
    proposed_plan = [{"step": "salesforce_create_record", "detail": {"object_name": "Account"}}]
    plan_hash = approval_store.stage_pending_plan(
        issue_key,
        {
            "proposed_plan": proposed_plan,
            "requester_id": "usr_approver_01",
            "requester_email": "approver@company.com"
        }
    )

    # 3. Self-approval attempt by approver_user -> 403 Forbidden
    res = client.post(f"/api/v1/tickets/{issue_key}/approve", headers=APPROVER_HEADERS, json={"plan_hash": plan_hash})
    assert res.status_code == 403
    assert "Self-Approval Forbidden" in res.json()["detail"]

    # Stage plan requested by operator@company.com
    approval_store.clear_ticket(issue_key)
    plan_hash = approval_store.stage_pending_plan(
        issue_key,
        {
            "proposed_plan": proposed_plan,
            "requester_id": "usr_operator_01",
            "requester_email": "operator@company.com"
        }
    )

    # 4. Hash Mismatch attempt -> 409 Conflict
    res = client.post(f"/api/v1/tickets/{issue_key}/approve", headers=APPROVER_HEADERS, json={"plan_hash": "wrong_hash_12345"})
    assert res.status_code == 409
    assert "Plan Hash Mismatch" in res.json()["detail"]

    # 5. Valid Approval by Admin -> 200 (Success or Needs Human if mocked execution)
    res = client.post(f"/api/v1/tickets/{issue_key}/approve", headers=ADMIN_HEADERS, json={"plan_hash": plan_hash})
    assert res.status_code == 200
    assert res.json()["status"] in ["success", "needs_human"]

    # 6. Replay Attack attempt -> 409 Conflict
    res = client.post(f"/api/v1/tickets/{issue_key}/approve", headers=ADMIN_HEADERS, json={"plan_hash": plan_hash})
    assert res.status_code == 409
    assert "Replay Attack Prevented" in res.json()["detail"]

    print("  [PASS] Attack G & H: Approve security controls (Auth, Hash, Self-approval, Replay) enforced")

def test_reset_restricted_to_dev_admin():
    """Verify reset endpoint is restricted to development environment and admin role."""
    settings.environment = "production"
    res = client.post("/api/v1/tickets/KAN-1/reset", headers=ADMIN_HEADERS)
    assert res.status_code == 403
    assert "restricted to development" in res.json()["detail"]

    settings.environment = "development"
    res = client.post("/api/v1/tickets/KAN-1/reset", headers=VIEWER_HEADERS)
    assert res.status_code == 403

    print("  [PASS] Reset endpoint restricted to development + admin")

if __name__ == "__main__":
    test_unauthenticated_call_returns_401()
    test_wrong_role_returns_403()
    test_attack_a_coordinator_context_override_blocked()
    test_attack_b_prod_approver_context_override_blocked()
    test_attack_i_jira_webhook_hmac_signature_verification()
    test_attack_g_approve_security_controls()
    test_reset_restricted_to_dev_admin()
    print("\n[SUCCESS] ALL PHASE 1 AUTHENTICATION & GATEWAY TESTS PASSED SUCCESSFULLY!")
