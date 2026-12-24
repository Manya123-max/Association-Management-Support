"""
Regression tests for S1 (Org-Derived Policy Environment; Unknown = Production):
1. Unknown / unconfigured Salesforce org resolves policy environment to 'production'.
2. PolicyEngine and set_execution_context default to 'production' when env is omitted.
3. Connected Salesforce org IsSandbox=True -> 'sandbox', IsSandbox=False -> 'production'.
4. POST /tickets/{key}/reset-password uses connected org environment (never hardcoded 'sandbox'),
   blocking unapproved password resets in production/unknown orgs while allowing them in sandbox.
"""

from fastapi.testclient import TestClient
from app.main import app
from app.core.auth import get_current_user
from app.services.policy import PolicyEngine, PolicyDecision, set_execution_context, get_execution_context
from app.services.salesforce_service import salesforce_service


def test_unknown_org_defaults_to_production(monkeypatch):
    salesforce_service.clear_runtime_oauth()
    monkeypatch.setattr(salesforce_service, "is_configured", lambda: False)
    assert salesforce_service.get_policy_environment() == "production"

    set_execution_context(actor="agent")
    assert get_execution_context()["env"] == "production"

    # Missing env in explicit ctx dict also evaluates as production (requires approval for writes)
    res = PolicyEngine.evaluate("salesforce_create_record", {"object_name": "Account"}, {"actor": "agent"})
    assert res["decision"] == PolicyDecision.REQUIRE_APPROVAL


def test_policy_environment_derived_from_connected_org():
    salesforce_service.clear_runtime_oauth()
    try:
        salesforce_service.set_connected_org_metadata(org_id="00D000000000001", is_sandbox=True)
        assert salesforce_service.get_policy_environment() == "sandbox"

        salesforce_service.set_connected_org_metadata(org_id="00D000000000002", is_sandbox=False)
        assert salesforce_service.get_policy_environment() == "production"
    finally:
        salesforce_service.clear_runtime_oauth()


def test_password_reset_respects_connected_org_environment(monkeypatch):
    called = []

    def _fake_reset(username_or_email, new_password=None, require_change_on_login=True, request_key=None):
        called.append((username_or_email, get_execution_context().get("env")))
        # Trigger real PolicyEngine guard like SalesforceService.reset_user_password does
        salesforce_service._guard("ops_reset_password", {"username_or_email": username_or_email})
        return {"success": True, "user_id": "005xx0000001AAA"}

    monkeypatch.setattr(salesforce_service, "reset_user_password", _fake_reset)
    try:
        with TestClient(app) as client:
            app.dependency_overrides[get_current_user] = lambda: {
                "id": "usr_op",
                "username": "op",
                "email": "op@ams.internal",
                "role": "operator",
                "tenant_id": "tenant_default",
            }

            # Case 1: Unknown / Production org -> policy blocks unapproved reset (403)
            salesforce_service.clear_runtime_oauth()
            monkeypatch.setattr(salesforce_service, "is_configured", lambda: False)
            r_prod = client.post(
                "/api/v1/tickets/KAN-PWD1/reset-password",
                json={"username_or_email": "user@example.com", "new_password": "StrongPassword123"},
            )
            assert r_prod.status_code == 403

            # Case 2: Verified Sandbox org -> sets env='sandbox' and succeeds
            salesforce_service.set_connected_org_metadata(org_id="00DSB0000000001", is_sandbox=True)
            r_sb = client.post(
                "/api/v1/tickets/KAN-PWD1/reset-password",
                json={"username_or_email": "user@example.com", "new_password": "StrongPassword123"},
            )
            assert r_sb.status_code == 200
            assert ("user@example.com", "sandbox") in called
    finally:
        app.dependency_overrides.clear()
        salesforce_service.clear_runtime_oauth()
