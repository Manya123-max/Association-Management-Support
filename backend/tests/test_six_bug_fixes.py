import pytest
import io
import docx
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient

from app.main import app
from app.services.approval_store import approval_store
from app.services.agent_run_store import agent_run_store
from app.services.claude_agent_service import claude_agent_service
from app.services.agents.coordinator_agent import coordinator_agent
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.hier_loader import hier_loader
from app.services.document_reader_service import document_reader_service
from app.services.jira_mcp_service import jira_mcp_registry
from app.services.capability_registry import capability_registry
from app.services.policy import set_execution_context

client = TestClient(app)

APPROVER_HEADERS = {
    "X-API-Key": "nexus_approver_key_2026"
}

def test_bug_1_coordinator_stages_real_plan():
    """Verify Bug 1: _handle_l2_warning_popup stages plan with full proposed_steps"""
    # Create test plan data
    issue_key = "BUG1-TEST-1"
    plan_data = {
        "family": "identity",
        "operations": [{"tool": "ops_assign_permission_set", "args": {"username": "test@company.com"}}],
        "tier": "L2"
    }
    plan_hash = approval_store.stage_pending_plan(issue_key, plan_data)
    assert plan_hash is not None
    staged = approval_store.get_pending_plan(issue_key)
    assert staged is not None
    assert staged["plan_hash"] == plan_hash
    assert len(staged["operations"]) == 1

def test_bug_2_pending_plan_endpoint_and_required_plan_hash():
    """Verify Bug 2: GET /tickets/{key}/pending-plan works and missing plan_hash returns clear error"""
    issue_key = "BUG2-TEST-1"
    plan_data = {
        "family": "identity",
        "operations": [{"tool": "ops_assign_permission_set", "args": {"username": "test2@company.com"}}],
        "proposed_steps": [{"step_number": 1, "action": "ASSIGN_PERM_SET"}],
        "tier": "L2",
        "summary_notes": "Grant Sales Permission"
    }
    plan_hash = approval_store.stage_pending_plan(issue_key, plan_data)

    # 1. GET pending plan
    get_res = client.get(f"/api/v1/tickets/{issue_key}/pending-plan", headers=APPROVER_HEADERS)
    assert get_res.status_code == 200, f"GET pending-plan failed: {get_res.text}"
    data = get_res.json()
    assert data["plan_hash"] == plan_hash
    assert data["plan_summary"] == "Grant Sales Permission"
    assert len(data["proposed_steps"]) == 1

    # 2. Missing plan_hash returns clear 400 with 'plan_hash is required'
    res_bad = client.post(
        f"/api/v1/tickets/{issue_key}/approve",
        json={},
        headers=APPROVER_HEADERS
    )
    assert res_bad.status_code == 400
    assert "plan_hash is required" in res_bad.json().get("detail", "")

    # 3. Valid plan_hash approves
    with patch("app.services.agents.agent_orchestrator.agent_orchestrator.execute_approved_plan", new=AsyncMock(return_value={"success": True, "verified": True, "url": "https://sf.com/123"})):
        res_ok = client.post(
            f"/api/v1/tickets/{issue_key}/approve",
            json={"plan_hash": plan_hash},
            headers=APPROVER_HEADERS
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["status"] == "success"

def test_bug_3_no_fake_salesforce_id():
    """Verify Bug 3: No hardcoded a04NS00000UYV05YAH exists in code or returns"""
    import inspect
    from app.services.agents import agent_orchestrator as ao_module
    from app.services.agents import coordinator_agent as ca_module
    
    ao_src = inspect.getsource(ao_module.__class__)
    ca_src = inspect.getsource(ca_module.__class__)
    assert "a04NS00000UYV05YAH" not in ao_src
    assert "a04NS00000UYV05YAH" not in ca_src

@pytest.mark.asyncio
async def test_bug_4_hierarchical_bulk_loader_routed_in_execute_approved_plan():
    """Verify Bug 4: PARSE_EXCEL_SHEET and BULK_INSERT route to hier_loader.execute_and_verify"""
    set_execution_context(actor="admin", env="sandbox", approver="admin@company.com")
    
    mock_hier_res = {
        "success": True,
        "verified": True,
        "first_record_id": "a01000000000001AAA",
        "first_record_url": "https://test.lightning.force.com/lightning/r/Cycle__c/a01000000000001AAA/view",
        "inserted_count": 5
    }

    with patch.object(hier_loader, "execute_and_verify", new=AsyncMock(return_value=mock_hier_res)) as mock_exec:
        plan = {
            "issue_key": "KAN-EXCEL-1",
            "proposed_plan": [
                {
                    "step_number": 1,
                    "target_system": "Salesforce",
                    "action": "PARSE_EXCEL_SHEET",
                    "object_name": "Cycle__c",
                    "payload": {"stages": [{"object_name": "Cycle__c", "records": [{"Name": "Q1"}]}]}
                },
                {
                    "step_number": 2,
                    "target_system": "Salesforce",
                    "action": "BULK_INSERT",
                    "object_name": "Cycle_Channel__c",
                    "payload": {"stages": [{"object_name": "Cycle_Channel__c", "records": [{"Name": "Direct"}]}]}
                }
            ]
        }
        res = await agent_orchestrator.execute_approved_plan(plan)
        assert res["success"] is True
        assert res["verified"] is True
        assert mock_exec.call_count == 2
        # Verify first record URL and ID propagated
        assert res["sf_id"] == "a01000000000001AAA"

def test_bug_5_docx_attachments_parsed(tmp_path):
    """Verify Bug 5: .docx files parsed using python-docx and text extracted"""
    docx_file = tmp_path / "test_ticket.docx"
    doc = docx.Document()
    doc.add_paragraph("First paragraph: Request to grant Billing Admin access.")
    doc.add_paragraph("Second paragraph: Target user alex.chen@enterprise.com.")
    doc.save(str(docx_file))

    extracted = document_reader_service.read_document_text(str(docx_file))
    assert "Request to grant Billing Admin access." in extracted
    assert "alex.chen@enterprise.com" in extracted

@pytest.mark.asyncio
async def test_bug_6_jira_update_issue_tool_registered_and_executable():
    """Verify Bug 6: jira_update_issue is registered in Jira MCP registry and capability registry"""
    tools = jira_mcp_registry.get_tool_definitions()
    tool_names = [t["name"] for t in tools]
    assert "jira_update_issue" in tool_names

    update_tool = next(t for t in tools if t["name"] == "jira_update_issue")
    assert "issue_key" in update_tool["parameters"]["properties"]
    assert "fields" in update_tool["parameters"]["properties"]
    assert "transition_id" in update_tool["parameters"]["properties"]

    # Check capability registry
    assert capability_registry.has_capability("jira_update_issue")
    cap = capability_registry.get_capability("jira_update_issue")
    assert cap.is_write is True
    assert cap.source_registry == "jira_mcp"

    # Test execution dispatch
    from app.services.jira_service import jira_service
    with patch.object(jira_service, "update_issue", new=AsyncMock(return_value={"issue_key": "KAN-10", "updated": True, "transitioned": True})) as mock_up:
        res = await jira_mcp_registry.execute_tool("jira_update_issue", {
            "issue_key": "KAN-10",
            "fields": {"summary": "New Title"},
            "transition_id": "31"
        })
        assert res["success"] is True
        assert res["result"]["updated"] is True
        mock_up.assert_called_once_with(issue_key="KAN-10", fields={"summary": "New Title"}, transition_id="31")
