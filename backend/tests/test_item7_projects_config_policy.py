import pytest
from app.config import settings
from app.services.salesforce_service import salesforce_service
from app.services.jira_service import jira_service

def test_model_settings_exist():
    assert hasattr(settings, "model_agent")
    assert hasattr(settings, "model_fast")
    assert settings.model_agent != ""
    assert settings.model_fast != ""

def test_validate_secrets_fails_in_production_with_default_secret():
    from app.config import Settings
    prod_settings = Settings(environment="production", jwt_secret="nexusops_secure_jwt_secret_key_2026")
    with pytest.raises(ValueError, match="SECURITY BLOCKER"):
        prod_settings.validate_secrets()

def test_salesforce_write_methods_enforce_policy_guard(monkeypatch):
    guarded_tools = []
    def mock_guard(tool, args):
        guarded_tools.append(tool)

    monkeypatch.setattr(salesforce_service, "_guard", mock_guard)
    monkeypatch.setattr(settings, "allow_mocks", True)
    monkeypatch.setattr(settings, "environment", "development")

    salesforce_service.create_case({"Subject": "Test Case"})
    assert "salesforce_create_case" in guarded_tools

    salesforce_service.create_drug_demo_visit_record("Dr. Test", "Clinic", "DrugA")
    assert "salesforce_create_drug_demo_visit" in guarded_tools

    salesforce_service.create_custom_object("TestObj", "TestObjs", "TestObj__c")
    assert "salesforce_create_custom_object" in guarded_tools

    salesforce_service.create_custom_field_and_relationship("Account", "FieldA", "Text")
    assert "salesforce_create_custom_field" in guarded_tools

@pytest.mark.asyncio
async def test_jira_write_methods_enforce_policy_guard(monkeypatch):
    guarded_tools = []
    def mock_guard(tool, args):
        guarded_tools.append(tool)

    monkeypatch.setattr(jira_service, "_guard", mock_guard)
    monkeypatch.setattr(settings, "allow_mocks", True)

    await jira_service.add_comment("TEST-01", "Test comment")
    assert "jira_add_comment" in guarded_tools
