import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.services.approval_store import approval_store

client = TestClient(app)

def test_missing_plan_hash_returns_400():
    # Stage a plan
    plan_data = {
        "family": "identity",
        "requester_id": "usr_requester_99",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "testuser@company.com", "permission_set_name": "Sales_Console"}]
    }
    approval_store.stage_pending_plan("KAN-201", plan_data)

    # Call approve with missing plan_hash
    res = client.post(
        "/api/v1/tickets/KAN-201/approve",
        json={}, # Missing plan_hash!
        headers={"X-API-Key": "nexus_approver_key_2026"}
    )
    assert res.status_code == 400, f"Expected 400 for missing plan_hash, got {res.status_code}"
    assert "plan_hash is required" in res.json().get("detail", "")

def test_hash_burned_only_on_verified_success():
    # Stage plan
    plan_data = {
        "family": "identity",
        "requester_id": "usr_requester_99",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "testuser@company.com", "permission_set_name": "Sales_Console"}]
    }
    plan_hash = approval_store.stage_pending_plan("KAN-202", plan_data)

    # Simulate failed execution
    approval_store.record_approval("KAN-202", "usr_approver_01", "approver@company.com", plan_hash)
    approval_store.mark_execution_result("KAN-202", verified=False, exec_result={"success": False, "error": "Salesforce API Error"})

    # Check that hash was NOT burned and ticket status is EXECUTED_FAILED
    pending = approval_store.get_pending_plan("KAN-202")
    assert pending is not None, "Pending plan should remain available after failed execution"
    assert pending.get("status") == "EXECUTED_FAILED"

    # Stage new plan / retry creates new plan_hash
    plan_data_v2 = {
        "family": "identity",
        "requester_id": "usr_requester_99",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "testuser@company.com", "permission_set_name": "Sales_Console_V2"}]
    }
    new_hash = approval_store.stage_pending_plan("KAN-202", plan_data_v2)
    assert new_hash != plan_hash, "Retry must produce a new plan hash"

    # Simulate successful execution
    approval_store.record_approval("KAN-202", "usr_approver_01", "approver@company.com", new_hash)
    approval_store.mark_execution_result("KAN-202", verified=True, exec_result={"success": True, "verified": True})

    # Verify hash is burned after verified success
    assert approval_store.get_pending_plan("KAN-202") is None, "Plan should be cleared after verified success"
