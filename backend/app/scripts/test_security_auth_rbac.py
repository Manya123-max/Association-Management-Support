import os
import sys
import time
import hmac
import hashlib
import jwt
import pytest
from fastapi.testclient import TestClient

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app
from app.config import settings
from app.core.auth import create_jwt_token, decode_jwt_token, JWT_SECRET, JWT_ALGORITHM
from app.services.approval_store import approval_store
from app.services.sheet_parser_service import sheet_parser_service

client = TestClient(app)

def test_unauthenticated_request_fails_with_401():
    """Requirement: Unauthenticated request in development MUST return 401 (no silent admin fallback)."""
    settings.environment = "development"
    settings.dev_auth_bypass = False

    res = client.get("/api/v1/mcp/tools")
    assert res.status_code == 401, f"Expected 401, got {res.status_code}"
    assert "Authentication required" in res.json().get("detail", "")

def test_explicit_dev_auth_bypass_opt_in():
    """Requirement: Dev auth bypass only active when explicitly enabled via DEV_AUTH_BYPASS=True."""
    settings.environment = "development"
    settings.dev_auth_bypass = True
    settings.dev_user_role = "viewer"
    settings.dev_user_id = "usr_dev_viewer_01"

    # With bypass active, unauthenticated call assumes configured dev role (viewer)
    res = client.get("/api/v1/mcp/tools")
    assert res.status_code == 200

    # Viewer role still cannot execute admin endpoints
    res_admin = client.post("/api/v1/tickets/projects/PROJ1/enable", json={"enabled": True})
    assert res_admin.status_code == 403

    # Clean up
    settings.dev_auth_bypass = False

def test_dev_auth_bypass_blocked_in_production():
    """Requirement: Production environment MUST ignore DEV_AUTH_BYPASS flag."""
    settings.environment = "production"
    settings.dev_auth_bypass = True

    res = client.get("/api/v1/mcp/tools")
    assert res.status_code == 401

    # Clean up
    settings.environment = "development"
    settings.dev_auth_bypass = False

def test_jwt_token_authentication():
    """Requirement: Valid JWT tokens authenticate users and enforce RBAC correctly."""
    # 1. Valid Admin Token
    admin_token = create_jwt_token("usr_adm_99", "admin_tester", "admin@company.com", "admin", expires_in=3600)
    res = client.get("/api/v1/mcp/tools", headers={"Authorization": f"Bearer {admin_token}"})
    assert res.status_code == 200

    # 2. Valid Viewer Token
    viewer_token = create_jwt_token("usr_vw_99", "viewer_tester", "viewer@company.com", "viewer", expires_in=3600)
    res_view = client.post("/api/v1/tickets/projects/PROJ1/enable", headers={"Authorization": f"Bearer {viewer_token}"}, json={"enabled": True})
    assert res_view.status_code == 403

    # 3. Expired Token
    expired_token = create_jwt_token("usr_exp_99", "exp_user", "exp@company.com", "admin", expires_in=-100)
    res_exp = client.get("/api/v1/mcp/tools", headers={"Authorization": f"Bearer {expired_token}"})
    assert res_exp.status_code == 401
    assert "expired" in res_exp.json().get("detail", "").lower()

    # 4. Invalid Token
    res_inv = client.get("/api/v1/mcp/tools", headers={"Authorization": "Bearer invalid.jwt.token"})
    assert res_inv.status_code == 401
    assert "invalid" in res_inv.json().get("detail", "").lower()

def test_rbac_roles_enforcement():
    """Requirement: RBAC properly isolates viewer, operator, approver, and admin privileges."""
    roles = ["viewer", "operator", "approver", "admin"]
    tokens = {
        r: create_jwt_token(f"usr_{r}_01", f"{r}_user", f"{r}@company.com", r)
        for r in roles
    }

    # Admin-only endpoint: /tickets/projects/{key}/enable
    for r in ["viewer", "operator", "approver"]:
        res = client.post("/api/v1/tickets/projects/PROJ1/enable", headers={"Authorization": f"Bearer {tokens[r]}"}, json={"enabled": True})
        assert res.status_code == 403, f"Role {r} should have been forbidden (403)"

    res_admin = client.post("/api/v1/tickets/projects/PROJ1/enable", headers={"Authorization": f"Bearer {tokens['admin']}"}, json={"enabled": True})
    assert res_admin.status_code in [200, 404]

def test_approval_security_and_reviewer_identity():
    """Requirement: Reviewer identity is derived from authenticated token, self-approval blocked, hash verified."""
    settings.allow_in_memory_approvals = True
    issue_key = "KAN-SEC-TEST-99"
    
    # Staging a plan requested by operator@company.com
    staged = {
        "proposed_plan": [{"step": "salesforce_create_record", "detail": {"object_name": "Account"}}],
        "requester_id": "usr_operator_01",
        "requester_email": "operator@company.com"
    }
    plan_hash = approval_store.stage_pending_plan(issue_key, staged)
    assert plan_hash and len(plan_hash) == 64

    # 1. Unauthenticated approval attempt -> 401
    res = client.post(f"/api/v1/tickets/{issue_key}/approve", json={"plan_hash": plan_hash})
    assert res.status_code == 401

    # 2. Self-approval attempt by operator (requester) -> 403 Forbidden
    op_token = create_jwt_token("usr_operator_01", "operator_user", "operator@company.com", "approver")
    res_self = client.post(f"/api/v1/tickets/{issue_key}/approve", headers={"Authorization": f"Bearer {op_token}"}, json={"plan_hash": plan_hash})
    assert res_self.status_code == 403
    assert "Self-Approval Forbidden" in res_self.json().get("detail", "")

    # 3. Missing plan_hash -> 400 Bad Request
    approver_token = create_jwt_token("usr_approver_01", "approver_user", "approver@company.com", "approver")
    res_no_hash = client.post(f"/api/v1/tickets/{issue_key}/approve", headers={"Authorization": f"Bearer {approver_token}"}, json={})
    assert res_no_hash.status_code == 400

    # 4. Hash mismatch -> 409 Conflict
    res_mismatch = client.post(f"/api/v1/tickets/{issue_key}/approve", headers={"Authorization": f"Bearer {approver_token}"}, json={"plan_hash": "wrong_hash_val"})
    assert res_mismatch.status_code == 409
    assert "Plan Hash Mismatch" in res_mismatch.json().get("detail", "")

    # 5. Expired plan -> 409 Conflict
    expired_issue = "KAN-SEC-EXPIRED-99"
    exp_staged = {
        "proposed_plan": [{"step": "test"}],
        "requester_id": "usr_operator_01",
        "requester_email": "operator@company.com"
    }
    exp_hash = approval_store.stage_pending_plan(expired_issue, exp_staged, ttl_seconds=-10)
    res_exp = client.post(f"/api/v1/tickets/{expired_issue}/approve", headers={"Authorization": f"Bearer {approver_token}"}, json={"plan_hash": exp_hash})
    assert res_exp.status_code == 409
    assert "Expired" in res_exp.json().get("detail", "")

def test_sheet_parser_csv_and_spreadsheet():
    """Requirement: Sheet parser handles CSV without UnboundLocalError, and handles multi-format sheets cleanly."""
    # 1. Normal CSV
    csv_bytes = b"Name,Email,Role\nAlice,alice@corp.com,Admin\nBob,bob@corp.com,Operator\n"
    res_csv = sheet_parser_service.parse_sheet_bytes(csv_bytes, "users.csv")
    assert res_csv["status"] == "success"
    assert res_csv["format"] == "csv"
    assert res_csv["total_rows"] == 2
    assert "users.csv" in res_csv["sheet_data"]
    assert len(res_csv["sheet_data"]["users.csv"]) == 2

    # 2. Empty CSV
    empty_csv = b""
    res_empty = sheet_parser_service.parse_sheet_bytes(empty_csv, "empty.csv")
    assert res_empty["status"] == "success"
    assert res_empty["total_rows"] == 0

    # 3. TSV
    tsv_bytes = b"ID\tCode\tAmount\n1\tA100\t50.5\n2\tB200\t99.9\n"
    res_tsv = sheet_parser_service.parse_sheet_bytes(tsv_bytes, "data.tsv")
    assert res_tsv["status"] == "success"
    assert res_tsv["format"] == "tsv"
    assert res_tsv["total_rows"] == 2
