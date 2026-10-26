import pytest
import asyncio
from unittest.mock import MagicMock
import httpx
from fastapi import HTTPException

from app.config import settings
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service, SalesforceNotConnected
from app.services.policy import (
    set_execution_context,
    PolicyViolationError,
    PolicyApprovalRequiredError
)
from app.services.approval_store import approval_store
from app.models.ticket import JiraIssueCreateRequest

_RealAsyncClient = httpx.AsyncClient


# ============================================================================
# Scenario 1: A successful Jira operation with valid external confirmation.
# ============================================================================
@pytest.mark.anyio
async def test_01_successful_jira_operation_with_valid_external_confirmation(monkeypatch):
    monkeypatch.setattr(settings, "jira_api_token", "real_live_token_12345")
    monkeypatch.setattr(settings, "jira_user_email", "agent@company.com")
    monkeypatch.setattr(settings, "jira_base_url", "https://live-jira.atlassian.net")
    monkeypatch.setattr(settings, "jira_project_key", "KAN")
    set_execution_context(actor="coordinator", env="sandbox", approver="manager@company.com")

    issue_key = "KAN-101"
    target_status = "In Progress"

    mock_transitions = {"transitions": [{"id": "11", "name": "In Progress"}]}
    mock_status_readback = {"fields": {"status": {"name": "In Progress"}}}

    async def mock_handler(request: httpx.Request):
        url_str = str(request.url)
        if "transitions" in url_str and request.method == "GET":
            return httpx.Response(200, json=mock_transitions)
        elif "transitions" in url_str and request.method == "POST":
            return httpx.Response(204)
        elif f"/issue/{issue_key}" in url_str and request.method == "GET":
            return httpx.Response(200, json=mock_status_readback)
        return httpx.Response(404)

    transport = httpx.MockTransport(mock_handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _RealAsyncClient(transport=transport))

    res = await jira_service.transition_issue(issue_key, target_status)

    assert res.get("status") == "success"
    assert res.get("verified") is True
    assert res.get("transitioned") is True
    assert res.get("simulated") is False
    assert res.get("applied_status") == "In Progress"


# ============================================================================
# Scenario 2: A Jira operation that fails because credentials are missing.
# ============================================================================
@pytest.mark.anyio
async def test_02_jira_operation_fails_when_credentials_missing(monkeypatch):
    monkeypatch.setattr(settings, "jira_api_token", "")
    monkeypatch.setattr(settings, "allow_mocks", False)
    set_execution_context(actor="coordinator", env="sandbox", approver="manager@company.com")

    conn_res = await jira_service.test_connection()
    assert conn_res["status"] == "needs_configuration"
    assert conn_res["connected"] is False

    with pytest.raises(RuntimeError) as exc_info:
        await jira_service.create_issue(JiraIssueCreateRequest(summary="Test Issue", description="Test Description", project_key="KAN"))
    assert "unconfigured" in str(exc_info.value).lower()


# ============================================================================
# Scenario 3: A Jira API permission error or external API failure.
# ============================================================================
@pytest.mark.anyio
async def test_03_jira_api_permission_error_reported_accurately(monkeypatch):
    monkeypatch.setattr(settings, "jira_api_token", "real_token_12345")
    monkeypatch.setattr(settings, "jira_user_email", "agent@company.com")
    monkeypatch.setattr(settings, "jira_base_url", "https://live-jira.atlassian.net")
    set_execution_context(actor="coordinator", env="sandbox", approver="manager@company.com")

    async def mock_handler(request: httpx.Request):
        return httpx.Response(403, text='{"errorMessages":["Forbidden: Insufficient project permissions"]}')

    transport = httpx.MockTransport(mock_handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _RealAsyncClient(transport=transport))

    res = await jira_service.transition_issue("KAN-500", "Resolved")
    assert res.get("status") == "failed"
    assert res.get("transitioned") is False
    assert res.get("verified") is False
    assert "Forbidden" in res.get("error", "")


# ============================================================================
# Scenario 4: A Jira operation whose read-back verification fails.
# ============================================================================
@pytest.mark.anyio
async def test_04_jira_operation_readback_verification_fails(monkeypatch):
    monkeypatch.setattr(settings, "jira_api_token", "real_live_token")
    monkeypatch.setattr(settings, "jira_user_email", "agent@company.com")
    monkeypatch.setattr(settings, "jira_base_url", "https://live-jira.atlassian.net")
    set_execution_context(actor="coordinator", env="sandbox", approver="manager@company.com")

    issue_key = "KAN-202"
    mock_transitions = {"transitions": [{"id": "31", "name": "Resolved"}]}
    mock_readback_mismatch = {"fields": {"status": {"name": "In Progress"}}}

    async def mock_handler(request: httpx.Request):
        url_str = str(request.url)
        if "transitions" in url_str and request.method == "GET":
            return httpx.Response(200, json=mock_transitions)
        elif "transitions" in url_str and request.method == "POST":
            return httpx.Response(204)
        elif f"/issue/{issue_key}" in url_str and request.method == "GET":
            return httpx.Response(200, json=mock_readback_mismatch)
        return httpx.Response(404)

    transport = httpx.MockTransport(mock_handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _RealAsyncClient(transport=transport))

    res = await jira_service.transition_issue(issue_key, "Resolved")
    assert res.get("status") == "verification_failed"
    assert res.get("verified") is False
    assert res.get("transitioned") is False
    assert "verification failed" in res.get("error", "").lower()


# ============================================================================
# Scenario 5: A successful Salesforce operation with valid external confirmation.
# ============================================================================
def test_05_successful_salesforce_operation_with_external_confirmation(monkeypatch):
    monkeypatch.setattr(salesforce_service, "_connected", True)
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")

    mock_sf = MagicMock()
    mock_sf.Account.create.return_value = {"id": "0018b00000XYZ123", "success": True}
    mock_sf.Account.get.return_value = {"Id": "0018b00000XYZ123", "Name": "Verified Enterprise Account"}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res = salesforce_service.create_generic_record("Account", {"Name": "Verified Enterprise Account"})

    assert res.get("status") == "success"
    assert res.get("verified") is True
    assert res.get("simulated") is False
    assert res.get("salesforce_id") == "0018b00000XYZ123"


# ============================================================================
# Scenario 6: A Salesforce operation that fails because credentials are missing.
# ============================================================================
def test_06_salesforce_operation_fails_when_credentials_missing(monkeypatch):
    monkeypatch.setattr(salesforce_service, "_connected", False)
    monkeypatch.setattr(salesforce_service, "sf", None)
    monkeypatch.setattr(settings, "allow_mocks", False)
    monkeypatch.setattr(settings, "sf_client_id", "")
    monkeypatch.setattr(settings, "sf_client_secret", "")
    monkeypatch.setattr(settings, "sf_username", "")
    monkeypatch.setattr(settings, "sf_password", "")
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")

    conn_res = salesforce_service.test_connection()
    assert conn_res["status"] == "needs_configuration"
    assert conn_res["connected"] is False

    with pytest.raises(SalesforceNotConnected):
        salesforce_service.create_case(subject="Test Subject", description="Test Description")


# ============================================================================
# Scenario 7: A Salesforce API permission error or external API failure.
# ============================================================================
def test_07_salesforce_api_permission_error_fails_closed(monkeypatch):
    monkeypatch.setattr(salesforce_service, "_connected", True)
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")

    mock_sf = MagicMock()
    mock_sf.Case.create.side_effect = Exception("INSUFFICIENT_ACCESS_ON_CROSS_REFERENCE_ENTITY: access denied on Case")
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res = salesforce_service.create_case(subject="Denied Ticket", description="Permission error test")
    assert res.get("status") == "failed"
    assert res.get("verified") is False
    assert res.get("success") is False
    assert "INSUFFICIENT_ACCESS" in res.get("error", "")


# ============================================================================
# Scenario 8: A Salesforce operation whose read-back verification fails.
# ============================================================================
def test_08_salesforce_readback_verification_fails(monkeypatch):
    monkeypatch.setattr(salesforce_service, "_connected", True)
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")

    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008b00000ABC999", "success": True}
    mock_sf.Case.get.side_effect = Exception("NOT_FOUND: Provided external id did not match any record")
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res = salesforce_service.create_case(subject="Unverified Record", description="Testing read-back failure")
    assert res.get("status") == "verification_failed"
    assert res.get("verified") is False
    assert res.get("success") is False
    assert "read-back verification failed" in res.get("error", "").lower()


# ============================================================================
# Scenario 9: Mock mode reporting simulation rather than real success.
# ============================================================================
@pytest.mark.anyio
async def test_09_mock_mode_reports_simulation_rather_than_real_success(monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "allow_mocks", True)
    monkeypatch.setattr(settings, "jira_api_token", "")
    monkeypatch.setattr(settings, "jira_user_email", "")
    monkeypatch.setattr(salesforce_service, "_connected", False)
    monkeypatch.setattr(salesforce_service, "sf", None)
    monkeypatch.setattr(settings, "sf_client_id", "")
    monkeypatch.setattr(settings, "sf_client_secret", "")
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")

    jira_res = await jira_service.transition_issue("KAN-999", "Done")
    assert jira_res.get("status") == "simulated"
    assert jira_res.get("simulated") is True
    assert jira_res.get("verified") is False
    assert jira_res.get("transitioned") is False

    sf_res = salesforce_service.create_case(subject="Simulation Case", description="Simulated")
    assert sf_res.get("status") == "simulated"
    assert sf_res.get("simulated") is True
    assert sf_res.get("verified") is False
    assert sf_res.get("success") is False
    assert sf_res.get("salesforce_id") is None


# ============================================================================
# Scenario 10: A real integration failure never silently falling back to mock success.
# ============================================================================
def test_10_real_integration_failure_never_falls_back_to_mock_success(monkeypatch):
    monkeypatch.setattr(settings, "allow_mocks", True)
    monkeypatch.setattr(settings, "sf_client_id", "real_client_id")
    monkeypatch.setattr(settings, "sf_client_secret", "real_client_secret")
    monkeypatch.setattr(salesforce_service, "_connected", True)
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")

    mock_sf = MagicMock()
    mock_sf.Account.create.side_effect = httpx.ConnectTimeout("Connection to api.salesforce.com timed out")
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    res = salesforce_service.create_generic_record("Account", {"Name": "Timeout Corp"})
    assert res.get("status") == "failed"
    assert res.get("success") is False
    assert res.get("verified") is False
    assert not res.get("salesforce_id", "").startswith("0018b")
    assert "timed out" in res.get("error", "").lower()


# ============================================================================
# Scenario 11: Existing policy guards continuing to block unauthorized writes.
# ============================================================================
def test_11_policy_guards_block_unauthorized_writes(monkeypatch):
    monkeypatch.setattr(salesforce_service, "_connected", True)
    set_execution_context(actor="anonymous", env="production")

    with pytest.raises((PolicyViolationError, PolicyApprovalRequiredError)):
        salesforce_service.create_custom_object("SecretObj", "SecretObjs", "SecretObj__c")


# ============================================================================
# Scenario 12: Existing approval and plan-hash protections remaining effective.
# ============================================================================
def test_12_approval_and_plan_hash_protections_effective():
    ticket_id = "KAN-777"
    plan_data = {
        "family": "identity",
        "requester_id": "usr_requester_99",
        "requester_email": "requester@company.com",
        "operations": [{"op": "ASSIGN_PERM_SET", "username_or_email": "user777@company.com", "permission_set_name": "Sales_Console"}]
    }

    # Stage plan and get deterministic hash
    valid_hash = approval_store.stage_pending_plan(ticket_id, plan_data)
    assert valid_hash and len(valid_hash) == 64

    # Tampered plan hash cannot be approved
    tampered_hash = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    with pytest.raises(HTTPException) as exc_info:
        approval_store.record_approval(ticket_id, "usr_approver_01", "approver@company.com", tampered_hash)
    assert exc_info.value.status_code == 409
    assert "Mismatch" in exc_info.value.detail

    # Valid plan hash succeeds
    appr_res = approval_store.record_approval(ticket_id, "usr_approver_01", "approver@company.com", valid_hash)
    assert appr_res["plan_hash"] == valid_hash

    # Single-use protection: replay attempt is blocked
    with pytest.raises(HTTPException) as replay_exc:
        approval_store.record_approval(ticket_id, "usr_approver_01", "approver@company.com", valid_hash)
    assert replay_exc.value.status_code == 409
    assert "Replay" in replay_exc.value.detail


# ============================================================================
# Scenario 13: Sensitive credentials being excluded from error responses and logs.
# ============================================================================
def test_13_sensitive_credentials_excluded_from_errors_and_logs():
    raw_error_jira = "HTTP 401 Unauthorized: Basic dXNlcm5hbWU6c2VjcmV0X2FwaV90b2tlbg== with api_token='sensitive_token_999'"
    sanitized_jira = jira_service._sanitize_error(raw_error_jira)

    assert "Basic [REDACTED]" in sanitized_jira
    assert "dXNlcm5hbWU6c2VjcmV0X2FwaV90b2tlbg==" not in sanitized_jira
    assert "sensitive_token_999" not in sanitized_jira
    assert "api_token=[REDACTED]" in sanitized_jira

    raw_error_sf = "OAuth failed client_secret=very_secret_key_12345 session_id=00D5g000004abc!AQEAQ1234567890"
    sanitized_sf = salesforce_service._sanitize_error(raw_error_sf)

    assert "very_secret_key_12345" not in sanitized_sf
    assert "client_secret=[REDACTED]" in sanitized_sf
    assert "AQEAQ1234567890" not in sanitized_sf


# ============================================================================
# Scenario 14: Existing successful execution and approval workflows continue to work.
# ============================================================================
@pytest.mark.anyio
async def test_14_successful_execution_and_approval_workflow(monkeypatch):
    from app.services.agents.agent_orchestrator import agent_orchestrator

    set_execution_context(actor="coordinator", env="sandbox", approver="manager@company.com")
    ticket_id = "KAN-888"

    monkeypatch.setattr(salesforce_service, "_connected", True)
    mock_sf = MagicMock()
    mock_sf.Case.create.return_value = {"id": "5008b00000VERIFIED", "success": True}
    mock_sf.Case.get.return_value = {"Id": "5008b00000VERIFIED", "Subject": "Approved Plan Ticket"}
    monkeypatch.setattr(salesforce_service, "sf", mock_sf)

    plan = {
        "issue_key": ticket_id,
        "summary": "Approved Plan Ticket",
        "proposed_plan": [
            {
                "step_number": 1,
                "target_system": "Salesforce",
                "action": "CREATE_RECORD",
                "object_name": "Case",
                "payload": {"Subject": "Approved Plan Ticket"}
            }
        ]
    }

    res = await agent_orchestrator.execute_approved_plan(plan)
    assert res.get("status") == "success"
    assert res.get("verified") is True
    assert res.get("success") is True
    assert res.get("sf_id") == "5008b00000VERIFIED"
