"""
Unit tests for ImplementationAgentService (Phase 4C).
Tests the complete lifecycle: authorization, preflight checks, baseline snapshotting,
step execution, diff calculation, accidental secret scanning, syntax validation,
and correction retries.
"""

import os
import shutil
import tempfile
from pathlib import Path
import pytest
import asyncio

from app.config import settings
from app.models.engineering_plan_models import (
    EngineeringPlan, FileChangePlanItem, FileAction, RiskSeverity,
    ImplementationStep, PlanStatus
)
from app.models.implementation_models import (
    ImplementationSessionStatus, FileOperation, CheckStatus
)
from app.services.code_engineering.implementation_agent_service import (
    ImplementationAgentService, calculate_sha256, count_diff_lines
)
from app.services.code_engineering.engineering_planner_service import engineering_planner_service
from tests.test_engineering_plan_models import create_sample_plan


def run_coro(coro):
    """Executes coroutine synchronously in sandbox."""
    import asyncio

    async def _run_isolated():
        try:
            return await coro
        finally:
            try:  # pooled asyncpg connections are bound to this loop; drop them before it closes
                from app.db.session import async_engine
                await async_engine.dispose()
            except Exception:
                pass
    return asyncio.run(_run_isolated())


@pytest.fixture
def temp_workspace():
    tmp_dir = Path(tempfile.mkdtemp(prefix="test_impl_ws_")).resolve()
    yield tmp_dir
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_authorization_and_start_implementation(temp_workspace, monkeypatch):
    monkeypatch.setattr(settings, "ai_code_implementation_enabled", True)
    monkeypatch.setattr(settings, "engineering_implementation_enabled", True)

    plan = create_sample_plan(status=PlanStatus.APPROVED)
    plan.metadata.plan_hash = plan.compute_plan_hash()
    engineering_planner_service._in_memory_plans[plan.metadata.plan_id] = plan

    # Create initial file in workspace
    target_file = temp_workspace / "force-app" / "main" / "default" / "classes" / "AccountTriggerHandler.cls"
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_text("public class AccountTriggerHandler {\n    public void handle() {}\n}\n", encoding="utf-8")

    from types import SimpleNamespace

    class _FakeMessages:
        async def create(self, **kwargs):
            return SimpleNamespace(
                stop_reason="end_turn",
                content=[
                    SimpleNamespace(
                        text=(
                            "public class AccountTriggerHandler {\n"
                            "    public void handle() {\n"
                            "        if (Trigger.new == null) return;\n"
                            "    }\n"
                            "}\n"
                        )
                    )
                ],
            )

    class _FakeAnthropicClient:
        messages = _FakeMessages()

    impl_service = ImplementationAgentService()
    monkeypatch.setattr(impl_service, "_get_anthropic_client", lambda: _FakeAnthropicClient())

    # Step 1: Authorize Implementation
    session = run_coro(impl_service.authorize_implementation(
        ticket_id="KAN-25",
        plan_id=plan.metadata.plan_id,
        authorized_by="engineer@ams.internal",
        tenant_id="tenant_default"
    ))

    assert session.status == ImplementationSessionStatus.AUTHORIZED
    assert session.authorization is not None
    assert "force-app/main/default/classes/AccountTriggerHandler.cls" in session.authorization.allowed_files

    # Step 2: Start Implementation
    completed_session = run_coro(impl_service.start_implementation(
        ticket_id="KAN-25",
        session_id=session.session_id,
        operator="engineer@ams.internal",
        tenant_id="tenant_default",
        workspace_path_override=temp_workspace
    ))

    assert completed_session.status in (ImplementationSessionStatus.COMPLETED, ImplementationSessionStatus.COMPLETED_WITH_WARNINGS)
    assert len(completed_session.steps) >= 1
    assert completed_session.steps[0].status == "SUCCESS"
    assert len(completed_session.manifest) == 1
    assert completed_session.manifest[0].file_path == "force-app/main/default/classes/AccountTriggerHandler.cls"
    assert completed_session.metrics.files_modified == 1
    assert completed_session.diff_content != ""

    # Check syntax check passed
    syntax_checks = [c for c in completed_session.validation_checks if c.check_type == "SYNTAX"]
    assert len(syntax_checks) > 0
    assert syntax_checks[0].status == CheckStatus.PASSED


def test_scope_violation_halts_implementation(temp_workspace, monkeypatch):
    monkeypatch.setattr(settings, "ai_code_implementation_enabled", True)

    rogue_plan = create_sample_plan(status=PlanStatus.APPROVED)
    rogue_plan.metadata.plan_id = "eng_plan_rogue_01"
    rogue_plan.metadata.ticket_id = "KAN-26"
    rogue_plan.metadata.plan_hash = rogue_plan.compute_plan_hash()

    # Change step to point to an unauthorized file
    rogue_plan.implementation_steps = [
        ImplementationStep(
            step_number=1,
            description="Attempts to modify an unapproved file",
            target_file="force-app/main/default/classes/UnauthorizedClass.cls",
            expected_outcome="Fail",
            verification_method="Scope check"
        )
    ]

    engineering_planner_service._in_memory_plans[rogue_plan.metadata.plan_id] = rogue_plan
    impl_service = ImplementationAgentService()

    session = run_coro(impl_service.authorize_implementation(
        ticket_id="KAN-26",
        plan_id=rogue_plan.metadata.plan_id,
        authorized_by="engineer@ams.internal",
        tenant_id="tenant_default"
    ))

    executed_session = run_coro(impl_service.start_implementation(
        ticket_id="KAN-26",
        session_id=session.session_id,
        operator="engineer@ams.internal",
        tenant_id="tenant_default",
        workspace_path_override=temp_workspace
    ))

    assert executed_session.status == ImplementationSessionStatus.SCOPE_VIOLATION
    assert "Plan scope breach" in executed_session.failure_reason


def test_syntax_checker_python_and_apex(temp_workspace):
    impl_service = ImplementationAgentService()

    # Valid Python file
    py_valid = temp_workspace / "valid.py"
    py_valid.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    ok, msg = impl_service._check_file_syntax(py_valid)
    assert ok is True

    # Invalid Python file
    py_invalid = temp_workspace / "invalid.py"
    py_invalid.write_text("def add(a, b\n    return a + b\n", encoding="utf-8")
    ok, msg = impl_service._check_file_syntax(py_invalid)
    assert ok is False
    assert "SyntaxError" in msg

    # Valid Apex file
    apex_valid = temp_workspace / "Valid.cls"
    apex_valid.write_text("public class Valid {\n    public void run() {}\n}\n", encoding="utf-8")
    ok, msg = impl_service._check_file_syntax(apex_valid)
    assert ok is True

    # Invalid Apex file with unbalanced braces
    apex_invalid = temp_workspace / "Invalid.cls"
    apex_invalid.write_text("public class Invalid {\n    public void run() {\n}\n", encoding="utf-8")
    ok, msg = impl_service._check_file_syntax(apex_invalid)
    assert ok is False
    assert "brace mismatch" in msg


def test_calculate_sha256_and_count_diff_lines():
    h = calculate_sha256("test-content")
    assert len(h) == 64

    diff = """--- a/foo.txt
+++ b/foo.txt
@@ -1,2 +1,3 @@
 line1
-line2
+line2_modified
+line3_added
"""
    added, removed = count_diff_lines(diff)
    assert added == 2
    assert removed == 1
