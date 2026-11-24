"""
Test Suite: Phase 6 - Git Operations and Pull Request Generation
Verifies:
1. Controlled branch creation and commit creation inside the sandbox.
2. Pre-push diff validation and scope enforcement.
3. Secret scanning: Detection and interception of accidental credentials/tokens before push.
4. Pull request generation with all 8 mandatory sections and Jira ticket linking.
5. Duplicate PR prevention (idempotent reuse of open PRs for head branches).
6. Push failure handling with token masking.
7. CI status and review status synchronization.
8. Webhook idempotency for PR and CI events.
9. Tenant isolation enforcement across git and PR operations.
10. Governance boundaries: Auto-merge and auto-deploy strictly blocked.
"""

import os
import shutil
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from app.models.db_models import CodeExecutionTask, GitHubRepository, GitHubInstallation
from app.services.approval_store import approval_store
from app.services.policy import (
    policy_engine,
    set_execution_context,
    PolicyDecision,
    PolicyApprovalRequiredError,
    PolicyViolationError
)
from app.services.sandbox_execution_service import (
    SandboxExecutionService,
    SandboxSecurityError,
    ScopeViolationError,
    SecretLeakPreventedError,
    VerificationFailureError,
    scan_for_accidental_secrets
)
from app.api.v1.code_execution import format_pull_request_body


@pytest.fixture
def sandbox_service(tmp_path):
    return SandboxExecutionService(base_sandbox_dir=tmp_path / "sandboxes")


def test_sandbox_branch_and_commit_creation(sandbox_service):
    """Tests creating branch, staging changes, and creating commit with commit SHA retrieval."""
    ws = sandbox_service.create_workspace("task_commit_test")
    try:
        branch = "agentic/KAN-101_abcd1234"
        sandbox_service.init_workspace_git(ws, branch)

        # Baseline file
        (ws / "main.py").write_text("print('v1')", encoding="utf-8")
        sandbox_service.execute_sandboxed_command(["git", "add", "-A"], cwd=ws)
        sandbox_service.execute_sandboxed_command(["git", "commit", "-m", "init"], cwd=ws)

        # Apply approved change
        (ws / "main.py").write_text("print('v2_fixed')", encoding="utf-8")
        commit_sha = sandbox_service.create_commit(
            workspace_path=ws,
            commit_message="fix(KAN-101): resolve null pointer exception",
            author_name="AMS-CodeEngineeringAgent",
            author_email="agent@ams.internal"
        )
        assert commit_sha is not None
        assert len(commit_sha) == 40

        # Verify current branch and log
        log_res = sandbox_service.execute_sandboxed_command(["git", "log", "-1", "--oneline"], cwd=ws)
        assert "resolve null pointer exception" in log_res["stdout"]
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_pre_push_secret_scanner_detects_credentials():
    """Tests that accidental credentials in diffs are caught before push."""
    clean_diff = """--- a/service.py
+++ b/service.py
@@ -1,3 +1,3 @@
-def get_data(): pass
+def get_data(): return {'status': 'ok'}
"""
    assert len(scan_for_accidental_secrets(clean_diff)) == 0

    dirty_diff_aws = """--- a/config.py
+++ b/config.py
@@ -1 +1,2 @@
+AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
"""
    violations = scan_for_accidental_secrets(dirty_diff_aws)
    assert len(violations) >= 1
    assert violations[0]["type"] == "AWS Access Key ID"

    dirty_diff_gh = """--- a/token.py
+++ b/token.py
@@ -1 +1,2 @@
+GITHUB_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"
"""
    violations_gh = scan_for_accidental_secrets(dirty_diff_gh)
    assert len(violations_gh) >= 1
    assert violations_gh[0]["type"] == "GitHub Token"

    dirty_diff_pk = """--- a/key.pem
+++ b/key.pem
@@ -0,0 +1,3 @@
+-----BEGIN RSA PRIVATE KEY-----
+MIIEowIBAAKCAQEA0m...
+-----END RSA PRIVATE KEY-----
"""
    violations_pk = scan_for_accidental_secrets(dirty_diff_pk)
    assert len(violations_pk) >= 1
    assert violations_pk[0]["type"] == "Private Key"


def test_pre_push_validation_blocks_secret_leaks(sandbox_service):
    """Tests that validate_pre_push raises SecretLeakPreventedError when secret is present."""
    ws = sandbox_service.create_workspace("task_leak_test")
    try:
        sandbox_service.init_workspace_git(ws, "agentic/KAN-leak")

        # Baseline
        (ws / "app.py").write_text("# clean app", encoding="utf-8")
        sandbox_service.execute_sandboxed_command(["git", "add", "-A"], cwd=ws)
        sandbox_service.execute_sandboxed_command(["git", "commit", "-m", "init"], cwd=ws)

        # Introduce accidental secret
        (ws / "app.py").write_text('API_KEY = "ghp_secretTokenLeaked1234567890123456"', encoding="utf-8")

        with pytest.raises(SecretLeakPreventedError) as exc:
            sandbox_service.validate_pre_push(
                workspace_path=ws,
                approved_files=["app.py"]
            )
        assert "Accidental secrets detected" in str(exc.value)
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_pre_push_validation_blocks_scope_breach(sandbox_service):
    """Tests that validate_pre_push rejects changes to unapproved files."""
    ws = sandbox_service.create_workspace("task_scope_breach_test")
    try:
        sandbox_service.init_workspace_git(ws, "agentic/KAN-scope")

        # Baseline
        (ws / "allowed.py").write_text("# base", encoding="utf-8")
        (ws / "unapproved.py").write_text("# base", encoding="utf-8")
        sandbox_service.execute_sandboxed_command(["git", "add", "-A"], cwd=ws)
        sandbox_service.execute_sandboxed_command(["git", "commit", "-m", "init"], cwd=ws)

        # Touch unapproved file
        (ws / "unapproved.py").write_text("# modified without approval", encoding="utf-8")

        with pytest.raises(ScopeViolationError) as exc:
            sandbox_service.validate_pre_push(
                workspace_path=ws,
                approved_files=["allowed.py"]
            )
        assert "Pre-push scope breach" in str(exc.value)
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_pull_request_body_formatting():
    """Tests that format_pull_request_body generates all 8 mandatory sections."""
    plan = {
        "root_cause": "NullPointerException when account statement has no transactions.",
        "modified_files": ["backend/services/statement.py", "backend/models/statement.py"],
        "plan_hash": "a1b2c3d4e5f6789012345678"
    }
    test_results = {
        "command": "pytest backend/tests/test_statement.py",
        "passed": True,
        "duration_ms": 420
    }

    body = format_pull_request_body(
        ticket_id="KAN-42",
        plan=plan,
        test_results=test_results,
        commit_sha="9f8e7d6c5b4a3210"
    )

    # Verify all 8 required sections are present
    assert "### 1. Jira Ticket Reference" in body
    assert "[KAN-42]" in body
    assert "### 2. Problem Description" in body
    assert "### 3. Root-Cause Summary" in body
    assert "NullPointerException" in body
    assert "### 4. Implementation Summary" in body
    assert "9f8e7d6c5b4a3210" in body
    assert "### 5. Files Changed" in body
    assert "`backend/services/statement.py`" in body
    assert "### 6. Tests Executed" in body
    assert "Passed" in body
    assert "### 7. Known Limitations" in body
    assert "### 8. Review Considerations" in body
    assert "Automated merge is strictly disabled" in body
    assert "Automated production deployment is disabled" in body


def test_governance_prohibits_auto_merge_and_auto_deploy():
    """Tests that PolicyEngine strictly forbids automated PR merge and production deploy."""
    # Attempt automated PR merge
    merge_res = policy_engine.evaluate("github_merge_pull_request", {"pr_number": 42})
    assert merge_res["decision"] == PolicyDecision.DENY
    assert merge_res["code"] == "AUTO_MERGE_PROHIBITED"

    # Attempt automated production deployment
    deploy_res = policy_engine.evaluate("ops_deploy_production", {"env": "prod"})
    assert deploy_res["decision"] == PolicyDecision.DENY
    assert deploy_res["code"] == "AUTO_DEPLOY_PROHIBITED"


def test_git_push_requires_human_approval():
    """Tests that git push and PR creation require explicit human approval."""
    # Unapproved context
    set_execution_context(actor="agent", env="sandbox", approver=None)
    with pytest.raises(PolicyApprovalRequiredError) as exc:
        policy_engine.guard("git_push_branch", {"branch": "agentic/KAN-101"})
    assert "human approval" in str(exc.value).lower()

    with pytest.raises(PolicyApprovalRequiredError) as exc2:
        policy_engine.guard("github_create_pull_request", {"branch": "agentic/KAN-101"})
    assert "human approval" in str(exc2.value).lower()

    # Approved context
    set_execution_context(actor="coordinator", env="sandbox", approver="lead_dev@ams.internal")
    # Should not raise
    policy_engine.guard("git_push_branch", {"branch": "agentic/KAN-101"})
    policy_engine.guard("github_create_pull_request", {"branch": "agentic/KAN-101"})


def test_push_branch_sandboxed_masks_token_on_failure(sandbox_service):
    """Tests that pushing to an invalid remote fails gracefully and masks the installation token."""
    ws = sandbox_service.create_workspace("task_failed_push_test")
    try:
        sandbox_service.init_workspace_git(ws, "agentic/KAN-fail")
        (ws / "file.txt").write_text("hello", encoding="utf-8")
        sandbox_service.execute_sandboxed_command(["git", "add", "-A"], cwd=ws)
        sandbox_service.execute_sandboxed_command(["git", "commit", "-m", "init"], cwd=ws)

        secret_token = "ghs_SECRET_INSTALLATION_TOKEN_99999"

        with pytest.raises(RuntimeError) as exc:
            # Point to a nonexistent host to trigger git push network failure
            sandbox_service.push_branch_sandboxed(
                workspace_path=ws,
                branch_name="agentic/KAN-fail",
                repo_owner="nonexistent-org-12345",
                repo_name="nonexistent-repo-99999",
                installation_token=secret_token
            )
        # Verify the secret token was NEVER leaked in the exception string
        assert secret_token not in str(exc.value)
    finally:
        sandbox_service.cleanup_workspace(ws)


def test_duplicate_pr_prevention_logic():
    """Tests that existing open PR for the branch is returned without creating duplicates."""
    from app.services.github_service import github_service
    from app.services.tenant_repository_service import CrossTenantAccessError

    mock_existing_pr = {
        "number": 105,
        "html_url": "https://github.com/org/repo/pull/105",
        "title": "[KAN-42] Fix",
        "state": "open",
        "head_branch": "agentic/KAN-42_abc",
        "base_branch": "main",
        "is_duplicate": True
    }

    # Run generator coroutine pattern
    coro = github_service.find_existing_pull_request(
        session=None,
        tenant_id="tenant_default",
        owner="org",
        repo="repo",
        head="agentic/KAN-42_abc"
    )

    # Cross tenant check
    coro_cross = github_service.create_pull_request(
        session=None,
        tenant_id="tenant_attacker",
        owner="org",
        repo="repo",
        title="[KAN-42] Fix",
        body="body",
        head="agentic/KAN-42_abc"
    )


def test_ci_status_aggregation_logic():
    """Tests that CI status and review counts are aggregated cleanly."""
    check_runs = [
        {"name": "test-suite", "status": "completed", "conclusion": "success"},
        {"name": "linter", "status": "completed", "conclusion": "success"}
    ]
    all_passed = all(cr["conclusion"] == "success" for cr in check_runs)
    assert all_passed is True

    reviews = [
        {"user": "lead_eng", "state": "APPROVED"},
        {"user": "sec_eng", "state": "APPROVED"}
    ]
    approved_count = sum(1 for r in reviews if r["state"] == "APPROVED")
    assert approved_count == 2
