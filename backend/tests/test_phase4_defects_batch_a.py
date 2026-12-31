"""
Failing-first tests for Phase 4 functional defects batch A (F1, F2, F3, F7, F8, F15).
"""
import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


def test_f1_f2_coordinator_module_exposes_salesforce_service_and_settings():
    import importlib
    import sys
    importlib.import_module("app.services.agents.coordinator_agent")
    mod = sys.modules["app.services.agents.coordinator_agent"]
    assert hasattr(mod, "salesforce_service"), "F1: coordinator_agent must import salesforce_service"
    assert hasattr(mod, "settings"), "F2: coordinator_agent must import settings"


def test_f3_ops_reactivate_user_registered_and_policy_enforced():
    from app.services.policy import (
        KNOWN_MCP_TOOLS,
        WRITE_TOOLS,
        policy_engine,
        set_execution_context,
    )

    assert "ops_reactivate_user" in KNOWN_MCP_TOOLS
    assert "ops_reactivate_user" in WRITE_TOOLS

    set_execution_context(actor="agent", env="production", approver=None)
    from app.services.policy import get_execution_context
    res = policy_engine.evaluate("ops_reactivate_user", {"username_or_email": "alice@example.com"}, get_execution_context())
    assert res["decision"] == "REQUIRE_APPROVAL"

    set_execution_context(actor="coordinator", env="production", approver="approver@example.com")
    res_ok = policy_engine.evaluate("ops_reactivate_user", {"username_or_email": "alice@example.com"}, get_execution_context())
    assert res_ok["decision"] == "ALLOW"


@pytest.mark.asyncio
async def test_f7_ops_mcp_service_imports_data_loader_agent():
    from app.services import ops_mcp_service as mod
    from app.services.policy import set_execution_context

    assert hasattr(mod, "data_loader_agent"), "F7: ops_mcp_service must import data_loader_agent"

    set_execution_context(actor="coordinator", env="sandbox", approver="approver@example.com")
    with patch.object(
        mod.data_loader_agent,
        "load_from_jira_ticket",
        new=AsyncMock(return_value={"success": True, "issue_key": "KAN-99"}),
    ) as mocked_load:
        out = await mod.ops_mcp_registry.execute_tool(
            "ops_hierarchical_bulk_load",
            {"issue_key": "kan-99"},
        )
    assert out["success"] is True
    mocked_load.assert_awaited_once_with(issue_key="KAN-99", override_object=None)


@pytest.mark.asyncio
async def test_f8_apex_code_context_passes_jira_project_key():
    from app.services.code_engineering.apex_code_context_service import apex_code_context_service

    fake_repo = SimpleNamespace(full_name="org/salesforce-app", default_branch="main")
    mock_session = MagicMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)

    with patch(
        "app.services.code_engineering.apex_code_context_service.AsyncSessionLocal",
        return_value=mock_session,
    ), patch(
        "app.services.code_engineering.apex_code_context_service.tenant_repository_service.resolve_repository_for_ticket",
        new=AsyncMock(return_value=fake_repo),
    ) as mocked_resolve:
        result = await apex_code_context_service.resolve_repository(
            tenant_id="tenant_default",
            project_key="CRM",
        )

    assert result == ("org/salesforce-app", "main")
    mocked_resolve.assert_awaited_once()
    kwargs = mocked_resolve.await_args.kwargs
    assert kwargs["jira_project_key"] == "CRM"


@pytest.mark.asyncio
async def test_f15_engineering_planning_context_builder_imports_select():
    from app.services.code_engineering import engineering_planning_context_builder as mod
    assert hasattr(mod, "select"), "F15: engineering_planning_context_builder must import select"
