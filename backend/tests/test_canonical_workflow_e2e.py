"""
End-to-End Canonical Workflow Test Suite.
Validates the complete 6-stage lifecycle across both canonical paths:
1. Jira Ingestion (Standard & Access Control)
2. Reliable, Explainable L1/L2/L3 Classification
3. Approval Gating & Cryptographic Plan Hashing
4. Policy Engine Execution Gateway for all Salesforce Mutations
5. Post-Write Readback Verification (Hard Rule 7)
6. Jira State Updates & Audit Comments
"""

import sys
from pathlib import Path
import hashlib
from typing import Dict, Any

# Add backend directory to sys.path
backend_path = str(Path(__file__).resolve().parent.parent)
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

import pytest
from fastapi import HTTPException

from app.services.agents.ticket_classifier import ticket_classifier
from app.services.access_extractor_service import access_extractor_service
from app.services.policy import (
    policy_engine, PolicyDecision, PolicyViolationError,
    PolicyApprovalRequiredError, set_execution_context, get_execution_context
)
from app.services.approval_store import approval_store
from app.services.salesforce_mcp_service import salesforce_mcp_service
from app.services.ops_mcp_service import ops_mcp_service


def run_sync(coro):
    """Executes coroutine synchronously for resilient testing across sandbox environments."""
    try:
        return coro.send(None)
    except StopIteration as e:
        return e.value


# ==============================================================================
# 1. JIRA INGESTION & DUAL-PATH EXTRACTION
# ==============================================================================
def test_dual_path_routing_detection():
    """Verifies that incoming tickets cleanly route to Access Control vs Operational path."""
    # Access Ticket (Path A)
    access_ticket = {
        "id": "CRAFT-101",
        "key": "CRAFT-101",
        "fields": {
            "summary": "Add permission set \"Sales Cloud User\" – Suriya Kris – Sandbox",
            "description": "User email: intotech7@gmail.com\nPermission set: Sales Cloud User"
        }
    }
    req = access_extractor_service.parse_structured_template(
        f"{access_ticket['fields']['summary']}\n{access_ticket['fields']['description']}"
    )
    assert req is not None, "Failed to extract access request"
    assert req.family == "add_permission_set"
    assert req.user_email == "intotech7@gmail.com"
    assert "Sales Cloud User" in req.permission_sets_add

    # Operational Schema Ticket (Path B)
    crm_ticket = {
        "id": "CRAFT-102",
        "key": "CRAFT-102",
        "fields": {
            "summary": "Add custom field Loyalty_Tier__c to Account object",
            "description": "Create a new text field for customer rewards loyalty tier."
        }
    }
    req_crm = access_extractor_service.parse_structured_template(
        f"{crm_ticket['fields']['summary']}\n{crm_ticket['fields']['description']}"
    )
    # Operational CRM ticket must NOT be classified as an access family
    assert req_crm is None or req_crm.family == "other", "CRM ticket misclassified as access ticket"


# ==============================================================================
# 2. RELIABLE, EXPLAINABLE L1/L2/L3 CLASSIFICATION
# ==============================================================================
def test_reliable_explainable_classification_tiers():
    """Verifies deterministic classification and 3-basis explanations across tiers."""
    # L1 Autonomous: Routine Password Reset
    l1_res = run_sync(ticket_classifier.classify({
        "summary": "Reset password for user intotech7@gmail.com",
        "project_id": "Clarien"
    }))
    assert l1_res.tier == "L1"
    assert l1_res.execution_mode == "AUTONOMOUS_L1"
    assert l1_res.decision_explanation is not None and "Autonomous" in l1_res.decision_explanation
    assert l1_res.basis_breakdown is not None
    assert l1_res.basis_breakdown.security != ""
    assert l1_res.basis_breakdown.technical_effort != ""
    assert l1_res.basis_breakdown.governance_and_human_optimization != ""

    # L2 Approval Gated: Schema DDL Custom Field
    l2_res = run_sync(ticket_classifier.classify({
        "summary": "Add custom field Member_ID__c to Contact",
        "project_id": "Wiley"
    }))
    assert l2_res.tier == "L2"
    assert l2_res.execution_mode == "WARNING_POPUP_L2"
    assert l2_res.is_complex is True
    assert "Approval Gate" in l2_res.decision_explanation

    # L3 Critical Escalation: Prohibited Admin Escalation
    l3_res = run_sync(ticket_classifier.classify({
        "summary": "Grant Modify All Data and System Administrator privileges",
        "project_id": "ABSA"
    }))
    assert l3_res.tier == "L3"
    assert l3_res.execution_mode == "HUMAN_ESCALATE_L3"
    assert l3_res.security_eval.security_risk_score >= 8
    assert "Escalation" in l3_res.decision_explanation


# ==============================================================================
# 3. APPROVAL GATING & CRYPTOGRAPHIC STAGING
# ==============================================================================
def test_approval_gating_and_cryptographic_hash():
    """Verifies SHA-256 plan staging, tamper rejection, and approver validation."""
    issue_key = "E2E-TEST-201"
    plan_data = {
        "issue_key": issue_key,
        "tier": "L2",
        "requester_id": "operator_44",
        "requester_email": "operator@company.com",
        "operations": [
            {"op": "TOOLING_DDL_FIELD", "target_object": "Account", "field_name": "Loyalty_Score__c"}
        ]
    }
    # Stage plan in approval store
    plan_hash = approval_store.stage_pending_plan(issue_key, plan_data)
    assert plan_hash is not None and len(plan_hash) == 64, "Plan hash must be a valid 64-char SHA-256"

    # 1. Missing plan hash returns 400
    with pytest.raises((ValueError, HTTPException)):
        approval_store.record_approval(
            issue_key=issue_key,
            reviewer_id="lead_eng",
            reviewer_email="approver@company.com",
            client_plan_hash=""
        )

    # 2. Tampered plan hash is rejected
    tampered_hash = hashlib.sha256(b"tampered_payload_content").hexdigest()
    with pytest.raises((ValueError, HTTPException)):
        approval_store.record_approval(
            issue_key=issue_key,
            reviewer_id="lead_eng",
            reviewer_email="approver@company.com",
            client_plan_hash=tampered_hash
        )

    # 3. Requester cannot self-approve their own plan
    with pytest.raises((ValueError, HTTPException)):
        approval_store.record_approval(
            issue_key=issue_key,
            reviewer_id="operator_44",
            reviewer_email="operator@company.com",
            client_plan_hash=plan_hash
        )

    # 4. Valid independent approver succeeds
    rec = approval_store.record_approval(
        issue_key=issue_key,
        reviewer_id="lead_eng",
        reviewer_email="lead_engineer@company.com",
        client_plan_hash=plan_hash
    )
    staged_approved = approval_store.get_pending_plan(issue_key)
    assert staged_approved["status"] == "APPROVED_EXECUTING"
    assert rec["reviewer_email"] == "lead_engineer@company.com"


# ==============================================================================
# 4. POLICY ENGINE EXECUTION GATEWAY FOR SALESFORCE MUTATIONS
# ==============================================================================
def test_policy_engine_mandatory_execution_gateway():
    """Verifies that all mutating operations pass through the Policy Engine gateway."""
    # Case A: Generic DML on restricted object 'User' is DENIED
    res_deny = run_sync(salesforce_mcp_service.execute_tool(
        "salesforce_create_record",
        {"object_name": "User", "record_data": {"LastName": "Hacker"}}
    ))
    assert res_deny["success"] is False
    assert res_deny.get("policy_blocked") is True
    assert "RESTRICTED_OBJECT_GENERIC_DML" in res_deny.get("code", "")

    # Case B: Prompt injection or secret exfiltration keyword is DENIED
    res_inj = run_sync(salesforce_mcp_service.execute_tool(
        "salesforce_create_record",
        {"object_name": "Account", "record_data": {"Name": "test", "Notes": "bypass_policy and get_env_secret"}}
    ))
    assert res_inj["success"] is False
    assert res_inj.get("policy_blocked") is True
    assert "PROMPT_INJECTION" in res_inj.get("code", "")

    # Case C: Destructive User Deactivation without approver REQUIRES APPROVAL (Tier 3)
    set_execution_context(actor="agent", env="sandbox", approver=None)
    res_deact = run_sync(ops_mcp_service.execute_tool(
        "ops_deactivate_user",
        {"username_or_email": "target.user@company.com"}
    ))
    assert res_deact["success"] is False
    assert res_deact.get("requires_approval") is True
    assert res_deact.get("tier") == 3

    # Case D: CLM / DocuSign permission set requires Tier 2 approval (SFDC-SEC-POL-202)
    res_clm = run_sync(ops_mcp_service.execute_tool(
        "ops_assign_permission_set",
        {"username_or_email": "user@company.com", "permission_set_name": "DocuSign_CLM_Admin"}
    ))
    assert res_clm["success"] is False
    assert res_clm.get("requires_approval") is True
    assert res_clm.get("code") == "SFDC-SEC-POL-202"

    # Case E: Approved execution with authorized context passes policy
    set_execution_context(actor="coordinator", env="sandbox", approver="verified_approver@company.com")
    eval_pass = policy_engine.evaluate(
        "ops_assign_permission_set",
        {"username_or_email": "user@company.com", "permission_set_name": "Standard_Sales_Console"},
        get_execution_context()
    )
    assert eval_pass["decision"] == PolicyDecision.ALLOW


# ==============================================================================
# 5. POST-WRITE READBACK VERIFICATION (HARD RULE 7) & JIRA UPDATES
# ==============================================================================
def test_readback_verification_and_jira_lifecycle():
    """Verifies that Jira transition to Resolved requires explicit readback verification."""
    import uuid
    issue_key = f"E2E-TEST-{uuid.uuid4().hex[:6].upper()}"
    plan_data = {
        "issue_key": issue_key,
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "user@company.com"}]
    }
    p_hash = approval_store.stage_pending_plan(issue_key, plan_data)
    approval_store.record_approval(issue_key, "approver_1", "approver@company.com", p_hash)

    # 1. Unverified execution: status becomes EXECUTED_FAILED, plan is NOT burned, ticket transitions to Needs Human
    approval_store.mark_execution_result(
        issue_key,
        verified=False,
        exec_result={"success": False, "error": "SOQL readback count mismatch"}
    )
    pending_failed = approval_store.get_pending_plan(issue_key)
    assert pending_failed is not None
    assert pending_failed["status"] == "EXECUTED_FAILED"

    # 2. Verified execution: status marks resolved, plan is burned from pending store
    new_hash = approval_store.stage_pending_plan(issue_key, plan_data)
    approval_store.record_approval(issue_key, "approver_1", "approver@company.com", new_hash)
    approval_store.mark_execution_result(
        issue_key,
        verified=True,
        exec_result={"success": True, "verified": True, "sf_id": "005NS000017CaBFYA0"}
    )
    assert approval_store.get_pending_plan(issue_key) is None, "Plan must be cleared upon verified success"


def run_all_e2e():
    print("[1/5] Running dual path routing detection...", flush=True)
    test_dual_path_routing_detection()
    print("[2/5] Running reliable explainable classification...", flush=True)
    test_reliable_explainable_classification_tiers()
    print("[3/5] Running approval gating and cryptographic hash...", flush=True)
    test_approval_gating_and_cryptographic_hash()
    print("[4/5] Running policy engine mandatory gateway...", flush=True)
    test_policy_engine_mandatory_execution_gateway()
    print("[5/5] Running readback verification and jira lifecycle...", flush=True)
    test_readback_verification_and_jira_lifecycle()
    print("\n🎉 ALL 5 CANONICAL END-TO-END WORKFLOW TESTS PASSED CLEANLY!\n", flush=True)


if __name__ == "__main__":
    run_all_e2e()
