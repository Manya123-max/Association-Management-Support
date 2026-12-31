"""
Unit tests for ImplementationScopeManager (Phase 4C).
Tests path normalization, directory traversal defense, sensitive file protection,
scope extraction, and explicit implementation authorization gating.
"""

import pytest
from app.models.engineering_plan_models import (
    EngineeringPlan, FileChangePlanItem, FileAction, RiskSeverity, PlanStatus
)
from app.models.implementation_models import FileOperation
from app.services.code_engineering.implementation_scope_manager import (
    ImplementationScopeManager, implementation_scope_manager
)
from app.services.sandbox_execution_service import (
    SandboxSecurityError, ScopeViolationError
)
from tests.test_engineering_plan_models import create_sample_plan


def get_plan(status=PlanStatus.APPROVED, sensitive_file=False):
    plan = create_sample_plan(status=status)
    if sensitive_file:
        plan.file_changes.append(
            FileChangePlanItem(
                file_path=".env",
                file_type="config",
                action=FileAction.MODIFY,
                current_role="Config secrets",
                reason_for_change="Test sensitive guard",
                target_symbols=[],
                line_ranges=[],
                current_behavior="None",
                proposed_behavior="None",
                change_description="Inject secret",
                expected_impact="None",
                risk_level=RiskSeverity.CRITICAL
            )
        )
    return plan


def test_normalize_relative_path_valid():
    norm = ImplementationScopeManager.normalize_relative_path("force-app\\main\\default\\classes\\Foo.cls")
    assert norm == "force-app/main/default/classes/Foo.cls"

    norm2 = ImplementationScopeManager.normalize_relative_path("./src/utils/math.py")
    assert norm2 == "src/utils/math.py"


def test_normalize_relative_path_traversal_blocked():
    with pytest.raises(SandboxSecurityError, match="Path traversal detected"):
        ImplementationScopeManager.normalize_relative_path("../../etc/passwd")

    with pytest.raises(SandboxSecurityError, match="Path traversal detected"):
        ImplementationScopeManager.normalize_relative_path("force-app/../../../secrets.txt")


def test_normalize_relative_path_absolute_blocked():
    with pytest.raises(SandboxSecurityError, match="Absolute paths are forbidden"):
        ImplementationScopeManager.normalize_relative_path("/etc/shadow")

    with pytest.raises(SandboxSecurityError, match="Absolute paths are forbidden"):
        ImplementationScopeManager.normalize_relative_path("C:\\Windows\\System32\\cmd.exe")


def test_sensitive_patterns():
    assert ImplementationScopeManager.is_sensitive_path(".env")
    assert ImplementationScopeManager.is_sensitive_path(".env.production")
    assert ImplementationScopeManager.is_sensitive_path(".git/config")
    assert ImplementationScopeManager.is_sensitive_path(".github/workflows/deploy.yml")
    assert ImplementationScopeManager.is_sensitive_path("id_rsa")
    assert ImplementationScopeManager.is_sensitive_path("server.key")
    assert ImplementationScopeManager.is_sensitive_path("app/core/auth.py")
    assert not ImplementationScopeManager.is_sensitive_path("force-app/main/default/classes/AccountTriggerHandler.cls")


def test_extract_allowed_scope():
    plan = get_plan()
    scope = implementation_scope_manager.extract_allowed_scope(plan)
    assert len(scope) == 1
    assert "force-app/main/default/classes/AccountTriggerHandler.cls" in scope
    assert scope["force-app/main/default/classes/AccountTriggerHandler.cls"].allowed_action == FileOperation.MODIFY


def test_create_authorization_approved():
    plan = get_plan(status=PlanStatus.APPROVED)
    auth = implementation_scope_manager.create_authorization(
        plan=plan,
        authorized_by="lead_eng@ams.internal",
        comments="Approved for sandbox implementation"
    )
    assert auth.authorization_id.startswith("auth_")
    assert auth.ticket_id == "KAN-25"
    assert len(auth.allowed_files) == 1


def test_create_authorization_rejected_for_draft():
    plan = get_plan(status=PlanStatus.DRAFT)
    with pytest.raises(ValueError, match="must be 'APPROVED'"):
        implementation_scope_manager.create_authorization(
            plan=plan,
            authorized_by="lead_eng@ams.internal"
        )


def test_create_authorization_rejected_for_sensitive_file():
    plan = get_plan(status=PlanStatus.APPROVED, sensitive_file=True)
    with pytest.raises(SandboxSecurityError, match="sensitive system files"):
        implementation_scope_manager.create_authorization(
            plan=plan,
            authorized_by="lead_eng@ams.internal"
        )


def test_assert_file_action_permitted_scope_violation():
    plan = get_plan(status=PlanStatus.APPROVED)
    scope = implementation_scope_manager.extract_allowed_scope(plan)

    # Valid modification
    item = implementation_scope_manager.assert_file_action_permitted(
        "force-app/main/default/classes/AccountTriggerHandler.cls",
        FileOperation.MODIFY,
        scope
    )
    assert item is not None

    # Unapproved file modification -> ScopeViolationError
    with pytest.raises(ScopeViolationError, match="Plan scope breach"):
        implementation_scope_manager.assert_file_action_permitted(
            "force-app/main/default/classes/UnauthorizedService.cls",
            FileOperation.MODIFY,
            scope
        )

    # Unapproved action (REMOVE on a file only approved for MODIFY)
    with pytest.raises(ScopeViolationError, match="REMOVE action not permitted"):
        implementation_scope_manager.assert_file_action_permitted(
            "force-app/main/default/classes/AccountTriggerHandler.cls",
            FileOperation.REMOVE,
            scope
        )
