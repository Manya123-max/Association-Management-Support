import pytest
from app.config import settings
from app.services.salesforce_service import salesforce_service, SalesforceNotConnected
from app.services.policy import set_execution_context

from app.services.policy import PolicyApprovalRequiredError

def test_disconnected_and_mocks_off_raises_exception(monkeypatch):
    monkeypatch.setattr(salesforce_service, "sf", None)
    monkeypatch.setattr(salesforce_service, "_connected", False)
    monkeypatch.setattr(settings, "allow_mocks", False)
    monkeypatch.setattr(settings, "sf_client_id", "")
    monkeypatch.setattr(settings, "sf_client_secret", "")
    monkeypatch.setattr(settings, "sf_username", "")
    monkeypatch.setattr(settings, "sf_password", "")
    set_execution_context(actor="coordinator", env="sandbox", approver="admin@company.com")

    methods_to_test = [
        lambda: salesforce_service.create_custom_object("Test", "Tests", "Test__c"),
        lambda: salesforce_service.create_custom_field_and_relationship("Case", "Test_Field", "Text"),
        lambda: salesforce_service.get_object_schema("Case"),
        lambda: salesforce_service.get_sobject_relationships("Case"),
        lambda: salesforce_service.bulk_insert_or_upsert("Case", [{"Subject": "Test"}]),
        lambda: salesforce_service.query_user("testuser@company.com"),
        lambda: salesforce_service.provision_user("testuser@company.com", "User"),
        lambda: salesforce_service.deactivate_user("testuser@company.com"),
        lambda: salesforce_service.assign_permission_set("testuser@company.com", "Sales_Console"),
        lambda: salesforce_service.remove_permission_set("testuser@company.com", "Sales_Console"),
        lambda: salesforce_service.assign_permission_set_license("testuser@company.com", "Sales_License"),
        lambda: salesforce_service.remove_permission_set_license("testuser@company.com", "Sales_License"),
    ]

    for fn in methods_to_test:
        with pytest.raises((SalesforceNotConnected, RuntimeError, PolicyApprovalRequiredError)):
            fn()

@pytest.mark.asyncio
async def test_failed_step_yields_verified_false():
    from app.services.agents.agent_orchestrator import agent_orchestrator
    plan = {
        "issue_key": "KAN-301",
        "proposed_plan": [
            {
                "step_number": 1,
                "target_system": "Salesforce",
                "action": "NON_EXISTENT_INVALID_ACTION",
                "object_name": "Case",
                "payload": {}
            }
        ]
    }
    res = await agent_orchestrator.execute_approved_plan(plan)
    assert res.get("success") is False, f"Expected success=False, got {res.get('success')}"
    assert res.get("verified") is False, f"Expected verified=False, got {res.get('verified')}"
