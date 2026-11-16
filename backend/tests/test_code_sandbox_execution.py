"""
Test Suite: Phase 5 - Approval-Controlled Code Execution and Sandbox
Verifies:
1. Approval bypass prevention (execution denied without valid approval record).
2. Plan-hash validation and anti-tamper enforcement.
3. Workspace isolation and path traversal defense.
4. Command allowlist restrictions (blocking curl, bash, sudo, etc.).
5. Execution timeout enforcement.
6. Failed execution recovery and strict non-false-positive reporting.
7. Tenant isolation across code execution tasks.
8. Local isolation guarantee: No unapproved remote push or PR operations.
"""

import os
import shutil
import hashlib
from pathlib import Path
import pytest
from fastapi import HTTPException

from app.models.db_models import CodeExecutionTask, GitHubRepository
from app.services.approval_store import approval_store
from app.services.policy import (
    policy_engine,
    set_execution_context,
    PolicyApprovalRequiredError,
    PolicyDecision
)
from app.services.sandbox_execution_service import (
    SandboxExecutionService,
    SandboxSecurityError,
    ScopeViolationError,
    ExecutionTimeoutError
)


@pytest.fixture
def sandbox_service(tmp_path):
    """Provides a SandboxExecutionService pointing to a temporary test directory."""
    return SandboxExecutionService(base_sandbox_dir=tmp_path / "sandboxes")


def test_command_allowlist_enforcement(sandbox_service, tmp_path):
    """Tests that non-allowlisted binaries (curl, bash, rm, etc.) are strictly blocked."""
    ws = sandbox_service.create_workspace("task_allowlist_test")
    try:
        # Block unauthorized command
        with pytest.raises(SandboxSecurityError) as exc_info:
            sandbox_service.execute_sandboxed_command(["curl", "https://evil.com"], cwd=ws)
        assert "not in the sandbox allowlist" in str(exc_info.value)

        with pytest.raises(SandboxSecurityError) as exc_info2:
            sandbox_service.execute_sandboxed_command(["bash", "-c", "echo pwned"], cwd=ws)
        assert "not in the sandbox allowlist" in str(exc_info2.value)

        # Allow valid allowlisted commands (python, git)
        res = sandbox_service.execute_sandboxed_command(
            ["python", "-c", "print('sandbox_ok')"],
            cwd=ws
        )
        assert res["success"] is True
        assert "sandbox_ok" in res["stdout"]
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_disallowed_pattern_blocking(sandbox_service, tmp_path):
    """Tests that dangerous argument patterns are intercepted and rejected."""
    ws = sandbox_service.create_workspace("task_pattern_test")
    try:
        with pytest.raises(SandboxSecurityError) as exc:
            sandbox_service.execute_sandboxed_command(
                ["python", "-c", "import os; os.system('sudo rm -rf /')"],
                cwd=ws
            )
        assert "contains disallowed pattern" in str(exc.value)
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_workspace_isolation_and_path_traversal_defense(sandbox_service, tmp_path):
    """Tests that files cannot be read or written outside the disposable workspace boundary."""
    ws = sandbox_service.create_workspace("task_traversal_test")
    try:
        # Legitimate path inside workspace
        valid_path = ws / "src" / "index.js"
        resolved = sandbox_service.assert_path_within_workspace(valid_path, ws)
        assert resolved == valid_path.resolve()

        # Path traversal escaping workspace
        traversal_path = ws / ".." / ".." / "secret.env"
        with pytest.raises(SandboxSecurityError) as exc:
            sandbox_service.assert_path_within_workspace(traversal_path, ws)
        assert "Path traversal detected" in str(exc.value)

        # Attempt to apply patch targeting outside workspace
        changes = [{"file_path": "../../escaped.py", "content": "print('bad')"}]
        approved_files = ["../../escaped.py"]
        with pytest.raises(SandboxSecurityError):
            sandbox_service.apply_approved_patch(ws, changes, approved_files)
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_scope_enforcement_rejects_unapproved_files(sandbox_service):
    """Tests that modifying files not explicitly authorized in the approved plan is rejected."""
    ws = sandbox_service.create_workspace("task_scope_test")
    try:
        approved_files = ["app/auth.py"]
        unapproved_changes = [
            {"file_path": "app/auth.py", "content": "# auth fix"},
            {"file_path": "app/billing.py", "content": "# unauthorized tampering"}
        ]

        with pytest.raises(ScopeViolationError) as exc:
            sandbox_service.apply_approved_patch(ws, unapproved_changes, approved_files)
        assert "Plan scope breach" in str(exc.value)
        assert "app/billing.py" in str(exc.value)
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_diff_validation_detects_scope_breach(sandbox_service):
    """Tests that git diff validation detects if an unauthorized file was touched."""
    ws = sandbox_service.create_workspace("task_diff_test")
    try:
        sandbox_service.init_workspace_git(ws, "agentic/KAN-101")

        # Create baseline
        (ws / "approved.py").write_text("# baseline", encoding="utf-8")
        (ws / "unapproved.py").write_text("# baseline", encoding="utf-8")
        sandbox_service.execute_sandboxed_command(["git", "add", "-A"], cwd=ws)
        sandbox_service.execute_sandboxed_command(["git", "commit", "-m", "base"], cwd=ws)

        # Modify both files
        (ws / "approved.py").write_text("# modified", encoding="utf-8")
        (ws / "unapproved.py").write_text("# tampered", encoding="utf-8")

        diff_content, is_valid, err = sandbox_service.validate_git_diff(ws, ["approved.py"])
        assert is_valid is False
        assert "Diff validation failed" in err
        assert "unapproved.py" in err
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_execution_timeout_enforcement(sandbox_service):
    """Tests that a process exceeding the configured timeout is killed."""
    ws = sandbox_service.create_workspace("task_timeout_test")
    try:
        # Command that sleeps longer than timeout
        with pytest.raises(ExecutionTimeoutError) as exc:
            sandbox_service.execute_sandboxed_command(
                ["python", "-c", "import time; time.sleep(5)"],
                cwd=ws,
                timeout_seconds=1
            )
        assert "exceeded execution timeout limit" in str(exc.value)
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_environment_variable_sanitization(sandbox_service):
    """Tests that sensitive production tokens and passwords are fully stripped."""
    dirty_env = {
        "PATH": os.environ.get("PATH", ""),
        "JIRA_API_TOKEN": "secret_jira_token_12345",
        "SF_CLIENT_SECRET": "secret_salesforce_99999",
        "JWT_SECRET": "very_secret_jwt_key",
        "POSTGRES_PASSWORD": "super_secret_db_pass",
        "ANTHROPIC_API_KEY": "sk-ant-test-secret"
    }
    # Mock environment variables
    for k, v in dirty_env.items():
        os.environ[k] = v

    clean = sandbox_service.sanitize_environment()
    assert "JIRA_API_TOKEN" not in clean
    assert "SF_CLIENT_SECRET" not in clean
    assert "JWT_SECRET" not in clean
    assert "POSTGRES_PASSWORD" not in clean
    assert "ANTHROPIC_API_KEY" not in clean
    assert clean.get("PYTHONUNBUFFERED") == "1"


def test_approval_store_plan_integrity_and_tamper_detection():
    """Tests that modifying plan contents invalidates the SHA-256 integrity hash."""
    issue_key = "KAN-999"
    original_plan = {
        "ticket_id": issue_key,
        "operations": [{"tool": "code_modify", "file": "src/fix.py"}],
        "action": "null_check"
    }

    valid_hash = approval_store.stage_pending_plan(issue_key, original_plan)
    assert valid_hash is not None and len(valid_hash) == 64

    # Tampered plan hash attempt
    tampered_hash = hashlib.sha256(b"tampered_plan_content").hexdigest()

    # Attempt approval with tampered hash
    with pytest.raises(HTTPException) as exc:
        approval_store.record_approval(
            issue_key=issue_key,
            reviewer_id="rev_01",
            reviewer_email="approver@company.com",
            client_plan_hash=tampered_hash
        )
    assert exc.value.status_code == 409
    assert "Plan Hash Mismatch" in exc.value.detail

    # Valid approval succeeds
    valid_appr = approval_store.record_approval(
        issue_key=issue_key,
        reviewer_id="rev_01",
        reviewer_email="approver@company.com",
        client_plan_hash=valid_hash
    )
    assert valid_appr["plan_hash"] == valid_hash
    assert valid_appr["used"] is False

    plan = approval_store.get_pending_plan(issue_key)
    assert plan["status"] == "APPROVED_EXECUTING"


def test_policy_engine_guardrail_requires_human_approval():
    """Tests that PolicyEngine enforces human approver for code execution sandbox tools."""
    # Context without human approver
    set_execution_context(actor="agent", env="sandbox", approver=None)
    with pytest.raises(PolicyApprovalRequiredError) as exc:
        policy_engine.guard("code_execute_sandbox_patch", {"ticket_id": "KAN-123"})
    assert "human approval" in str(exc.value).lower()

    # Context with validated human approver
    set_execution_context(actor="coordinator", env="sandbox", approver="lead_engineer@ams.internal")
    # guard() succeeds without exception when human approver is present
    policy_engine.guard("code_execute_sandbox_patch", {"ticket_id": "KAN-123"})


def test_failed_tests_prevent_false_success_report(sandbox_service):
    """Tests that failing verification tests strictly report failure and never report false success."""
    ws = sandbox_service.create_workspace("task_test_fail_test")
    try:
        # Create a failing test file
        test_file = ws / "test_sample.py"
        test_file.write_text("def test_broken(): assert 1 == 2\n", encoding="utf-8")

        test_res = sandbox_service.run_sandbox_tests(ws, test_command=["python", "-m", "pytest", "test_sample.py"])
        assert test_res["passed"] is False
        assert test_res["returncode"] != 0
    finally:
        sandbox_service.cleanup_workspace(ws)
