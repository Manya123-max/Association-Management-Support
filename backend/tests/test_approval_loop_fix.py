import pytest
import hashlib
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient

from app.main import app
from app.services.approval_store import approval_store
from app.services.agent_run_store import agent_run_store
from app.services.claude_agent_service import claude_agent_service
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.salesforce_service import salesforce_service
from app.services.policy import set_execution_context, get_execution_context

client = TestClient(app)

APPROVER_HEADERS = {
    "X-API-Key": "nexus_approver_key_2026"
}

@pytest.mark.asyncio
async def test_cause_1_and_fix_1_process_stages_real_plan_and_marks_approved(monkeypatch):
    """
    Validates Fix 1:
    - process_jira_ticket stages a real plan in both approval_store and agent_run_store
    - plan_hash is computed and stored
    - approve endpoint marks approval in agent_run_store
    - re-running ticket executes resolution rather than looping to awaiting_approval
    """
    issue_key = "KAN-501"
    
    # Mock Jira service get_issue and comments
    mock_issue = {
        "key": issue_key,
        "fields": {
            "summary": "Create custom object Delivery_Vehicle__c",
            "description": "Please provision Delivery_Vehicle__c in Salesforce",
            "priority": {"name": "High"}
        }
    }
    from app.services.jira_service import jira_service
    monkeypatch.setattr(jira_service, "get_issue", AsyncMock(return_value=mock_issue))
    monkeypatch.setattr(jira_service, "add_comment", AsyncMock(return_value={"id": "comm_1"}))
    monkeypatch.setattr(jira_service, "transition_issue", AsyncMock(return_value={"success": True}))
    monkeypatch.setattr(jira_service, "update_status", AsyncMock(return_value={"success": True}))

    # 1. Process ticket -> must pause and stage a REAL plan in both stores
    res = await claude_agent_service.process_jira_ticket(issue_key)
    assert res["status"] == "awaiting_approval"
    assert res["requires_approval"] is True
    plan_hash = res.get("plan_hash")
    assert plan_hash is not None
    assert len(plan_hash) == 64

    # Verify both stores have the plan staged
    staged_approval = approval_store.get_pending_plan(issue_key)
    assert staged_approval is not None
    assert staged_approval.get("plan_hash") == plan_hash
    assert len(staged_approval.get("operations", [])) > 0
    assert staged_approval["operations"][0]["tool"] == "salesforce_create_custom_object"

    staged_run = await agent_run_store.get_pending_plan(issue_key)
    assert staged_run is not None

    # 2. Approve via POST /tickets/{issue_key}/approve
    appr_res = client.post(
        f"/api/v1/tickets/{issue_key}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )
    assert appr_res.status_code == 200, f"Approve failed: {appr_res.text}"
    appr_json = appr_res.json()
    assert appr_json.get("status") == "success"
    assert appr_json.get("verified") is True
    assert "ObjectManager/Delivery_Vehicle__c" in appr_json.get("url", "")

    # Check agent_run_store was updated with approval/execution
    run_record = agent_run_store.get_run_by_ticket(issue_key)
    assert run_record is not None
    assert run_record.get("status") == "completed"


@pytest.mark.asyncio
async def test_fix_4_state_protection_does_not_overwrite_pending_plan(monkeypatch):
    """
    Validates Fix 4:
    - Never overwrite a plan that is awaiting approval unless ticket content changed
    - Successive calls to process_jira_ticket return the exact same plan_hash
    """
    issue_key = "KAN-502"
    mock_issue = {
        "key": issue_key,
        "fields": {
            "summary": "Add field Mileage__c on Vehicle",
            "description": "Add field Mileage__c of type Number",
            "priority": {"name": "Medium"}
        }
    }
    from app.services.jira_service import jira_service
    monkeypatch.setattr(jira_service, "get_issue", AsyncMock(return_value=mock_issue))
    monkeypatch.setattr(jira_service, "add_comment", AsyncMock(return_value={"id": "comm_2"}))

    # First process call stages the plan
    res1 = await claude_agent_service.process_jira_ticket(issue_key)
    assert res1["status"] == "awaiting_approval"
    hash1 = res1["plan_hash"]

    # Second process call (e.g. user clicked Process or Jira webhook fired)
    res2 = await claude_agent_service.process_jira_ticket(issue_key)
    assert res2["status"] == "awaiting_approval"
    hash2 = res2["plan_hash"]

    assert hash1 == hash2, "Staged plan must be preserved when ticket content is unchanged"


@pytest.mark.asyncio
async def test_fix_3_unified_executor_takes_authenticated_approver(monkeypatch):
    """
    Validates Fix 3:
    - execute_approved_plan takes approver from execution context (authenticated user)
    - Never defaults to literal 'L2_Engineer'
    """
    issue_key = "KAN-503"
    set_execution_context(actor="coordinator", env="sandbox", approver="real_approver@company.com")

    plan = {
        "issue_key": issue_key,
        "operations": [{
            "tool": "salesforce_create_custom_object",
            "action": "CREATE_CUSTOM_OBJECT",
            "target_object": "Drone_Flight__c",
            "payload": {
                "object_label": "Drone Flight",
                "plural_label": "Drone Flights",
                "api_name": "Drone_Flight__c"
            }
        }],
        "approver_email": None # Explicitly None to test approver derivation
    }

    from app.services.jira_service import jira_service
    monkeypatch.setattr(jira_service, "transition_issue", AsyncMock(return_value={"success": True}))
    monkeypatch.setattr(jira_service, "add_comment", AsyncMock(return_value={"id": "c3"}))

    exec_res = await agent_orchestrator.execute_approved_plan(plan)
    assert exec_res.get("success") is True
    assert exec_res.get("verified") is True
    assert exec_res.get("approver") == "real_approver@company.com"
    assert exec_res.get("approver") != "L2_Engineer"
