"""
Test Suite: Execution-Time Approval Re-Check and Policy Enforcement.
Verifies:
1. Cannot execute an unapproved or pending plan directly via orchestrator without valid approval.
2. Cannot tamper with an execution plan after approval (SHA-256 hash mismatch rejection).
3. Cannot replay an approval once executed and verified.
4. Enforces requester self-approval restrictions.
5. Direct Salesforce API mutations enforce policy engine and reject restricted objects.
"""
import sys
import hashlib
from pathlib import Path
backend_path = str(Path(__file__).resolve().parent.parent)
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

import pytest
from fastapi import HTTPException
from app.services.approval_store import approval_store
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.policy import (
    policy_engine, PolicyViolationError, set_execution_context, get_execution_context
)
from app.services.salesforce_service import salesforce_service


def run_sync(coro):
    try:
        return coro.send(None)
    except StopIteration as e:
        return e.value


def test_execution_rejected_if_not_approved():
    issue_key = "STAB-TEST-001"
    plan = {
        "issue_key": issue_key,
        "requires_approval": True,
        "operations": [{"op": "TOOLING_DDL_FIELD", "target_object": "Account", "field_name": "Test_Field__c"}]
    }
    # Stage in approval store as PENDING_APPROVAL
    plan_hash = approval_store.stage_pending_plan(issue_key, plan)

    # Attempt to execute directly without record_approval()
    set_execution_context(actor="coordinator", env="sandbox", approver=None)
    res = run_sync(agent_orchestrator.execute_approved_plan(plan))

    assert res["success"] is False
    assert "not approved" in res.get("error", "").lower() or "unapproved" in res.get("error", "").lower()


def test_execution_rejected_if_plan_tampered():
    issue_key = "STAB-TEST-002"
    plan = {
        "issue_key": issue_key,
        "requester_id": "operator_1",
        "requester_email": "operator@company.com",
        "requires_approval": True,
        "operations": [{"op": "TOOLING_DDL_FIELD", "target_object": "Contact", "field_name": "Orig_Field__c"}]
    }
    plan_hash = approval_store.stage_pending_plan(issue_key, plan)

    # Legitimate approval granted by independent engineer
    approval_store.record_approval(
        issue_key=issue_key,
        reviewer_id="lead_reviewer",
        reviewer_email="lead@company.com",
        client_plan_hash=plan_hash
    )

    # Now tamper with the plan payload before executing!
    tampered_plan = dict(plan)
    tampered_plan["operations"] = [{"op": "DESTRUCTIVE_DELETE", "target_object": "Contact", "field_name": "Hacked__c"}]
    tampered_plan["plan_hash"] = "tampered_hash_123456789012345678901234567890123456789012345678901234"

    set_execution_context(actor="coordinator", env="sandbox", approver="lead@company.com")
    res = run_sync(agent_orchestrator.execute_approved_plan(tampered_plan))

    assert res["success"] is False
    assert "mismatch" in res.get("error", "").lower()


def test_approval_replay_rejected():
    issue_key = "STAB-TEST-003"
    plan = {
        "issue_key": issue_key,
        "requester_id": "eng_1",
        "requester_email": "eng@company.com",
        "requires_approval": True,
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "user@company.com"}]
    }
    p_hash = approval_store.stage_pending_plan(issue_key, plan)
    approval_store.record_approval(issue_key, "lead_eng", "lead@company.com", p_hash)

    # Mark verified execution -> burns the approval
    approval_store.mark_execution_result(issue_key, verified=True, exec_result={"success": True, "verified": True})

    # Calling record_approval on burned plan raises 404 (no pending plan)
    with pytest.raises(HTTPException) as exc1:
        approval_store.record_approval(issue_key, "lead_eng", "lead@company.com", p_hash)
    assert exc1.value.status_code == 404

    # Re-staging the burned plan and attempting to approve it again must raise 409 Conflict (Replay Prevented)
    approval_store.stage_pending_plan(issue_key, plan)
    with pytest.raises(HTTPException) as exc2:
        approval_store.record_approval(issue_key, "lead_eng", "lead@company.com", p_hash)
    assert exc2.value.status_code == 409
    assert "replay" in exc2.value.detail.lower()


def test_self_approval_strictly_forbidden():
    issue_key = "STAB-TEST-004"
    plan = {
        "issue_key": issue_key,
        "requester_id": "requester_bob",
        "requester_email": "bob@company.com",
        "requires_approval": True,
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    p_hash = approval_store.stage_pending_plan(issue_key, plan)

    # Bob attempts to approve his own plan
    with pytest.raises(HTTPException) as exc:
        approval_store.record_approval(issue_key, "requester_bob", "bob@company.com", p_hash)
    assert exc.value.status_code == 403
    assert "self-approval" in exc.value.detail.lower()


def test_direct_api_mutation_enforces_policy():
    set_execution_context(actor="operator", env="sandbox", approver="operator@company.com")

    # Generic DML on restricted object 'User' is DENIED
    with pytest.raises(PolicyViolationError) as exc:
        salesforce_service.create_generic_record("User", {"LastName": "Illegal"})
    assert "RESTRICTED_OBJECT_GENERIC_DML" in str(exc.value)


if __name__ == "__main__":
    print("Running execution-time approval recheck and policy test suite...", flush=True)
    test_execution_rejected_if_not_approved()
    test_execution_rejected_if_plan_tampered()
    test_approval_replay_rejected()
    test_self_approval_strictly_forbidden()
    test_direct_api_mutation_enforces_policy()
    print("🎉 ALL EXECUTION-TIME APPROVAL & POLICY TESTS PASSED!", flush=True)

