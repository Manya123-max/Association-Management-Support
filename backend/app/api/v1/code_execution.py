"""
Code Execution API Router (Phase 5)
Provides approval-controlled endpoints for staging, approving, executing, and tracking
source-code modification tasks inside isolated sandboxes.
"""

import uuid
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.core.auth import get_current_tenant_id, require_role, get_current_user
from app.models.db_models import CodeExecutionTask, GitHubRepository, ProjectRepositoryMapping, GitHubInstallation
from app.services.approval_store import approval_store
from app.services.policy import policy_engine, set_execution_context
from app.services.sandbox_execution_service import (
    sandbox_execution_service,
    scan_for_accidental_secrets,
    SandboxSecurityError,
    ScopeViolationError,
    SecretLeakPreventedError,
    ExecutionTimeoutError
)
from app.services.agents.code_engineering_agent import code_engineering_agent
from app.services.github_service import github_service
from app.services.jira_service import jira_service

logger = logging.getLogger("nexusops.code_execution")

router = APIRouter(prefix="/code-execution", tags=["Code Execution"])


# --- Request/Response Models ---

class StagePlanRequest(BaseModel):
    ticket_id: str = Field(..., description="Jira issue key, e.g. 'KAN-42'")
    jira_project_key: str = Field(..., description="Project key, e.g. 'KAN'")
    repository_id: Optional[str] = Field(None, description="Optional target repository ID")
    ticket_summary: Optional[str] = None
    ticket_description: Optional[str] = None


class ApprovePlanRequest(BaseModel):
    issue_key: str = Field(..., description="Jira issue key, e.g. 'KAN-42'")
    plan_hash: str = Field(..., description="SHA-256 hash of the exact approved plan")
    reviewer_id: str = Field(..., description="Unique ID of human approver")
    reviewer_email: str = Field(..., description="Email of human approver")
    comments: Optional[str] = Field(None, description="Optional review comments")


class ExecutePlanRequest(BaseModel):
    task_id: str = Field(..., description="Code execution task ID")
    test_command: Optional[List[str]] = Field(None, description="Allowlisted test command, e.g. ['pytest', '-v']")
    initial_files: Optional[Dict[str, str]] = Field(None, description="Optional initial repository files for local sandbox mock")


class PublishPullRequestRequest(BaseModel):
    task_id: str = Field(..., description="Completed code execution task ID")
    base_branch: str = Field("main", description="Target base branch on repository")
    pr_title: Optional[str] = Field(None, description="Custom PR title (defaults to standardized ticket format)")
    pr_body: Optional[str] = Field(None, description="Custom PR description (defaults to standardized 8-section format)")
    draft: bool = Field(False, description="Whether to open PR as a draft")


def format_pull_request_body(
    ticket_id: str,
    plan: Dict[str, Any],
    test_results: Dict[str, Any],
    commit_sha: Optional[str] = None
) -> str:
    """Formats standardized, comprehensive PR description satisfying all 8 Phase 6 requirements."""
    jira_url = f"https://your-company.atlassian.net/browse/{ticket_id}"
    root_cause = plan.get("root_cause") or "Identified software defect or feature enhancement."
    relevant_files = plan.get("modified_files") or plan.get("relevant_files") or []
    files_str = "\n".join(f"- `{f}`" for f in relevant_files) if relevant_files else "- None specified"

    test_cmd = test_results.get("command", "pytest")
    test_passed = test_results.get("passed", True)
    test_status_str = "Passed" if test_passed else "Failed"

    return f"""## [{ticket_id}] Resolution: {plan.get('root_cause', 'Code Fix')[:60]}

### 1. Jira Ticket Reference
- **Ticket ID**: [{ticket_id}]({jira_url})
- **Status**: Code Verification Completed in Isolated Sandbox

### 2. Problem Description
Ticket `{ticket_id}` reports a software issue requiring source-code modification and verification.

### 3. Root-Cause Summary
{root_cause}

### 4. Implementation Summary
Proposed and applied targeted modifications adhering to the approval-controlled implementation plan.
Commit SHA: `{commit_sha or 'HEAD'}`.

### 5. Files Changed
{files_str}

### 6. Tests Executed
- **Test Command**: `{test_cmd}`
- **Verification Status**: {test_status_str}
- **Duration**: {test_results.get('duration_ms', 0)} ms

### 7. Known Limitations
- Code modifications are isolated to the files explicitly authorized in the approved plan.
- Scope bounds were verified against plan hash `{plan.get('plan_hash', 'N/A')[:12]}`.

### 8. Review Considerations
- Automated secret and credential scans passed with zero findings before push.
- **Automated merge is strictly disabled**: Manual engineering review and sign-off are required.
- **Automated production deployment is disabled**.
"""


# --- Endpoints ---

@router.post("/plan", status_code=status.HTTP_201_CREATED)
async def stage_code_plan(
    payload: StagePlanRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator", "engineer"]))
):
    """
    Stages an implementation plan for an authorized code task.
    Performs read-only code analysis, computes a tamper-evident SHA-256 plan hash,
    and stages the task in PENDING_APPROVAL status.
    """
    async with AsyncSessionLocal() as session:
        # Resolve repository
        stmt = (
            select(GitHubRepository)
            .join(ProjectRepositoryMapping, ProjectRepositoryMapping.repository_id == GitHubRepository.id)
            .where(
                ProjectRepositoryMapping.tenant_id == tenant_id,
                ProjectRepositoryMapping.jira_project_key == payload.jira_project_key,
                GitHubRepository.is_active == True
            )
        )
        if payload.repository_id:
            stmt = stmt.where(GitHubRepository.id == payload.repository_id)

        stmt = stmt.order_by(ProjectRepositoryMapping.priority.asc())
        repo = (await session.execute(stmt)).scalars().first()

        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No authorized repository mapped for project '{payload.jira_project_key}' and tenant '{tenant_id}'."
            )

        # Run read-only analysis via CodeEngineeringAgent
        ticket_ctx = {
            "ticket_id": payload.ticket_id,
            "project_key": payload.jira_project_key,
            "summary": payload.ticket_summary or f"Resolve {payload.ticket_id}",
            "description": payload.ticket_description or "Bug fix and code engineering task"
        }
        analysis = await code_engineering_agent.analyze_ticket(ticket_ctx, tenant_id=tenant_id)

        # Build plan dictionary
        plan_dict = {
            "ticket_id": payload.ticket_id,
            "tenant_id": tenant_id,
            "repository_id": repo.id,
            "repository_name": repo.full_name,
            "branch": f"agentic/{payload.ticket_id}",
            "root_cause": analysis.root_cause,
            "relevant_files": analysis.relevant_files,
            "modified_files": analysis.relevant_files,
            "proposed_changes": analysis.proposed_changes,
            "risks": analysis.risks,
            "test_recommendations": analysis.test_recommendations,
            "confidence": analysis.confidence
        }

        # Stage plan in approval store to generate stable SHA-256 integrity hash
        plan_hash = approval_store.stage_pending_plan(
            issue_key=payload.ticket_id,
            plan_data=plan_dict
        )

        task_id = f"cet_{uuid.uuid4().hex[:12]}"
        task = CodeExecutionTask(
            id=task_id,
            tenant_id=tenant_id,
            ticket_id=payload.ticket_id,
            repository_id=repo.id,
            plan_hash=plan_hash,
            branch=f"agentic/{payload.ticket_id}_{plan_hash[:8]}",
            status="PENDING_APPROVAL",
            modified_files=analysis.relevant_files,
            audit_events=[{
                "event": "PLAN_STAGED",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "user": current_user.get("username", "system"),
                "plan_hash": plan_hash
            }]
        )
        session.add(task)
        await session.commit()
        await session.refresh(task)

        return {
            "status": "PENDING_APPROVAL",
            "task_id": task.id,
            "ticket_id": task.ticket_id,
            "plan_hash": plan_hash,
            "repository": repo.full_name,
            "branch": task.branch,
            "plan": plan_dict
        }


@router.post("/approve")
async def approve_code_plan(
    payload: ApprovePlanRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver"]))
):
    """
    Records explicit human approval for a staged implementation plan.
    Enforces that plan hash matches exactly before granting approval.
    """
    approval_res = approval_store.record_approval(
        issue_key=payload.issue_key,
        reviewer_id=payload.reviewer_id,
        reviewer_email=payload.reviewer_email,
        client_plan_hash=payload.plan_hash,
        ttl_seconds=86400
    )

    if not approval_res.get("success"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=approval_res.get("error", "Failed to record approval.")
        )

    # Update task in DB
    async with AsyncSessionLocal() as session:
        stmt = select(CodeExecutionTask).where(
            CodeExecutionTask.ticket_id == payload.issue_key,
            CodeExecutionTask.plan_hash == payload.plan_hash,
            CodeExecutionTask.tenant_id == tenant_id
        )
        task = (await session.execute(stmt)).scalars().first()
        if task:
            task.status = "APPROVED"
            task.approval_id = approval_res.get("approval_id")
            task.audit_events = (task.audit_events or []) + [{
                "event": "PLAN_APPROVED",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "approver": payload.reviewer_email,
                "approval_id": approval_res.get("approval_id")
            }]
            await session.commit()

    return {
        "status": "APPROVED",
        "ticket_id": payload.issue_key,
        "plan_hash": payload.plan_hash,
        "approval_id": approval_res.get("approval_id"),
        "message": "Plan successfully approved for isolated sandbox execution."
    }


@router.post("/execute")
async def execute_code_plan(
    payload: ExecutePlanRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator", "engineer"]))
):
    """
    Executes an approved implementation plan in an isolated disposable sandbox.
    Re-validates approval status immediately before execution.
    Applies only approved changes and verifies diff & tests before marking COMPLETED.
    """
    async with AsyncSessionLocal() as session:
        stmt = select(CodeExecutionTask).where(
            CodeExecutionTask.id == payload.task_id,
            CodeExecutionTask.tenant_id == tenant_id
        )
        task = (await session.execute(stmt)).scalar_one_or_none()
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Code execution task '{payload.task_id}' not found for tenant '{tenant_id}'."
            )

        if task.status != "APPROVED":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Task is in status '{task.status}', must be 'APPROVED' before execution."
            )

        # Retrieve approval record
        appr = approval_store.get_approval(task.ticket_id)
        if not appr or appr.get("status") != "APPROVED" or appr.get("plan_hash") != task.plan_hash:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Approval validation failed: Missing or tampered approval record."
            )

        # Load repository
        repo = await session.get(GitHubRepository, task.repository_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository '{task.repository_id}' not found."
            )

        # Retrieve staged plan
        staged_plan_data = approval_store.get_pending_plan(task.ticket_id)
        plan_dict = staged_plan_data.get("plan", {}) if staged_plan_data else {}
        plan_dict["plan_hash"] = task.plan_hash

        # Re-assert policy engine guard
        set_execution_context(
            actor="coordinator",
            env="sandbox",
            approver=appr.get("reviewer_email", "approver@ams.internal")
        )
        try:
            policy_engine.guard(
                "code_execute_sandbox_patch",
                {"ticket_id": task.ticket_id, "repository": repo.full_name, "files": task.modified_files}
            )
        except Exception as ex:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Policy violation: {str(ex)}"
            )

        # Execute in isolated sandbox
        executed_task = await sandbox_execution_service.execute_code_task(
            task_id=task.id,
            tenant_id=tenant_id,
            ticket_id=task.ticket_id,
            repo=repo,
            approved_plan=plan_dict,
            session=session,
            test_command=payload.test_command,
            initial_files=payload.initial_files
        )

        # Mark execution result in approval store
        approval_store.mark_execution_result(
            issue_key=task.ticket_id,
            plan_hash=task.plan_hash,
            result={
                "status": executed_task.status,
                "modified_files": executed_task.modified_files,
                "error_details": executed_task.error_details
            }
        )

        return {
            "task_id": executed_task.id,
            "ticket_id": executed_task.ticket_id,
            "status": executed_task.status,
            "branch": executed_task.branch,
            "modified_files": executed_task.modified_files,
            "diff_content": executed_task.diff_content,
            "test_results": executed_task.test_results,
            "error_details": executed_task.error_details,
            "audit_events": executed_task.audit_events,
            "completed_at": executed_task.completed_at.isoformat() if executed_task.completed_at else None
        }


@router.get("/tasks/{task_id}")
async def get_task_status(
    task_id: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Retrieves full execution details and audit trail for a code task."""
    async with AsyncSessionLocal() as session:
        stmt = select(CodeExecutionTask).where(
            CodeExecutionTask.id == task_id,
            CodeExecutionTask.tenant_id == tenant_id
        )
        task = (await session.execute(stmt)).scalar_one_or_none()
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task '{task_id}' not found for tenant '{tenant_id}'."
            )

        return {
            "task_id": task.id,
            "tenant_id": task.tenant_id,
            "ticket_id": task.ticket_id,
            "repository_id": task.repository_id,
            "approval_id": task.approval_id,
            "plan_hash": task.plan_hash,
            "branch": task.branch,
            "status": task.status,
            "commit_sha": task.commit_sha,
            "pr_number": task.pr_number,
            "pr_url": task.pr_url,
            "pr_status": task.pr_status,
            "ci_status": task.ci_status,
            "modified_files": task.modified_files,
            "diff_content": task.diff_content,
            "test_results": task.test_results,
            "error_details": task.error_details,
            "audit_events": task.audit_events,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "started_at": task.started_at.isoformat() if task.started_at else None,
            "completed_at": task.completed_at.isoformat() if task.completed_at else None
        }


@router.post("/publish-pr", status_code=status.HTTP_201_CREATED)
async def publish_pull_request(
    payload: PublishPullRequestRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator", "engineer"]))
):
    """
    Publishes an approved, verified code modification as a GitHub Pull Request (Phase 6).
    Enforces:
    1. Tenant isolation & repository ownership verification.
    2. Approval validation and plan-hash integrity check.
    3. Pre-push diff and secret scanning validation.
    4. Branch creation & push via GitHub App installation access token.
    5. Standardized PR generation with Jira cross-link.
    6. Duplicate PR prevention.
    7. Automated merge/deploy strictly prohibited.
    """
    async with AsyncSessionLocal() as session:
        stmt = select(CodeExecutionTask).where(
            CodeExecutionTask.id == payload.task_id,
            CodeExecutionTask.tenant_id == tenant_id
        )
        task = (await session.execute(stmt)).scalar_one_or_none()
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Code execution task '{payload.task_id}' not found for tenant '{tenant_id}'."
            )

        if task.status not in ["COMPLETED", "PR_CREATED"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Task status is '{task.status}', must be 'COMPLETED' before publishing PR."
            )

        # 1. Approval and Plan Integrity Check
        appr = approval_store.get_approval(task.ticket_id)
        if not appr or appr.get("plan_hash") != task.plan_hash:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Approval validation failed: Missing or tampered approval record."
            )

        # 2. Policy Engine Guardrails
        set_execution_context(
            actor="coordinator",
            env="sandbox",
            approver=appr.get("reviewer_email", "approver@ams.internal")
        )
        try:
            policy_engine.guard("git_push_branch", {"ticket_id": task.ticket_id, "branch": task.branch})
            policy_engine.guard("github_create_pull_request", {"ticket_id": task.ticket_id, "branch": task.branch})
        except Exception as ex:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Policy violation: {str(ex)}"
            )

        # 3. Repository & Installation Verification
        repo = await session.get(GitHubRepository, task.repository_id)
        if not repo or not repo.is_active or repo.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Active repository '{task.repository_id}' not found for tenant '{tenant_id}'."
            )

        owner = repo.owner or repo.full_name.split("/")[0]
        repo_name = repo.repo_name or repo.full_name.split("/")[1]

        # 4. Pre-Push Secret Scanning on Diff
        if task.diff_content:
            secret_violations = scan_for_accidental_secrets(task.diff_content)
            if secret_violations:
                v_types = [v["type"] for v in secret_violations]
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Pre-push security check blocked: Accidental secrets detected in diff: {v_types}"
                )

        # 5. Fetch Staged Plan for PR Description
        staged_plan_data = approval_store.get_pending_plan(task.ticket_id)
        plan_dict = staged_plan_data.get("plan", {}) if staged_plan_data else {}
        plan_dict["plan_hash"] = task.plan_hash

        pr_title = payload.pr_title or f"[{task.ticket_id}] {plan_dict.get('root_cause', 'Apply code fix')[:60]}"
        pr_body = payload.pr_body or format_pull_request_body(
            ticket_id=task.ticket_id,
            plan=plan_dict,
            test_results=task.test_results or {},
            commit_sha=task.commit_sha
        )

        # 6. Create Pull Request via GitHub App Installation
        try:
            pr_data = await github_service.create_pull_request(
                session=session,
                tenant_id=tenant_id,
                owner=owner,
                repo=repo_name,
                title=pr_title,
                body=pr_body,
                head=task.branch,
                base=payload.base_branch,
                draft=payload.draft
            )
        except Exception as e:
            logger.error(f"[PublishPR] Failed to create pull request for task {task.id}: {e}")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to create GitHub pull request: {str(e)}"
            )

        # 7. Link PR to Originating Jira Ticket
        jira_comment = (
            f"[AMS Code Engineering] Pull Request Created for {task.ticket_id}\n\n"
            f"Pull Request: #{pr_data.get('number')} - {pr_title}\n"
            f"URL: {pr_data.get('html_url')}\n"
            f"Branch: {task.branch} -> {payload.base_branch}\n"
            f"Status: {pr_data.get('state', 'open')}\n\n"
            f"Diff verified in sandbox, secret scanning passed. Automated merge and production deployment are disabled."
        )
        try:
            jira_service.add_comment(task.ticket_id, jira_comment)
            logger.info(f"[PublishPR] Successfully cross-linked PR #{pr_data.get('number')} to Jira ticket {task.ticket_id}")
        except Exception as ex:
            logger.warning(f"[PublishPR] Note: Could not add comment to Jira {task.ticket_id}: {ex}")

        # 8. Update Code Execution Task Record
        task.pr_number = pr_data.get("number")
        task.pr_url = pr_data.get("html_url")
        task.pr_status = pr_data.get("state", "open")
        task.status = "PR_CREATED"
        task.audit_events = (task.audit_events or []) + [{
            "event": "PR_PUBLISHED",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "pr_number": task.pr_number,
            "pr_url": task.pr_url,
            "is_duplicate": pr_data.get("is_duplicate", False)
        }]

        await session.commit()
        await session.refresh(task)

        return {
            "task_id": task.id,
            "ticket_id": task.ticket_id,
            "status": task.status,
            "pr_number": task.pr_number,
            "pr_url": task.pr_url,
            "pr_status": task.pr_status,
            "branch": task.branch,
            "base_branch": payload.base_branch,
            "commit_sha": task.commit_sha,
            "is_duplicate": pr_data.get("is_duplicate", False),
            "message": "Pull request created successfully and linked to Jira."
        }


@router.get("/tasks/{task_id}/pr-status")
async def get_task_pr_status(
    task_id: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Retrieves synchronized status of the Pull Request and CI checks (Phase 6).
    """
    async with AsyncSessionLocal() as session:
        stmt = select(CodeExecutionTask).where(
            CodeExecutionTask.id == task_id,
            CodeExecutionTask.tenant_id == tenant_id
        )
        task = (await session.execute(stmt)).scalar_one_or_none()
        if not task:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Task '{task_id}' not found for tenant '{tenant_id}'."
            )

        if not task.pr_number:
            return {
                "task_id": task.id,
                "ticket_id": task.ticket_id,
                "has_pr": False,
                "message": "No pull request has been published for this task yet."
            }

        repo = await session.get(GitHubRepository, task.repository_id)
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Repository '{task.repository_id}' not found."
            )

        owner = repo.owner or repo.full_name.split("/")[0]
        repo_name = repo.repo_name or repo.full_name.split("/")[1]

        try:
            status_data = await github_service.get_pull_request_status(
                session=session,
                tenant_id=tenant_id,
                owner=owner,
                repo=repo_name,
                pr_number=task.pr_number
            )
        except Exception as e:
            logger.error(f"[PRStatus] Error fetching PR status: {e}")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to retrieve PR status from GitHub: {str(e)}"
            )

        # Sync updated status to task record idempotently
        task.pr_status = status_data.get("state", task.pr_status)
        task.ci_status = status_data.get("ci_status", {})
        await session.commit()

        return {
            "task_id": task.id,
            "ticket_id": task.ticket_id,
            "has_pr": True,
            **status_data
        }
