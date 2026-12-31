import asyncio
import os
import sys
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


# ---------------------------------------------------------------------------
# 1. Shared Jira ADF text parser, ticket upsert, and response builder contracts
# ---------------------------------------------------------------------------

def test_jira_text_parser_handles_string_adf_dict_and_list():
    from app.services.jira_service import jira_service

    adf_doc = {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Grant read access "},
                    {"type": "text", "text": "to Account"},
                ],
            }
        ],
    }
    assert "Grant read access" in jira_service.parse_adf_text(adf_doc)
    assert "to Account" in jira_service.parse_adf_text(adf_doc)
    assert jira_service.parse_adf_text("plain text") == "plain text"
    assert jira_service.parse_adf_text(None) == ""


@pytest.mark.asyncio
async def test_shared_ticket_upsert_and_response_builder_consistency():
    from app.db.session import AsyncSessionLocal
    from app.models.db_models import Project, Tenant, Ticket
    from app.services.jira_sync_service import JiraSyncService
    from app.services.jira_webhook_service import JiraWebhookService
    from sqlalchemy import select

    sync_svc = JiraSyncService()
    wh_svc = JiraWebhookService()

    async with AsyncSessionLocal() as session:
        if not await session.get(Tenant, "tenant_default"):
            session.add(Tenant(id="tenant_default", name="Default", slug="default"))
        if not await session.get(Project, "proj_P10TEST"):
            session.add(Project(
                id="proj_P10TEST",
                tenant_id="tenant_default",
                jira_project_key="P10TEST",
                jira_project_id="99910",
                name="Phase 10 Test Project",
                enabled=True,
            ))
        await session.commit()

        issue = {
            "id": "91001",
            "key": "P10TEST-1",
            "fields": {
                "project": {"key": "P10TEST"},
                "summary": "Reset user password for Alice",
                "description": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Please reset"}]}]},
                "status": {"name": "To Do", "statusCategory": {"key": "new"}},
                "priority": {"name": "High"},
                "issuetype": {"name": "Task"},
                "created": "2026-12-01T10:00:00.000+0000",
                "updated": "2026-12-01T11:00:00.000+0000",
            },
        }
        await sync_svc._upsert_issues(session, [issue])
        await session.commit()

        row = (await session.execute(select(Ticket).where(Ticket.id == "P10TEST-1"))).scalars().first()
        assert row is not None
        assert row.summary == "Reset user password for Alice"
        assert "Please reset" in (row.description or "")

        # Webhook update uses shared upsert path without losing restored state
        import uuid
        deliv_id = f"p10-deliv-{uuid.uuid4().hex[:8]}"
        res = await wh_svc.process_webhook(
            session,
            {"x-atlassian-webhook-identifier": deliv_id},
            {
                "webhookEvent": "jira:issue_updated",
                "issue": {
                    **issue,
                    "fields": {
                        **issue["fields"],
                        "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
                    },
                },
                "user": {"displayName": "Test Bot"},
            },
        )
        assert res["status"] == "processed"
        session.expire_all()
        updated = (await session.execute(select(Ticket).where(Ticket.id == "P10TEST-1"))).scalars().first()
        assert updated.status == "In Progress"


# ---------------------------------------------------------------------------
# 2. execute_approved_plan per-operation handler behavior
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_execute_approved_plan_operations_dispatch_without_behavior_change():
    from app.services.agents.agent_orchestrator import agent_orchestrator
    from app.services.approval_store import approval_store
    from app.services.policy import set_execution_context

    # Verify operation handler table preserves all existing non-access operations cleanly
    plan = {
        "issue_key": "P10OP-1",
        "requires_approval": False,
        "env": "sandbox",
        "operations": [
            {"step_number": 1, "target_system": "Salesforce", "action": "VALIDATE_SCHEMA", "object_name": "Account", "payload": {}},
            {"step_number": 2, "target_system": "Salesforce", "action": "OPS_REACTIVATE_USER", "payload": {"username_or_email": "alice@example.com"}},
        ],
    }

    with patch("app.services.agents.agent_orchestrator.salesforce_service") as mock_sf, \
         patch("app.services.agents.coordinator_agent.salesforce_service", new=mock_sf), \
         patch("app.services.agents.agent_orchestrator.jira_service") as mock_jira:
        mock_sf.reactivate_user.return_value = {"success": True, "user_id": "005XX00000123", "url": "https://sf.test/005"}
        mock_sf.query_user.return_value = {"found": True, "user": {"Id": "005XX00000123", "IsActive": True}}
        mock_sf.base_lightning_url = "https://sf.test"
        mock_jira.add_comment = AsyncMock(return_value={})
        mock_jira.transition_issue = AsyncMock(return_value={})

        set_execution_context(actor="coordinator", env="sandbox", approver="approver@example.com")
        res = await agent_orchestrator.execute_approved_plan(plan)

    assert res["success"] is True
    assert res["verified"] is True
    assert res["sf_id"] == "005XX00000123"


# ---------------------------------------------------------------------------
# 3. Unified approval service across approval entrypoints
# ---------------------------------------------------------------------------

def test_approval_service_module_exists_and_handles_plan_approval():
    from app.services.approval_service import ApprovalService
    from app.services.approval_store import approval_store

    svc = ApprovalService()
    issue_key = "P10APPR-1"
    approval_store._pending_plans.pop(issue_key, None)
    approval_store._resolved_plans.pop(issue_key, None)

    p_hash = approval_store.stage_pending_plan(issue_key, {
        "requester_id": "req_1",
        "requester_email": "requester@example.com",
        "requires_approval": True,
        "operations": [{"op": "assign_permission_set", "username_or_email": "u@example.com"}],
    })
    staged, approval_rec = svc.grant_plan_approval(
        issue_key=issue_key,
        reviewer_id="rev_2",
        reviewer_email="reviewer@example.com",
        client_plan_hash=p_hash,
    )
    assert staged["issue_key"] == issue_key
    assert approval_rec["plan_hash"] == p_hash
    approval_store._pending_plans.pop(issue_key, None)
    approval_store._resolved_plans.pop(issue_key, None)


# ---------------------------------------------------------------------------
# 4. Decomposed classifier, data loader, and deterministic manual guide
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_classifier_loader_and_manual_guide_preserve_behavior():
    from app.services.agents.ticket_classifier import ticket_classifier
    from app.services.agents.data_loader_agent import data_loader_agent
    from app.services.plain_guidance_service import plain_guidance_service

    # Classifier L3 legal T&C escalation
    res_l3 = await ticket_classifier._classify_raw({
        "key": "P10CLS-1",
        "fields": {"summary": "Update legal Terms & Conditions disclosure", "description": "Modify contract T&C change"},
    })
    assert res_l3.tier == "L3"
    assert res_l3.execution_mode == "HUMAN_ESCALATE_L3"

    # Data loader missing attachment -> needs_info
    with patch("app.services.agents.data_loader_agent.jira_service") as mock_jira, \
         patch("app.services.agents.data_loader_agent.document_reader_service") as mock_docs:
        mock_jira.get_issue = AsyncMock(return_value={"fields": {"summary": "Upload CSV", "description": "Load CSV", "labels": [], "attachment": []}})
        mock_jira.add_comment = AsyncMock(return_value={})
        mock_docs.find_attached_documents.return_value = []
        dl_res = await data_loader_agent.load_from_jira_ticket("P10DL-1")
    assert dl_res["status"] == "needs_info"
    assert dl_res["inserted_count"] == 0

    # Deterministic manual guide preserves access steps
    manual = plain_guidance_service._build_deterministic_manual(
        issue_key="P10MAN-1",
        summary="Grant CLM permission set to Maya Patel",
        description="Assign CLM permission set",
        facts={
            "is_access_action": True,
            "person_name": "Maya Patel",
            "access_name": "CLM Admin",
            "approver_role": "Security Lead",
            "setup_links": {"users": "https://sf.test/users", "permsets": "https://sf.test/permsets"},
        },
        similar_tickets=[{"ticket_id": "KAN-50", "resolved_at": "2026-10-12T10:00:00Z"}],
    )
    assert "Maya Patel" in manual.summary
    assert len(manual.steps) >= 3


# ---------------------------------------------------------------------------
# 5. No bare silent 'except Exception: pass' in refactored core paths
# ---------------------------------------------------------------------------

def test_no_bare_silent_except_exception_pass_in_backend_app():
    import ast
    import pathlib
    offenders = []
    for p in pathlib.Path(BACKEND_DIR, "app").rglob("*.py"):
        if "migrations" in p.as_posix():
            continue
        src = p.read_text(encoding="utf-8", errors="ignore")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                is_bare_or_exc = node.type is None or (isinstance(node.type, ast.Name) and node.type.id == "Exception")
                if is_bare_or_exc and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                    offenders.append(f"{p.relative_to(BACKEND_DIR).as_posix()}:{node.lineno}")
    assert not offenders, f"Found silent except Exception: pass blocks: {offenders[:20]}"
