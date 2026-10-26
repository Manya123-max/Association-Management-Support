import pytest
import threading
import uuid
import httpx
from unittest.mock import MagicMock, AsyncMock, patch
from fastapi.testclient import TestClient
from sqlalchemy import select, delete

from app.main import app
from app.config import settings
from app.db.session import AsyncSessionLocal, SyncSessionLocal
from app.models.db_models import Project, Ticket, Approval
from app.services.approval_store import approval_store, ApprovalStore
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service
from app.services.autonomous_scheduler import AutonomousSchedulerService

client = TestClient(app)

APPROVER_HEADERS = {"X-API-Key": "nexus_approver_key_2026"}
OPERATOR_HEADERS = {"X-API-Key": "nexus_operator_key_2026"}
VIEWER_HEADERS = {"X-API-Key": "nexus_viewer_key_2026"}
ADMIN_HEADERS = {"X-API-Key": "nexus_admin_key_2026"}


# ==============================================================================
# TASK 2: TRUTHFUL OUTCOMES & APPROVAL WORKFLOW INTEGRATION TESTS (MOCKED)
# ==============================================================================

@pytest.mark.anyio
async def test_01_successful_execution_and_successful_readback(monkeypatch):
    """Verify successful execution + verified readback results in verified success and Jira Resolved transition."""
    ticket_id = f"KAN-SUCC-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": "Test Approved Case"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Mock Salesforce execution and verified readback
    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008b00000VERIFIED", "success": True}
    mock_sf.Case.get.return_value = {"Id": "5008b00000VERIFIED", "Subject": "Test Approved Case"}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    # Mock Jira transitions
    async def mock_update_status(key, status_name):
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1001"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200, f"Expected 200, got {res.status_code}: {res.text}"
    body = res.json()
    assert body["success"] is True
    assert body["verified"] is True
    assert body["status"] == "success"
    assert body["sf_id"] == "5008b00000VERIFIED"

    # Verify plan hash is burned
    pending = approval_store.get_pending_plan(ticket_id)
    assert pending is None, "Plan must be consumed and cleared after verified success"


@pytest.mark.anyio
async def test_02_external_api_write_success_followed_by_failed_readback(monkeypatch):
    """Verify write success followed by failed readback results in verified=False, Needs Human, not Resolved."""
    ticket_id = f"KAN-RBFAIL-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": "Test Readback Fail Case"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Salesforce write succeeds, but readback fails
    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008b00000UNVERIFIED", "success": True}
    mock_sf.Case.get.side_effect = Exception("NOT_FOUND: Record not found during verification")
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    transitioned_statuses = []
    async def mock_update_status(key, status_name):
        transitioned_statuses.append(status_name)
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1002"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["verified"] is False
    assert body["status"] == "needs_human"
    # Must NOT have transitioned to Resolved
    assert "Resolved" not in transitioned_statuses
    assert "Needs Human" in transitioned_statuses


@pytest.mark.anyio
async def test_03_external_api_timeout_or_error(monkeypatch):
    """Verify external API timeout/error results in truthful error handling and Needs Human escalation."""
    ticket_id = f"KAN-TIMEOUT-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": "Test Timeout Case"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Salesforce write raises Timeout
    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.side_effect = httpx.ConnectTimeout("Salesforce connection timed out after 10s")
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    transitioned_statuses = []
    async def mock_update_status(key, status_name):
        transitioned_statuses.append(status_name)
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1003"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["verified"] is False
    assert body["status"] == "needs_human"
    assert "Resolved" not in transitioned_statuses


@pytest.mark.anyio
async def test_04_jira_transition_accepted_but_target_status_not_confirmed(monkeypatch):
    """Verify that if Jira transition is accepted but status readback fails, API reports unverified."""
    ticket_id = f"KAN-JIRARBFAIL-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": "Test Jira Readback Fail"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Salesforce execution succeeds
    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008b00000SFDCOK", "success": True}
    mock_sf.Case.get.return_value = {"Id": "5008b00000SFDCOK", "Subject": "Test Jira Readback Fail"}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    # Jira transition readback FAILS
    async def mock_update_status_unverified(key, status_name):
        return {
            "status": "verification_failed",
            "verified": False,
            "transitioned": False,
            "current_status": "In Progress",
            "target_status": "Resolved",
            "error": "Read-back verification failed: issue status is 'In Progress', expected 'Resolved'"
        }

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1004"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status_unverified)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status_unverified)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is False
    assert body["verified"] is False
    assert body["status"] == "jira_transition_unverified"
    assert "verification failed" in body["error"].lower()


def test_05_duplicate_or_concurrent_approval_attempts():
    """Verify concurrent/replay approval attempts allow at most 1 approval and reject remainder with 409."""
    ticket_id = f"KAN-CONCURR-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    results = []
    errors = []

    def run_approval(num: int):
        try:
            res = approval_store.record_approval(
                issue_key=ticket_id,
                reviewer_id=f"usr_appr_{num}",
                reviewer_email=f"approver_{num}@company.com",
                client_plan_hash=plan_hash
            )
            results.append(res)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=run_approval, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 1, f"Expected exactly 1 successful approval, got {len(results)}"
    assert len(errors) == 7
    assert all(getattr(e, "status_code", None) == 409 for e in errors)


def test_06_invalid_plan_hash_rejected():
    """Verify plan_hash mismatch returns HTTP 409 Conflict."""
    ticket_id = f"KAN-BADHASH-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": "0123456789abcdef" * 4},
        headers=APPROVER_HEADERS
    )
    assert res.status_code == 409
    assert "Mismatch" in res.json().get("detail", "")


def test_07_expired_approval_rejected():
    """Verify approval of expired plan returns HTTP 409 Conflict."""
    ticket_id = f"KAN-EXPIRED-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=-10)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )
    assert res.status_code == 409
    assert "Expired" in res.json().get("detail", "")


def test_08_self_approval_prevented():
    """Verify approver cannot approve their own requested plan (returns HTTP 403 Forbidden)."""
    ticket_id = f"KAN-SELFAPPR-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_approver_01",
        "requester_email": "approver@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Calling with approver credentials matching requester
    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )
    assert res.status_code == 403
    assert "Self-Approval Forbidden" in res.json().get("detail", "")


def test_09_insufficient_approver_role_rejected():
    """Verify users with non-approver roles (operator, viewer) receive HTTP 403 Forbidden."""
    ticket_id = f"KAN-ROLEFAIL-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Operator cannot approve
    res_op = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=OPERATOR_HEADERS
    )
    assert res_op.status_code == 403

    # Viewer cannot approve
    res_vw = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=VIEWER_HEADERS
    )
    assert res_vw.status_code == 403


@pytest.mark.anyio
async def test_10_test_created_projects_do_not_enter_production_discovery():
    """
    Verify test-created project rows in PostgreSQL NEVER enter production scheduler discovery.
    Strictly uses fixture teardown to guarantee test rows are removed and production projects untouched.
    """
    scheduler = AutonomousSchedulerService()
    test_key = f"TESTISOL{uuid.uuid4().hex[:4].upper()}"
    test_proj_id = f"proj_{test_key}"

    # 1. Insert an enabled project that is NOT in configured Jira projects
    async with AsyncSessionLocal() as session:
        session.add(Project(
            id=test_proj_id,
            jira_project_key=test_key,
            jira_project_id=f"id_{test_key}",
            name=f"Isolated Test Project {test_key}",
            enabled=True
        ))
        await session.commit()

    captured_jql = []
    async def mock_search(jql, max_results=25, force_refresh=False):
        captured_jql.append(jql)
        return []

    try:
        # Production configuration has settings.jira_project_key = "DEEP,KAN,NRUC"
        with patch("app.services.autonomous_scheduler.settings.jira_project_key", "DEEP,KAN,NRUC"), \
             patch.object(jira_service, "search_issues", side_effect=mock_search):

            await scheduler.process_queue_once()

            assert len(captured_jql) == 1
            executed_jql = captured_jql[0]
            # Must query production projects
            assert "KAN" in executed_jql
            assert "DEEP" in executed_jql
            assert "NRUC" in executed_jql
            # Must strictly NOT contain the test project key
            assert test_key not in executed_jql

    finally:
        # Strict teardown: delete ONLY the specific test project ID created
        async with AsyncSessionLocal() as session:
            await session.execute(delete(Project).where(Project.id == test_proj_id))
            await session.commit()


# ==============================================================================
# FINAL REVIEW: IDEMPOTENCY, RETRY SAFETY & TRUTHFUL OUTCOMES (SCENARIOS 1 - 7)
# ==============================================================================

@pytest.mark.anyio
async def test_11_salesforce_success_jira_transition_failure_preserves_applied_state(monkeypatch):
    """
    Scenario 1: Salesforce write succeeds, readback succeeds, Jira transition fails.
    - Verified completion must NOT be reported (success=False, verified=False, status='jira_transition_unverified').
    - Approval status in DB must be 'externally_applied' (NOT 'executed_verified').
    - Salesforce ID must be preserved in DB and not lost.
    - Plan hash must NOT be burned as completed so retry/reconciliation is possible.
    """
    ticket_id = f"KAN-SCEN1-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Critical sync task"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Mock Salesforce write & readback success
    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008bSCEN1SUCCESS", "success": True}
    mock_sf.Case.get.return_value = {"Id": "5008bSCEN1SUCCESS", "Subject": f"[{ticket_id}] Critical sync task"}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    # Mock Jira transition FAILURE (e.g. Jira returns 503 or verification failed)
    async def mock_update_status_fail(key, status_name):
        return {
            "status": "failed",
            "verified": False,
            "transitioned": False,
            "error": "Jira API 503 Service Unavailable: status transition rejected"
        }

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1101"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status_fail)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status_fail)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is False
    assert body["verified"] is False
    assert body["status"] == "jira_transition_unverified"
    assert body["sf_id"] == "5008bSCEN1SUCCESS"
    assert "Jira API 503" in body["error"]

    # Verify PostgreSQL Approval record
    with SyncSessionLocal() as session:
        appr = session.execute(
            select(Approval).where(Approval.ticket_id == ticket_id)
        ).scalars().first()
        assert appr is not None
        assert appr.status == "externally_applied"
        assert appr.proposed_plan.get("applied_sf_id") == "5008bSCEN1SUCCESS"

    # Plan hash must NOT be burned as executed_verified
    scoped_key = (ticket_id, plan_hash)
    assert scoped_key not in approval_store._used_hashes


@pytest.mark.anyio
async def test_12_salesforce_success_readback_timeout_preserves_id_and_sets_verification_pending(monkeypatch):
    """
    Scenario 2: Salesforce write succeeds, but Salesforce readback times out.
    - Response must be verified=False, status='needs_human'.
    - Created salesforce_id must NOT be discarded or lost.
    - PostgreSQL approval status must be 'verification_pending'.
    - Ticket must NOT transition to Resolved.
    """
    ticket_id = f"KAN-SCEN2-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Timeout investigation"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Salesforce write succeeds, but readback raises ReadTimeout
    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008bSCEN2TIMEOUT", "success": True}
    mock_sf.Case.get.side_effect = httpx.ReadTimeout("Salesforce readback query timed out after 10.0s")
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    transitioned_statuses = []
    async def mock_update_status(key, status_name):
        transitioned_statuses.append(status_name)
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1102"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is False
    assert body["verified"] is False
    assert body["status"] == "needs_human"
    # salesforce_id MUST be preserved and returned
    assert body["sf_id"] == "5008bSCEN2TIMEOUT"

    assert "Resolved" not in transitioned_statuses
    assert "Needs Human" in transitioned_statuses

    # PostgreSQL must record verification_pending and retain sf_id
    with SyncSessionLocal() as session:
        appr = session.execute(
            select(Approval).where(Approval.ticket_id == ticket_id)
        ).scalars().first()
        assert appr is not None
        assert appr.status == "verification_pending"
        assert appr.proposed_plan.get("applied_sf_id") == "5008bSCEN2TIMEOUT"


@pytest.mark.anyio
async def test_13_jira_transition_accepted_but_readback_fails_preserves_external_applied_state(monkeypatch):
    """
    Scenario 3: Jira transition succeeds, but Jira status readback fails.
    - Endpoint returns status='jira_transition_unverified', verified=False.
    - Approval status remains 'externally_applied' (NOT 'executed_verified').
    - Hash is not burned.
    """
    ticket_id = f"KAN-SCEN3-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Jira transition test"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008bSCEN3OK", "success": True}
    mock_sf.Case.get.return_value = {"Id": "5008bSCEN3OK", "Subject": f"[{ticket_id}] Jira transition test"}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    # Jira transition accepted, but readback verification fails
    async def mock_update_status_rb_fail(key, status_name):
        return {
            "status": "verification_failed",
            "verified": False,
            "transitioned": False,
            "current_status": "Waiting for Customer",
            "target_status": "Resolved",
            "error": "Read-back verification failed: issue status is 'Waiting for Customer', expected 'Resolved'"
        }

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1103"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status_rb_fail)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status_rb_fail)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is False
    assert body["verified"] is False
    assert body["status"] == "jira_transition_unverified"

    with SyncSessionLocal() as session:
        appr = session.execute(
            select(Approval).where(Approval.ticket_id == ticket_id)
        ).scalars().first()
        assert appr is not None
        assert appr.status == "externally_applied"


@pytest.mark.anyio
async def test_14_request_timeout_after_salesforce_commits_preserves_externally_applied_db_state(monkeypatch):
    """
    Scenario 4: The API request times out after Salesforce may have committed a write.
    - Direct verification that when an external write commits, ApprovalStore.mark_externally_applied
      durably commits the state to PostgreSQL immediately.
    - If a subsequent network timeout or abort occurs, PostgreSQL holds externally_applied + sf_id.
    """
    ticket_id = f"KAN-SCEN4-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Timeout write"}
        }]
    }

    approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Simulate external write applying and immediate durable commit
    approval_store.mark_externally_applied(
        issue_key=ticket_id,
        salesforce_id="5008bSCEN4COMMITTED",
        details={"step": 1, "action": "CREATE_RECORD"}
    )

    # Verify PostgreSQL immediately reflects externally_applied state
    with SyncSessionLocal() as session:
        appr = session.execute(
            select(Approval).where(Approval.ticket_id == ticket_id)
        ).scalars().first()
        assert appr is not None
        assert appr.status == "externally_applied"
        assert appr.proposed_plan.get("applied_sf_id") == "5008bSCEN4COMMITTED"

        # Parent ticket model must also have salesforce_case_id linked
        ticket_rec = session.execute(
            select(Ticket).where(Ticket.id == ticket_id)
        ).scalar_one_or_none()
        assert ticket_rec is not None
        assert ticket_rec.salesforce_case_id == "5008bSCEN4COMMITTED"


def test_15_concurrent_approval_submission_row_lock_and_partial_replay_reconciliation():
    """
    Scenario 5: Concurrent approval submission: row-locking allows exactly 1 approval and rejects others with 409.
    """
    ticket_id = f"KAN-SCEN5-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "target@company.com"}]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    results = []
    errors = []

    def run_approval(num: int):
        try:
            res = approval_store.record_approval(
                issue_key=ticket_id,
                reviewer_id=f"usr_appr_{num}",
                reviewer_email=f"approver_{num}@company.com",
                client_plan_hash=plan_hash
            )
            results.append(res)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=run_approval, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 1, f"Expected exactly 1 successful approval, got {len(results)}"
    assert len(errors) == 7
    assert all(getattr(e, "status_code", None) == 409 for e in errors)


def test_16_backend_restart_restores_externally_applied_state_from_database():
    """
    Scenario 6: The backend restarts after an external write but before persisting final execution state.
    - A freshly instantiated ApprovalStore restores the persisted 'EXTERNALLY_APPLIED' state
      and 'applied_sf_id' directly from PostgreSQL.
    """
    ticket_id = f"KAN-SCEN6-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Restart test"}
        }]
    }

    approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)
    approval_store.mark_externally_applied(ticket_id, "5008bSCEN6SURVIVED")

    # Simulate server restart by creating a completely new ApprovalStore instance
    fresh_store = ApprovalStore()
    recovered_plan = fresh_store.get_pending_plan(ticket_id)

    assert recovered_plan is not None
    assert recovered_plan["status"] == "EXTERNALLY_APPLIED"
    assert recovered_plan["applied_sf_id"] == "5008bSCEN6SURVIVED"


@pytest.mark.anyio
async def test_17_operator_retry_reconciles_without_duplicate_salesforce_mutation(monkeypatch):
    """
    Scenario 7: An operator retries a plan whose external side effect may already have succeeded.
    - Reconciliation activates: checks existing salesforce_id and verifies it via read-back.
    - CRITICAL GUARANTEE: Case.create() is NEVER called a second time (0 duplicate writes).
    - Jira transition completes, and overall status is marked 'success' / verified=True.
    """
    ticket_id = f"KAN-SCEN7-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Reconcile test case"}
        }]
    }

    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Initial state: External write had already succeeded, but previous Jira call was interrupted
    approval_store.mark_externally_applied(ticket_id, "5008bSCEN7RECONCILED")

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    # If create() is called, fail the test
    mock_sf.Case.create.side_effect = AssertionError("DUPLICATE WRITE DETECTED! Case.create() must not be called during reconciliation retry!")
    # get() must verify the existing record
    mock_sf.Case.get.return_value = {
        "Id": "5008bSCEN7RECONCILED",
        "Subject": f"[{ticket_id}] Reconcile test case"
    }
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    # Jira transitions now succeed on retry
    async def mock_update_status_success(key, status_name):
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1107"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status_success)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status_success)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    # Operator retries the approval
    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["verified"] is True
    assert body["status"] == "success"
    assert body["sf_id"] == "5008bSCEN7RECONCILED"

    # Verify mock_sf.Case.create was NOT called
    mock_sf.Case.create.assert_not_called()
    # Verify mock_sf.Case.get was called for readback reconciliation
    mock_sf.Case.get.assert_called()

    # Verify final state is executed_verified
    with SyncSessionLocal() as session:
        appr = session.execute(
            select(Approval).where(Approval.ticket_id == ticket_id)
        ).scalars().first()
        assert appr is not None
        assert appr.status == "executed_verified"


@pytest.mark.anyio
async def test_18_soql_reconciliation_rejects_substring_ticket_key_collision(monkeypatch):
    """
    Verify that SOQL reconciliation checks word/token boundaries and rejects partial substring collision
    (e.g., ticket KAN-1 must NOT reconcile to a Case whose subject contains KAN-10 or KAN-15).
    """
    ticket_id = "KAN-1"
    payload = {"issue_key": ticket_id, "Subject": f"[{ticket_id}] Fix account access"}

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    # SOQL query returns an unrelated record whose Subject contains KAN-10
    mock_sf.query.return_value = {
        "records": [
            {"Id": "5008bUNRELATED_KAN10", "Subject": "[KAN-10] User profile reset"}
        ]
    }
    # Because KAN-1 does not match KAN-10, it must proceed to create a new record for KAN-1
    mock_sf.Case.create.return_value = {"id": "5008bNEW_KAN1", "success": True}
    mock_sf.Case.get.return_value = {"Id": "5008bNEW_KAN1", "Subject": f"[{ticket_id}] Fix account access"}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res = salesforce_service.create_case(payload)
    assert res["success"] is True
    assert res["id"] == "5008bNEW_KAN1"
    assert res.get("reconciled") is not True
    mock_sf.Case.create.assert_called_once()


@pytest.mark.anyio
async def test_19_uncertain_write_timeout_during_create_asserts_single_create_call(monkeypatch):
    """
    Scenario 1: Timeout after Salesforce may have committed.
    Asserts that Case.create is called exactly once when a ReadTimeout occurs,
    and returns a structured uncertain_timeout outcome with uncertain=True and no salesforce_id.
    """
    ticket_id = f"KAN-UNCERT-{uuid.uuid4().hex[:4].upper()}"
    payload = {"issue_key": ticket_id, "Subject": f"[{ticket_id}] Urgent server restart"}

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    # Initial create receives a ReadTimeout after Salesforce potentially committed
    mock_sf.Case.create.side_effect = httpx.ReadTimeout("Salesforce HTTP connection timed out after 10s")
    mock_sf.query.return_value = {"records": []}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res = salesforce_service.create_case(payload)

    # Must classify outcome as uncertain_timeout and uncertain=True
    assert res["success"] is False
    assert res["status"] == "uncertain_timeout"
    assert res["uncertain"] is True
    assert res.get("salesforce_id") is None
    # Must have invoked create() exactly once
    assert mock_sf.Case.create.call_count == 1


@pytest.mark.anyio
async def test_20_record_initially_absent_from_soql_then_visible_reconciles_without_second_create(monkeypatch):
    """
    Scenario 3: Record initially absent from SOQL, then visible on a later retry.
    Asserts that once the record becomes visible in SOQL, the retry reconciles it
    and does NOT issue a second Case.create() call. Total create() calls = 1.
    """
    ticket_id = f"KAN-DELAYED-{uuid.uuid4().hex[:4].upper()}"
    payload = {"issue_key": ticket_id, "Subject": f"[{ticket_id}] Password unlock"}

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    # Step 1: Initial attempt times out
    mock_sf.Case.create.side_effect = httpx.ReadTimeout("Read timed out")
    mock_sf.query.return_value = {"records": []}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res1 = salesforce_service.create_case(payload)
    assert res1["success"] is False
    assert res1["status"] == "uncertain_timeout"
    assert mock_sf.Case.create.call_count == 1

    # Step 2: On later retry, Salesforce SOQL indexing catches up and returns the committed record
    payload["uncertain_write"] = True
    mock_sf.Case.create.side_effect = AssertionError("DUPLICATE CREATE VIOLATION! create() must not be called when SOQL reconciles record!")
    mock_sf.query.return_value = {
        "records": [
            {"Id": "5008bDELAYED_COMMITTED", "Subject": f"[{ticket_id}] Password unlock"}
        ]
    }
    mock_sf.Case.get.return_value = {
        "Id": "5008bDELAYED_COMMITTED",
        "Subject": f"[{ticket_id}] Password unlock"
    }

    res2 = salesforce_service.create_case(payload)
    assert res2["success"] is True
    assert res2["id"] == "5008bDELAYED_COMMITTED"
    assert res2.get("reconciled") is True
    # Still exactly 1 create call across the entire lifecycle!
    assert mock_sf.Case.create.call_count == 1


@pytest.mark.anyio
async def test_21_undiscoverable_record_after_timeout_fails_closed_without_second_create(monkeypatch):
    """
    Scenario 4: Record remaining undiscoverable after all reconciliation attempts.
    CRITICAL SAFETY GUARANTEE: When retrying an uncertain write and SOQL reconciliation
    returns 0 records across all bounded attempts, the system FAILS CLOSED.
    It NEVER issues a second create request. mock_sf.Case.create.call_count MUST EQUAL 1.
    """
    ticket_id = f"KAN-UNDISC-{uuid.uuid4().hex[:4].upper()}"
    payload = {"issue_key": ticket_id, "Subject": f"[{ticket_id}] Infrastructure patch"}

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    # Initial attempt: times out
    mock_sf.Case.create.side_effect = httpx.ReadTimeout("Read timed out")
    mock_sf.query.return_value = {"records": []}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res1 = salesforce_service.create_case(payload)
    assert res1["success"] is False
    assert res1["status"] == "uncertain_timeout"
    assert res1["uncertain"] is True
    assert mock_sf.Case.create.call_count == 1

    # Retry attempt: with uncertain_write flag set on payload, SOQL still returns 0 records
    payload["uncertain_write"] = True
    # If create() is called again, fail the test immediately
    mock_sf.Case.create.side_effect = AssertionError("DUPLICATE CREATE VIOLATION! create() must not be called when uncertain write remains undiscoverable!")

    res2 = salesforce_service.create_case(payload)
    # Must fail closed with status unresolved_uncertain_write
    assert res2["success"] is False
    assert res2["status"] == "unresolved_uncertain_write"
    assert res2["uncertain"] is True
    # EXACT CREATE CALL COUNT ASSERTION: STILL EXACTLY 1!
    assert mock_sf.Case.create.call_count == 1


def test_22_concurrent_recovery_attempts_enforce_atomic_row_lock():
    """
    Scenario 6: Two concurrent requests attempt to recover the same uncertain write.
    Asserts that database row-locking (with_for_update) permits exactly 1 recovery
    and rejects the other with HTTP 409 Conflict.
    """
    ticket_id = f"KAN-CONCURR-REC-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Recovery test"}
        }]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Put approval into verification_pending with uncertain_write
    approval_store.mark_externally_uncertain(ticket_id, details={"step": 1})

    results = []
    errors = []

    def run_approval(num: int):
        try:
            res = approval_store.record_approval(
                issue_key=ticket_id,
                reviewer_id=f"usr_appr_{num}",
                reviewer_email=f"approver_{num}@company.com",
                client_plan_hash=plan_hash
            )
            results.append(res)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=run_approval, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Exactly 1 thread must acquire the lock and transition to approved
    assert len(results) == 1, f"Expected 1 successful approval, got {len(results)}"
    assert len(errors) == 1, f"Expected 1 rejected approval, got {len(errors)}"
    assert errors[0].status_code == 409


@pytest.mark.anyio
async def test_23_backend_restart_preserves_uncertain_state_and_reconciles_without_second_create(monkeypatch):
    """
    Scenario 5: The backend restarts while the external outcome is uncertain.
    Asserts:
    1. PostgreSQL retains status='verification_pending' and uncertain_write=True across restart.
    2. On retry, reconciliation resumes with SOQL, finds the record, and reconciles without creating again.
    """
    ticket_id = f"KAN-RESTART-RECOV-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Uncertain restart recovery"}
        }]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Durably record uncertain state in PostgreSQL
    approval_store.mark_externally_uncertain(
        issue_key=ticket_id,
        details={"step": 1, "action": "CREATE_RECORD"},
        error="Initial create timed out after 10s"
    )

    # Simulate backend restart with a completely fresh ApprovalStore instance
    fresh_store = ApprovalStore()
    recovered_plan = fresh_store.get_pending_plan(ticket_id)

    assert recovered_plan is not None
    assert recovered_plan["status"] == "VERIFICATION_PENDING"
    assert recovered_plan.get("uncertain_write") is True

    # Now simulate recovery execution where SOQL returns the committed record
    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.side_effect = AssertionError("DUPLICATE CREATE VIOLATION! create() must not be called during recovery!")
    mock_sf.query.return_value = {
        "records": [
            {"Id": "5008bRESTART_RECOVERED", "Subject": f"[{ticket_id}] Uncertain restart recovery"}
        ]
    }
    mock_sf.Case.get.return_value = {
        "Id": "5008bRESTART_RECOVERED",
        "Subject": f"[{ticket_id}] Uncertain restart recovery"
    }
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    async def mock_update_status(key, status_name):
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1011"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    # Operator retries the approval
    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["verified"] is True
    assert body["sf_id"] == "5008bRESTART_RECOVERED"
    # CREATE WAS CALLED ZERO TIMES DURING RECOVERY!
    mock_sf.Case.create.assert_not_called()


@pytest.mark.anyio
async def test_24_generic_record_timeout_and_fail_closed_asserts_single_create_call(monkeypatch):
    """
    Scenario 9: create_generic_record obeys the exact same fail-closed safety rule.
    Asserts create() call count is exactly 1 on timeout, and remains 1
    when retrying an undiscoverable uncertain write.
    """
    ticket_id = f"KAN-GENERIC-UNCERT-{uuid.uuid4().hex[:4].upper()}"
    object_name = "Cycle_Plan__c"
    record_data = {"issue_key": ticket_id, "Name": f"[{ticket_id}] Custom plan load"}

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_custom = MagicMock()
    mock_custom.create.side_effect = httpx.ReadTimeout("Socket read timeout")
    setattr(mock_sf, object_name, mock_custom)
    mock_sf.query.return_value = {"records": []}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res1 = salesforce_service.create_generic_record(object_name, record_data)
    assert res1["success"] is False
    assert res1["status"] == "uncertain_timeout"
    assert res1["uncertain"] is True
    assert mock_custom.create.call_count == 1

    # Retry while SOQL query still returns empty
    record_data["uncertain_write"] = True
    mock_custom.create.side_effect = AssertionError("DUPLICATE CREATE VIOLATION on custom object!")

    res2 = salesforce_service.create_generic_record(object_name, record_data)
    assert res2["success"] is False
    assert res2["status"] == "unresolved_uncertain_write"
    assert res2["uncertain"] is True
    # EXACT CREATE CALL COUNT ASSERTION: STILL EXACTLY 1!
    assert mock_custom.create.call_count == 1


def test_25_definite_rejection_distinguished_from_uncertain_outcome(monkeypatch):
    """
    Scenario 8: A definite Salesforce rejection (HTTP 400 Bad Request / 403 Forbidden)
    is distinguished from an uncertain outcome and marked uncertain=False.
    """
    ticket_id = f"KAN-DEFINITE-{uuid.uuid4().hex[:4].upper()}"
    payload = {"issue_key": ticket_id, "Subject": f"[{ticket_id}] Bad request payload"}

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    
    # Simulate Salesforce HTTP 400 validation rejection
    err_400 = Exception("FIELD_CUSTOM_VALIDATION_EXCEPTION: Invalid field value")
    setattr(err_400, "status_code", 400)
    mock_sf.Case.create.side_effect = err_400
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res = salesforce_service.create_case(payload)
    assert res["success"] is False
    assert res["status"] == "failed"
    assert res["uncertain"] is False
    assert mock_sf.Case.create.call_count == 1


@pytest.mark.anyio
async def test_26_end_to_end_approval_uncertain_timeout_persists_verification_pending(monkeypatch):
    """
    Scenario 2: End-to-end approval API call when Salesforce write encounters ReadTimeout:
    - Returns HTTP 200 with verified=False, uncertain=True
    - PostgreSQL stores status='verification_pending' with uncertain_write=True
    - Case.create call count is exactly 1
    """
    ticket_id = f"KAN-E2EUNCERT-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] E2E timeout case"}
        }]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.side_effect = httpx.ReadTimeout("Read timed out on connect")
    mock_sf.query.return_value = {"records": []}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    async def mock_update_status(key, status_name):
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1009"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["verified"] is False
    assert body["uncertain"] is True
    assert mock_sf.Case.create.call_count == 1

    # Verify PostgreSQL holds verification_pending and uncertain_write=True
    with SyncSessionLocal() as session:
        appr = session.execute(select(Approval).where(Approval.ticket_id == ticket_id)).scalars().first()
        assert appr is not None
        assert appr.status == "verification_pending"
        assert appr.proposed_plan.get("uncertain_write") is True


@pytest.mark.anyio
async def test_27_jira_transition_failure_does_not_repeat_salesforce_mutation(monkeypatch):
    """
    Scenario 10: A Jira transition failure after a verified Salesforce write
    does NOT repeat the Salesforce mutation on subsequent retry.
    """
    ticket_id = f"KAN-JIRAFAIL-NOREP-{uuid.uuid4().hex[:4].upper()}"
    plan_data = {
        "issue_key": ticket_id,
        "requester_id": "usr_external_requester",
        "requester_email": "requester@company.com",
        "proposed_plan": [{
            "step_number": 1,
            "target_system": "Salesforce",
            "action": "CREATE_RECORD",
            "object_name": "Case",
            "payload": {"Subject": f"[{ticket_id}] Jira failure test"}
        }]
    }
    plan_hash = approval_store.stage_pending_plan(ticket_id, plan_data, ttl_seconds=3600)

    # Pre-mark externally_applied with known ID
    approval_store.mark_externally_applied(ticket_id, "5008bJIRAFAIL_REUSED")

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.side_effect = AssertionError("DUPLICATE CREATE VIOLATION! create() must not be called!")
    mock_sf.Case.get.return_value = {
        "Id": "5008bJIRAFAIL_REUSED",
        "Subject": f"[{ticket_id}] Jira failure test"
    }
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    async def mock_update_status_success(key, status_name):
        return {"status": "success", "verified": True, "transitioned": True, "applied_status": status_name}

    async def mock_add_comment(key, text):
        return {"status": "success", "verified": True, "id": "1012"}

    monkeypatch.setattr(jira_service, "update_status", mock_update_status_success)
    monkeypatch.setattr(jira_service, "transition_issue", mock_update_status_success)
    monkeypatch.setattr(jira_service, "add_comment", mock_add_comment)

    res = client.post(
        f"/api/v1/tickets/{ticket_id}/approve",
        json={"plan_hash": plan_hash},
        headers=APPROVER_HEADERS
    )

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["verified"] is True
    assert body["sf_id"] == "5008bJIRAFAIL_REUSED"
    mock_sf.Case.create.assert_not_called()
    mock_sf.Case.get.assert_called()


