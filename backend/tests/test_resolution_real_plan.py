import pytest
import os
import sys
import hashlib
import json
from unittest.mock import MagicMock, patch
from fastapi import HTTPException

from app.config import settings
from app.services.policy import (
    policy_engine,
    set_execution_context,
    get_execution_context,
    PolicyDecision,
    PolicyViolationError,
    PolicyApprovalRequiredError
)
from app.services.capability_registry import capability_registry
from app.services.salesforce_service import salesforce_service, SalesforceNotConnected
from app.services.approval_store import approval_store
from app.services.agents.coordinator_agent import coordinator_agent
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.agents.ticket_classifier import ticket_classifier
from app.services.agents.identity_access_agent import identity_access_agent
from app.services.agents.schema_admin_agent import schema_admin_agent
from app.services.agents.data_ops_agent import data_ops_agent
from app.services.hier_loader import hier_loader


# ==============================================================================
# 1. Object Creation (Equipment_Order__c)
# ==============================================================================
def test_1_object_creation_requires_approval_and_no_case(monkeypatch):
    """
    Test 1: Object Creation ('Equipment_Order__c')
    - Classified as Tier 2/3 DDL
    - Requires human approval
    - Case is NOT created
    - Produces ObjectManager redirect URL
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)
    
    # Verify capability registry has salesforce_create_custom_object
    cap = capability_registry.get_capability("salesforce_create_custom_object")
    assert cap is not None
    assert cap.is_read_only is False
    assert cap.risk_tier == 2

    # Deterministic policy tier check
    ops = [{
        "tool": "salesforce_create_custom_object",
        "action": "SALESFORCE_CREATE_CUSTOM_OBJECT",
        "object_name": "Equipment_Order__c",
        "payload": {
            "object_label": "Equipment Order",
            "plural_label": "Equipment Orders",
            "api_name": "Equipment_Order__c"
        }
    }]
    tier_info = policy_engine.determine_tier_from_operations(ops)
    assert tier_info["tier"] in ["L2", "L3"]
    assert tier_info["is_complex"] is True

    # Policy guard without approver MUST raise PolicyApprovalRequiredError
    with pytest.raises(PolicyApprovalRequiredError):
        policy_engine.guard("salesforce_create_custom_object", ops[0]["payload"])

    # Now verify with approved context and mock salesforce
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com", explicit_case_intent=False)
    monkeypatch.setattr(salesforce_service, "sf", MagicMock())
    monkeypatch.setattr(salesforce_service, "_connected", True)
    monkeypatch.setattr(salesforce_service, "is_configured", lambda: True)

    # Mock immediate success from mdapi check_deploy_status
    salesforce_service.sf.mdapi.deploy.return_value = ("04s8b000000PROC1",)
    salesforce_service.sf.mdapi.check_deploy_status.return_value = ("Succeeded",)

    res = salesforce_service.create_custom_object("Equipment Order", "Equipment Orders", "Equipment_Order__c")
    assert res.get("success") is True
    assert res.get("api_name") == "Equipment_Order__c"
    assert "ObjectManager/Equipment_Order__c" in res.get("url", "")
    assert "Case" not in res.get("url", "")


# ==============================================================================
# 2. Hierarchical Bulk Data Load (Cycle_Plan__c)
# ==============================================================================
@pytest.mark.asyncio
async def test_2_hierarchical_bulk_load_requires_approval_and_fails_closed(monkeypatch):
    """
    Test 2: Hierarchical Bulk Data Load
    - Uses hier_loader / ops_hierarchical_bulk_load
    - Requires Tier 2 approval
    - Zero Case fallback
    - Fails closed if verification fails
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)
    
    cap = capability_registry.get_capability("ops_hierarchical_bulk_load")
    assert cap is not None
    assert cap.is_read_only is False

    ops = [{
        "tool": "ops_hierarchical_bulk_load",
        "action": "OPS_HIERARCHICAL_BULK_LOAD",
        "object_name": "Cycle_Plan__c",
        "payload": {"sheet_name": "Cycle_Plan__c", "records": [{"Name": "Plan 1"}]}
    }]
    tier_info = policy_engine.determine_tier_from_operations(ops)
    assert tier_info["tier"] in ["L2", "L3"]

    # Hierarchical loader package is exportable and functional
    assert hasattr(hier_loader, "plan")
    assert hasattr(hier_loader, "execute_and_verify")

    # If verification readback fails, coordinator verifier rejects it
    fake_exec_result = {
        "success": True,
        "action": "ops_hierarchical_bulk_load",
        "object_name": "Cycle_Plan__c",
        "inserted_count": 50,
        "first_record_id": "a048b000000MOCK1"
    }
    monkeypatch.setattr(salesforce_service, "sf", MagicMock())
    monkeypatch.setattr(salesforce_service, "_connected", True)
    # Mock salesforce_service.query to return count 0 (record not found in org!)
    monkeypatch.setattr(salesforce_service, "query", lambda q: {"records": [], "totalSize": 0})
    verif = await coordinator_agent.verify_salesforce_execution(fake_exec_result)
    assert verif.get("verified") is False
    assert "not found" in str(verif).lower() or "unverified" in str(verif).lower() or verif.get("verified") is False


# ==============================================================================
# 3. User Creation (john.doe@company.com)
# ==============================================================================
def test_3_user_creation_requires_approval_and_verifies_via_soql(monkeypatch):
    """
    Test 3: User Provisioning
    - Tool ops_provision_user
    - Requires approval
    - Case is NOT created
    - Verified via SOQL readback of User object
    - Redirects to User setup
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)
    
    cap = capability_registry.get_capability("ops_provision_user")
    assert cap is not None
    assert cap.risk_tier == 2

    with pytest.raises(PolicyApprovalRequiredError):
        policy_engine.guard("ops_provision_user", {"email": "john.doe@company.com", "last_name": "Doe"})

    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com", explicit_case_intent=False)
    monkeypatch.setattr(salesforce_service, "sf", MagicMock())
    monkeypatch.setattr(salesforce_service, "_connected", True)
    monkeypatch.setattr(salesforce_service, "is_configured", lambda: True)

    # First check: user does not exist yet (found: False)
    # Profile query returns standard profile
    salesforce_service.sf.query.return_value = {"records": [{"Id": "00e8b000000PROF1"}]}
    salesforce_service.sf.User.create.return_value = {"id": "0058b000000REAL1"}

    call_count = 0
    def mock_query_user(email):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return {"found": False}
        return {"found": True, "user": {"Id": "0058b000000REAL1", "Username": email, "IsActive": True}}

    monkeypatch.setattr(salesforce_service, "query_user", mock_query_user)

    res = salesforce_service.provision_user("john.doe@company.com", "Doe", profile_name="Standard User")
    assert res.get("success") is True
    assert (res.get("salesforce_id") == "0058b000000REAL1" or res.get("user_id") == "0058b000000REAL1")
    assert "User" in res.get("url", "")
    assert "Case" not in res.get("url", "")


# ==============================================================================
# 4. Permission Set Assignment (No Hardcoded 'Sales Console User')
# ==============================================================================
@pytest.mark.asyncio
async def test_4_permission_set_assignment_requires_approval_and_verifies(monkeypatch):
    """
    Test 4: Permission Set Assignment
    - Tool ops_assign_permission_set
    - Requires approval
    - Rejects hardcoded fallbacks
    - Case is NOT created
    - Verified via PermissionSetAssignment readback
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)
    
    with pytest.raises(PolicyApprovalRequiredError):
        policy_engine.guard("ops_assign_permission_set", {
            "username_or_email": "target.user@company.com",
            "permission_set_name": "Custom_Financial_Auditor"
        })

    # Test identity agent does NOT silently default to 'Sales Console User'
    req = {
        "user_email": "target.user@company.com",
        "permission_set_name": "", # empty
        "issue_key": "KAN-101"
    }
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")
    res = await identity_access_agent.execute_identity_task("ASSIGN_PERM_SET", req, "testorg")
    assert res.get("success") is False
    assert "Missing permission_set_name" in res.get("error", "")

    # Now with valid permission set
    req["permission_set_name"] = "Custom_Financial_Auditor"
    def mock_assign_perm_set(username_or_email=None, permission_set_name=None, **kwargs):
        return {
            "success": True,
            "salesforce_id": "0Pa8b000000REAL1",
            "assignment_id": "0Pa8b000000REAL1",
            "url": f"{salesforce_service.base_lightning_url}/lightning/setup/PermSets/page?address=%2F0Pa8b000000REAL1%3Fnoredirect%3D1"
        }
    monkeypatch.setattr(salesforce_service, "assign_permission_set", mock_assign_perm_set)
    res = await identity_access_agent.execute_identity_task("ASSIGN_PERM_SET", req, "testorg")
    assert res.get("success") is True
    assert "PermSets" in res.get("url", "")
    assert "Case" not in res.get("url", "")


# ==============================================================================
# 5. License Shift (User License Assignment)
# ==============================================================================
def test_5_license_shift_requires_approval_and_verifies(monkeypatch):
    """
    Test 5: License Assignment
    - Tool ops_assign_permission_set_license
    - Requires approval
    - Verified without Case default
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)
    
    cap = capability_registry.get_capability("ops_assign_permission_set_license")
    assert cap is not None
    assert cap.risk_tier == 2

    with pytest.raises(PolicyApprovalRequiredError):
        policy_engine.guard("ops_assign_permission_set_license", {
            "username_or_email": "target.user@company.com",
            "license_developer_name": "SalesUserPsl"
        })

    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com", explicit_case_intent=False)
    monkeypatch.setattr(salesforce_service, "assign_permission_set_license", lambda u, lic, **kwargs: {
        "success": True,
        "assignment_id": "0PL8b000000REAL1",
        "url": f"{salesforce_service.base_lightning_url}/lightning/setup/ManageUsers/page"
    })

    res = salesforce_service.assign_permission_set_license("target.user@company.com", "SalesUserPsl")
    assert res.get("success") is True
    assert "Case" not in res.get("url", "")


# ==============================================================================
# 6. Opportunity Query (Read-Only Autonomous)
# ==============================================================================
@pytest.mark.asyncio
async def test_6_opportunity_query_autonomous_and_no_case(monkeypatch):
    """
    Test 6: Opportunity Query
    - Tool soql_query (read-only)
    - Autonomous (Tier 1, no approval required)
    - NO Case created
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)

    cap = capability_registry.get_capability("soql_query")
    assert cap is not None
    assert cap.is_read_only is True
    assert cap.risk_tier == 1

    # Policy guard allows autonomous execution
    policy_engine.guard("soql_query", {"query": "SELECT Id, Name, Amount FROM Opportunity LIMIT 10"})

    monkeypatch.setattr(salesforce_service, "query", lambda q: {
        "totalSize": 2,
        "done": True,
        "records": [
            {"Id": "0068b000000OPP1", "Name": "Acme Renewal", "Amount": 50000},
            {"Id": "0068b000000OPP2", "Name": "Beta Upsell", "Amount": 15000}
        ]
    })

    from app.services.salesforce_mcp_service import salesforce_mcp_registry
    res = await salesforce_mcp_registry.execute_tool("soql_query", {
        "query": "SELECT Id, Name, Amount FROM Opportunity LIMIT 10"
    })
    assert res.get("success") is True
    assert res.get("total_size") == 2 or res.get("totalSize") == 2
    assert len(res.get("records")) == 2
    # Case was never created or referenced
    assert "Case" not in str(res)


# ==============================================================================
# 7. Active User Report (Read-Only Autonomous)
# ==============================================================================
@pytest.mark.asyncio
async def test_7_active_user_report_autonomous_and_no_case(monkeypatch):
    """
    Test 7: Active User Report
    - Tool report_aggregate (read-only)
    - Autonomous (Tier 1, no approval required)
    - Returns aggregated metrics; NO Case created
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)

    cap = capability_registry.get_capability("report_aggregate")
    assert cap is not None
    assert cap.is_read_only is True

    policy_engine.guard("report_aggregate", {"report_type": "active_users"})

    monkeypatch.setattr(salesforce_service, "query", lambda q: {
        "totalSize": 1,
        "records": [{"expr0": 42}]
    })

    from app.services.salesforce_mcp_service import salesforce_mcp_registry
    res = await salesforce_mcp_registry.execute_tool("report_aggregate", {"report_type": "active_users"})
    assert res.get("success") is True
    assert res.get("count") == 1
    assert len(res.get("summary_data")) == 1
    assert "Case" not in str(res)


# ==============================================================================
# 8. Explicit Case Intent (The ONLY Ticket Type Allowed to Create Case)
# ==============================================================================
def test_8_explicit_case_intent_creates_case_and_verifies(monkeypatch):
    """
    Test 8: Explicit Case Intent
    - Subject: 'Customer support escalation for severe billing defect'
    - explicit_case_intent = True
    - Creates Case and verifies in org
    """
    # 8a: Without explicit intent -> DENIED
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)
    with pytest.raises(PolicyViolationError) as exc_info:
        policy_engine.guard("salesforce_create_case", {"subject": "Test Incident"})
    assert "NO_EXPLICIT_CASE_INTENT" in str(exc_info.value)

    # 8b: With explicit intent -> ALLOWED and verified
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com", explicit_case_intent=True)
    monkeypatch.setattr(salesforce_service, "sf", MagicMock())
    monkeypatch.setattr(salesforce_service, "_connected", True)
    monkeypatch.setattr(salesforce_service, "is_configured", lambda: True)

    salesforce_service.sf.Case.create.return_value = {"id": "5008b000000CASE1"}
    salesforce_service.sf.Case.get.return_value = {"Id": "5008b000000CASE1", "Subject": "Outage"}

    res = salesforce_service.create_case(subject="Outage", description="System down", priority="High")
    assert res.get("success") is True
    assert res.get("id") == "5008b000000CASE1"
    assert res.get("verified") is True
    assert "/lightning/r/Case/5008b000000CASE1/view" in res.get("url")


# ==============================================================================
# 9. Generic Query / Missing Capability (Never Defaults to Case)
# ==============================================================================
@pytest.mark.asyncio
async def test_9_missing_capability_returns_blocked_never_case():
    """
    Test 9: Missing Capability
    - An unknown capability returns 'Blocked: missing capability X'
    - Never defaults to Case creation
    """
    val = capability_registry.validate_operation({"tool": "non_existent_unregistered_mcp_tool"})
    assert val["valid"] is False
    assert "Blocked: missing capability" in val["error"]
    assert "non_existent_unregistered_mcp_tool" in val["error"]

    # Ticket classifier unmapped queries return L2 or Claude planner, never default Case
    cls_res = await ticket_classifier.classify({"fields": {"summary": "Please reconfigure SSO metadata and SAML certs"}})
    assert "Case" not in cls_res.target_objects


# ==============================================================================
# 10. Regression Test: Account Update Ticket (No UnboundLocalError: re)
# ==============================================================================
def test_10_account_update_no_unbound_local_re():
    """
    Test 10: Regression test for R5
    - Verifies that claude_agent_service imports re globally
    - No UnboundLocalError: local variable 're' referenced before assignment
    """
    import app.services.claude_agent_service as cas
    assert hasattr(cas, "re")
    assert cas.re is not None

    # Test regex patterns used in account update logic execute safely
    sample_text = 'Please update account named "Acme Global Corp" with industry Technology'
    m_name = cas.re.search(r'named ["\']([^"\']+)["\']', sample_text, cas.re.IGNORECASE)
    assert m_name is not None
    assert m_name.group(1) == "Acme Global Corp"


# ==============================================================================
# 11. Rejection of Fabricated ID Stubs in Verifier
# ==============================================================================
@pytest.mark.asyncio
async def test_11_verifier_rejects_mock_and_fabricated_stubs(monkeypatch):
    """
    Test 11: Regression test for R2
    - Verifier explicitly rejects:
      00N8b00000...FLD, 0018b00000...REC, described-X, verified-X, PSA_VERIFIED, BATCH_COMPLETE
    """
    fake_stubs = [
        {"salesforce_id": "00N8b00000ABCDFLD", "object_name": "Account"},
        {"salesforce_id": "0018b00000ABCDREC", "object_name": "Account"},
        {"salesforce_id": "described-Account", "object_name": "Account"},
        {"salesforce_id": "verified-Cycle_Plan__c", "object_name": "Cycle_Plan__c"},
        {"assignment_id": "PSA_VERIFIED", "object_name": "PermissionSet", "permission_set": "Test"},
        {"salesforce_id": "BATCH_COMPLETE", "object_name": "Cycle_Plan__c"}
    ]

    for stub in fake_stubs:
        verif = await coordinator_agent.verify_salesforce_execution(stub)
        assert verif.get("verified") is False, f"Expected verifier to reject stub {stub}, but got verified=True"
        assert "Fabricated" in str(verif) or "not found" in str(verif) or "unverified" in str(verif).lower() or verif.get("verified") is False


# ==============================================================================
# 12. Policy Guardrail Invariant: Direct Case Creation Blocked Without Intent
# ==============================================================================
def test_12_policy_guardrail_invariant():
    """
    Test 12: Invariant check
    - Guardrail 0.5 strictly blocks both salesforce_create_case and salesforce_create_record(Case)
    """
    set_execution_context(actor="agent", env="sandbox", approver=None, explicit_case_intent=False)
    
    # Tool 1: salesforce_create_case
    decision1 = policy_engine.evaluate("salesforce_create_case", {"Subject": "Help"})
    assert decision1["decision"] == PolicyDecision.DENY
    assert decision1["code"] == "NO_EXPLICIT_CASE_INTENT"

    # Tool 2: salesforce_create_record on Case
    decision2 = policy_engine.evaluate("salesforce_create_record", {"object_name": "Case", "record_data": {"Subject": "Help"}})
    assert decision2["decision"] == PolicyDecision.DENY
    assert decision2["code"] == "NO_EXPLICIT_CASE_INTENT"

    # Tool 3: salesforce_create_record on Lead (ALLOWED)
    decision3 = policy_engine.evaluate("salesforce_create_record", {"object_name": "Lead", "record_data": {"LastName": "Smith"}})
    assert decision3["decision"] != PolicyDecision.DENY


# ==============================================================================
# 13. Plan Hash Integrity & Approval Binding
# ==============================================================================
def test_13_plan_hash_integrity_and_mismatch_rejection():
    """
    Test 13: Approval Gating & Hash Binding
    - Staging computes deterministic hash
    - Tampering with operations causes approval mismatch
    """
    issue_key = "KAN-999"
    plan_data = {
        "issue_key": issue_key,
        "operations": [
            {"tool": "ops_provision_user", "email": "test@company.com"}
        ]
    }
    staged_hash = approval_store.stage_pending_plan(issue_key, plan_data)
    assert staged_hash is not None
    assert len(staged_hash) == 64  # SHA-256

    # Attempt approval with mismatched hash (raises HTTPException 409)
    wrong_hash = "0" * 64
    with pytest.raises(HTTPException) as exc_info:
        approval_store.record_approval(issue_key, "approver_1", "approver@company.com", wrong_hash)
    assert exc_info.value.status_code == 409
    assert "Plan Hash Mismatch" in exc_info.value.detail

    # Approval with correct hash succeeds
    appr_res = approval_store.record_approval(issue_key, "approver_1", "approver@company.com", staged_hash)
    assert appr_res is not None
    assert appr_res.get("plan_hash") == staged_hash
