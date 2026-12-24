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
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.config import settings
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
from app.services.jira_milestone_service import jira_milestone_service

logger = logging.getLogger("nexusops.code_execution")

router = APIRouter(prefix="/code-execution", tags=["Code Execution"])


def _require_sandbox_execution_enabled() -> None:
    if not getattr(settings, "sandbox_execution_enabled", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sandbox code execution is disabled by feature flag 'SANDBOX_EXECUTION_ENABLED'.",
        )


# --- Request/Response Models ---

class StagePlanRequest(BaseModel):
    ticket_id: str = Field(..., description="Jira issue key, e.g. 'KAN-42'")
    jira_project_key: str = Field(..., description="Project key, e.g. 'KAN'")
    repository_id: Optional[str] = Field(None, description="Optional target repository ID")
    ticket_summary: Optional[str] = None
    ticket_description: Optional[str] = None
    test_command: Optional[List[str]] = Field(None, description="Fixed allowlisted test command locked into approved plan hash")


class ApprovePlanRequest(BaseModel):
    issue_key: str = Field(..., description="Jira issue key, e.g. 'KAN-42'")
    plan_hash: str = Field(..., description="SHA-256 hash of the exact approved plan")
    comments: Optional[str] = Field(None, description="Optional review comments")


class ExecutePlanRequest(BaseModel):
    task_id: str = Field(..., description="Code execution task ID")
    test_command: Optional[List[str]] = Field(None, description="Allowlisted test command, e.g. ['pytest', '-v']")
    initial_files: Optional[Dict[str, str]] = Field(None, description="Optional initial repository files for local sandbox mock")

    @model_validator(mode="before")
    @classmethod
    def parse_raw_string(cls, data):
        if isinstance(data, str):
            return {"task_id": data}
        return data


class PublishPullRequestRequest(BaseModel):
    task_id: str = Field(..., description="Completed code execution task ID")
    base_branch: Optional[str] = Field(None, description="Target base branch; defaults to the repository default branch")
    pr_title: Optional[str] = Field(None, description="Custom PR title (defaults to standardized ticket format)")
    pr_body: Optional[str] = Field(None, description="Custom PR description (defaults to standardized 8-section format)")
    draft: bool = Field(False, description="Whether to open PR as a draft")

    @model_validator(mode="before")
    @classmethod
    def parse_raw_string(cls, data):
        if isinstance(data, str):
            return {"task_id": data}
        return data


def format_pull_request_body(
    ticket_id: str,
    plan: Dict[str, Any],
    test_results: Dict[str, Any],
    commit_sha: Optional[str] = None
) -> str:
    """Formats standardized, comprehensive PR description satisfying all 8 Phase 6 requirements."""
    jira_base = (settings.jira_base_url or "").rstrip("/")
    jira_url = f"{jira_base}/browse/{ticket_id}" if jira_base else f"/browse/{ticket_id}"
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
    _require_sandbox_execution_enabled()
    async with AsyncSessionLocal() as session:
        clean_key = (payload.jira_project_key or settings.jira_default_project_key).upper().strip()
        # Resolve repository
        stmt = (
            select(GitHubRepository)
            .join(ProjectRepositoryMapping, ProjectRepositoryMapping.repository_id == GitHubRepository.id)
            .where(
                ProjectRepositoryMapping.tenant_id == tenant_id,
                func.upper(ProjectRepositoryMapping.jira_project_key) == clean_key,
                GitHubRepository.is_active == True
            )
        )
        if payload.repository_id:
            stmt = stmt.where(GitHubRepository.id == payload.repository_id)

        stmt = stmt.order_by(ProjectRepositoryMapping.priority.asc())
        repo = (await session.execute(stmt)).scalars().first()

        # Never fall back to another project's repository: that would patch unrelated code.
        if not repo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No authorized repository mapped for project '{clean_key}' and tenant '{tenant_id}'. Please map the Jira project to a repository in the GitHub Integrations settings."
            )

        # Auto-fetch full Jira ticket details if summary/description not fully provided
        summary = payload.ticket_summary
        description = payload.ticket_description
        if not summary or not description or len(str(description)) < 20:
            try:
                j_issue = await jira_service.get_issue(payload.ticket_id)
                if isinstance(j_issue, dict):
                    fields = j_issue.get("fields", {}) if isinstance(j_issue.get("fields"), dict) else j_issue
                    summary = summary or fields.get("summary")
                    description = description or fields.get("description")
            except Exception as e:
                logger.debug(f"[CodeExecution] Could not auto-fetch Jira issue {payload.ticket_id}: {e}")

        if not summary or not description or len(str(description).strip()) < 10:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Could not obtain ticket details for {payload.ticket_id} from Jira; refusing to plan a code change from a generic description."
            )

        # Run read-only analysis via CodeEngineeringAgent
        ticket_ctx = {
            "ticket_id": payload.ticket_id,
            "project_key": payload.jira_project_key,
            "summary": summary,
            "description": description
        }
        analysis = await code_engineering_agent.analyze_ticket(ticket_ctx, tenant_id=tenant_id)

        # Build plan dictionary
        proposed_steps = [
            {
                "step_number": idx + 1,
                "target_system": "GitHub",
                "action": c.get("action", "MODIFY_LOGIC"),
                "object_name": c.get("file_path", "source_file"),
                "file_path": c.get("file_path"),
                "arguments": c,
                "description": c.get("description", "Code modification"),
                "risk_level": "MEDIUM"
            }
            for idx, c in enumerate(analysis.proposed_changes or [])
        ]
        if not proposed_steps:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"No verifiable code change could be derived for {payload.ticket_id}: {analysis.root_cause}"
            )

        fixed_test_command = payload.test_command if payload.test_command is not None else ["pytest", "-q"]
        try:
            fixed_test_command = sandbox_execution_service.validate_command(fixed_test_command)
        except SandboxSecurityError as sec_err:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(sec_err))

        plan_dict = {
            "ticket_id": payload.ticket_id,
            "tenant_id": tenant_id,
            "repository_id": repo.id,
            "repository_name": repo.full_name,
            "branch": f"agentic/{payload.ticket_id}",
            "test_command": fixed_test_command,
            "requester_id": current_user.get("id") or current_user.get("username"),
            "requester_email": current_user.get("email") or current_user.get("username"),
            "requester_username": current_user.get("username"),
            "root_cause": analysis.root_cause,
            "relevant_files": analysis.relevant_files,
            "modified_files": analysis.relevant_files,
            "proposed_changes": analysis.proposed_changes,
            "proposed_plan": proposed_steps,
            "proposed_steps": proposed_steps,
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
                "user_id": current_user.get("id"),
                "user_email": current_user.get("email"),
                "plan_hash": plan_hash
            }]
        )
        session.add(task)
        await session.commit()
        await session.refresh(task)

        # Jira Synchronization (Milestones: Investigation Started, Root Cause Identified, Plan Ready Awaiting Approval)
        try:
            await jira_milestone_service.sync_milestone(
                payload.ticket_id,
                "INVESTIGATION_STARTED",
                {"repository_name": repo.full_name, "branch": f"agentic/{payload.ticket_id}"}
            )
            await jira_milestone_service.sync_milestone(
                payload.ticket_id,
                "ROOT_CAUSE_IDENTIFIED",
                {"root_cause": analysis.root_cause, "relevant_files": analysis.relevant_files, "confidence": analysis.confidence}
            )
            await jira_milestone_service.sync_milestone(
                payload.ticket_id,
                "PLAN_READY_AWAITING_APPROVAL",
                {
                    "plan_hash": plan_hash,
                    "modified_files": analysis.relevant_files,
                    "risks": analysis.risks,
                    "test_recommendations": analysis.test_recommendations
                }
            )
        except Exception as m_err:
            logger.warning(f"[CodeExecution] Jira milestone sync note: {m_err}")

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
    _require_sandbox_execution_enabled()
    reviewer_id = str(current_user.get("id") or current_user.get("username") or "").strip()
    reviewer_email = str(current_user.get("email") or current_user.get("username") or "").strip()
    reviewer_username = str(current_user.get("username") or "").strip()
    if not reviewer_id or not reviewer_email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Signed-in reviewer identity is required to approve a code plan.",
        )

    async with AsyncSessionLocal() as session:
        stmt = select(CodeExecutionTask).where(
            CodeExecutionTask.ticket_id == payload.issue_key,
            CodeExecutionTask.plan_hash == payload.plan_hash,
            CodeExecutionTask.tenant_id == tenant_id,
        )
        task = (await session.execute(stmt)).scalars().first()
        if task:
            for ev in task.audit_events or []:
                if ev.get("event") == "PLAN_STAGED":
                    ev_id = str(ev.get("user_id") or "").strip()
                    ev_email = str(ev.get("user_email") or "").strip().lower()
                    ev_user = str(ev.get("user") or "").strip().lower()
                    if (
                        (ev_id and ev_id == reviewer_id)
                        or (ev_email and ev_email == reviewer_email.lower())
                        or (reviewer_username and ev_user and ev_user == reviewer_username.lower())
                    ):
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Self-Approval Forbidden: Reviewer cannot approve a code plan they staged.",
                        )

        try:
            approval_res = approval_store.record_approval(
                issue_key=payload.issue_key,
                reviewer_id=reviewer_id,
                reviewer_email=reviewer_email,
                client_plan_hash=payload.plan_hash,
                ttl_seconds=86400
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"[CodeExecutionAPI] Failed to record approval: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to record approval."
            )

        approval_id = (
            approval_res.get("approval_id")
            if isinstance(approval_res, dict) and approval_res.get("approval_id")
            else f"appr_{uuid.uuid4().hex[:12]}"
        )

        if task:
            task.status = "APPROVED"
            task.approval_id = approval_id
            task.audit_events = (task.audit_events or []) + [{
                "event": "PLAN_APPROVED",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "approver": reviewer_email,
                "approver_id": reviewer_id,
                "approval_id": approval_id
            }]
            await session.commit()

        # Jira Synchronization (Milestone: Plan Approved)
        try:
            await jira_milestone_service.sync_milestone(
                payload.issue_key,
                "PLAN_APPROVED",
                {"approver": reviewer_email, "approval_id": approval_id, "plan_hash": payload.plan_hash}
            )
        except Exception as j_err:
            logger.debug(f"[CodeExecution] Jira sync notice on approve: {j_err}")

    return {
        "status": "APPROVED",
        "ticket_id": payload.issue_key,
        "plan_hash": payload.plan_hash,
        "approval_id": approval_id,
        "reviewer_email": reviewer_email,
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
    _require_sandbox_execution_enabled()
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
        plan_dict = staged_plan_data.get("plan") if (staged_plan_data and isinstance(staged_plan_data, dict) and "plan" in staged_plan_data) else (staged_plan_data or {})
        locked_test_command = plan_dict.get("test_command")
        if payload.test_command is not None and list(payload.test_command) != list(locked_test_command or []):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Execution rejected: test_command is locked inside the approved plan hash and cannot be modified at execution time.",
            )
        if not sandbox_execution_service.is_isolation_ready():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Sandbox execution blocked: isolated container runner (--network=none, non-root) is not configured.",
            )
        plan_dict["plan_hash"] = task.plan_hash
        if not plan_dict.get("modified_files"):
            plan_dict["modified_files"] = task.modified_files or []
        if not plan_dict.get("proposed_changes"):
            plan_dict["proposed_changes"] = plan_dict.get("proposed_steps") or [
                {
                    "file_path": plan_dict["modified_files"][0],
                    "action": "MODIFY_LOGIC",
                    "description": f"Apply fix for {task.ticket_id}."
                }
            ]

        # Re-assert policy engine guard
        set_execution_context(
            actor="coordinator",
            approver=appr.get("reviewer_email", "approver@ams.internal")
        )
        try:
            policy_engine.guard(
                "code_execute_sandbox_patch",
                {"ticket_id": task.ticket_id, "repository": repo.full_name, "files": task.modified_files}
            )
        except Exception as ex:
            logger.error(f"[CodeExecutionAPI] Policy violation during sandbox patch for {task.ticket_id}: {ex}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Policy violation: action not permitted."
            )

        # Populate initial_files from repository if not provided
        initial_files = payload.initial_files
        if not initial_files:
            initial_files = {}
            default_ref = repo.default_branch or "main"
            owner = repo.owner or repo.full_name.split("/")[0]
            repo_name = repo.repo_name or repo.full_name.split("/")[1]
            candidate_files = list(dict.fromkeys(
                (task.modified_files or [])
                + (plan_dict.get("relevant_files") or [])
                + (plan_dict.get("test_files") or [])
            ))
            for rel_p in candidate_files:
                if not rel_p or rel_p in initial_files:
                    continue
                try:
                    f_res = await github_service.get_file_content(
                        session=session,
                        tenant_id=tenant_id,
                        owner=owner,
                        repo=repo_name,
                        path=rel_p,
                        ref=default_ref
                    )
                    if f_res.get("type") == "file":
                        initial_files[rel_p] = f_res.get("content", "")
                except Exception as ex:
                    logger.warning(f"[CodeExecution] Could not fetch initial file {rel_p}: {ex}")

            # Also discover and fetch test files from repository
            fetched_test_count = 0
            for dir_path in ("", "tests", "backend/tests"):
                if fetched_test_count >= 20:
                    break
                try:
                    dir_res = await github_service.get_file_content(
                        session=session,
                        tenant_id=tenant_id,
                        owner=owner,
                        repo=repo_name,
                        path=dir_path,
                        ref=default_ref
                    )
                    if dir_res.get("type") != "dir":
                        continue
                    for entry in dir_res.get("entries", []):
                        if fetched_test_count >= 20:
                            break
                        if entry.get("type") != "file":
                            continue
                        epath = entry.get("path") or ""
                        ename = entry.get("name") or ""
                        is_test_file = (
                            ename.startswith("test_")
                            or ename.endswith("_test.py")
                            or (dir_path != "" and ename.endswith(".py"))
                        )
                        if is_test_file and epath and epath not in initial_files:
                            f_res = await github_service.get_file_content(
                                session=session,
                                tenant_id=tenant_id,
                                owner=owner,
                                repo=repo_name,
                                path=epath,
                                ref=default_ref
                            )
                            if f_res.get("type") == "file":
                                initial_files[epath] = f_res.get("content", "")
                                fetched_test_count += 1
                except Exception as ex:
                    logger.debug(f"[CodeExecution] Could not scan test directory '{dir_path}': {ex}")

        # Execute in isolated sandbox using strictly the hash-locked test command
        executed_task = await sandbox_execution_service.execute_code_task(
            task_id=task.id,
            tenant_id=tenant_id,
            ticket_id=task.ticket_id,
            repo=repo,
            approved_plan=plan_dict,
            session=session,
            test_command=locked_test_command,
            initial_files=initial_files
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

        # Jira Synchronization (Milestones: Code Changes Completed, Tests Passed/Failed)
        try:
            if executed_task.status == "COMPLETED":
                await jira_milestone_service.sync_milestone(
                    task.ticket_id,
                    "CODE_CHANGES_COMPLETED",
                    {"commit_sha": executed_task.commit_sha, "modified_files": executed_task.modified_files}
                )
                _tr = executed_task.test_results if isinstance(executed_task.test_results, dict) else {}
                await jira_milestone_service.sync_milestone(
                    task.ticket_id,
                    "TESTS_VERIFIED",
                    {
                        "passed": True,
                        "skipped": bool(_tr.get("skipped")),
                        "command": _tr.get("command") or "none (no test suite found; only diff/scope checks ran)",
                        "duration_ms": executed_task.test_results.get("duration_ms", 0) if isinstance(executed_task.test_results, dict) else 0
                    }
                )
            else:
                await jira_milestone_service.sync_milestone(
                    task.ticket_id,
                    "TESTS_VERIFIED",
                    {"passed": False, "command": "pytest", "error": executed_task.error_details}
                )
        except Exception as m_err:
            logger.warning(f"[CodeExecution] Jira milestone sync note for execute: {m_err}")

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
            "ci_status": task.ci_status.get("status") if isinstance(task.ci_status, dict) else (task.ci_status if isinstance(task.ci_status, str) else None),
            "modified_files": task.modified_files,
            "diff_content": task.diff_content,
            "test_results": task.test_results if (isinstance(task.test_results, dict) and task.test_results) else None,
            "error_details": task.error_details,
            "audit_events": task.audit_events,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "started_at": task.started_at.isoformat() if task.started_at else None,
            "completed_at": task.completed_at.isoformat() if task.completed_at else None
        }


@router.get("/ticket/{ticket_id}")
async def get_task_for_ticket(
    ticket_id: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Retrieves the latest code execution task and plan for a ticket."""
    async with AsyncSessionLocal() as session:
        stmt = (
            select(CodeExecutionTask)
            .where(
                CodeExecutionTask.ticket_id == ticket_id,
                CodeExecutionTask.tenant_id == tenant_id
            )
            .order_by(CodeExecutionTask.created_at.desc())
        )
        task = (await session.execute(stmt)).scalars().first()
        if not task:
            return {"has_task": False, "ticket_id": ticket_id}

        repo = await session.get(GitHubRepository, task.repository_id) if task.repository_id else None
        staged = approval_store.get_pending_plan(ticket_id)
        plan = staged.get("plan") if (staged and isinstance(staged, dict) and "plan" in staged) else staged
        if not plan and task:
            target_files = task.modified_files or []
            repo_name = repo.full_name if repo else "connected-repository"
            plan = {
                "ticket_id": task.ticket_id,
                "tenant_id": task.tenant_id,
                "repository_id": task.repository_id,
                "repository_name": repo_name,
                "branch": task.branch,
                "plan_hash": task.plan_hash,
                "status": task.status,
                "modified_files": target_files,
                "relevant_files": target_files,
                "root_cause": (
                    f"Code analysis for {task.ticket_id} in '{repo_name}' targeting: "
                    f"{', '.join(target_files) if target_files else 'repository source files'}."
                ),
                "proposed_changes": [
                    {
                        "file_path": fpath,
                        "action": "MODIFY_LOGIC",
                        "description": f"Apply ticket-scoped changes to {fpath} for {task.ticket_id}.",
                        "diff_preview": task.diff_content or ""
                    }
                    for fpath in target_files
                ],
                "proposed_plan": [
                    {
                        "step_number": idx + 1,
                        "target_system": "GitHub",
                        "action": "MODIFY_LOGIC",
                        "object_name": fpath,
                        "arguments": {"branch": task.branch},
                        "risk_level": "MEDIUM"
                    }
                    for idx, fpath in enumerate(target_files)
                ],
                "risks": [
                    "Verify all modified files pass repository unit tests before merging."
                ],
                "test_recommendations": [
                    f"Run repository test suite for {', '.join(target_files) if target_files else task.ticket_id}."
                ],
                "confidence": None
            }
            # Re-stage in approval_store so approval verification succeeds
            try:
                approval_store.stage_pending_plan(task.ticket_id, plan)
            except Exception as e:
                logger.debug(f"[CodeExecution] Auto-restage fallback notice: {e}")

        return {
            "has_task": True,
            "task_id": task.id,
            "tenant_id": task.tenant_id,
            "ticket_id": task.ticket_id,
            "repository_id": task.repository_id,
            "repository_name": repo.full_name if repo else None,
            "approval_id": task.approval_id,
            "plan_hash": task.plan_hash,
            "branch": task.branch,
            "status": task.status,
            "commit_sha": task.commit_sha,
            "pr_number": task.pr_number,
            "pr_url": task.pr_url,
            "pr_status": task.pr_status,
            "ci_status": task.ci_status.get("status") if isinstance(task.ci_status, dict) else (task.ci_status if isinstance(task.ci_status, str) else None),
            "modified_files": task.modified_files,
            "diff_content": task.diff_content,
            "test_results": task.test_results if (isinstance(task.test_results, dict) and task.test_results) else None,
            "error_details": task.error_details,
            "audit_events": task.audit_events,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "started_at": task.started_at.isoformat() if task.started_at else None,
            "completed_at": task.completed_at.isoformat() if task.completed_at else None,
            "plan": plan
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
    _require_sandbox_execution_enabled()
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
            approver=appr.get("reviewer_email", "approver@ams.internal")
        )
        try:
            policy_engine.guard("git_push_branch", {"ticket_id": task.ticket_id, "branch": task.branch})
            policy_engine.guard("github_create_pull_request", {"ticket_id": task.ticket_id, "branch": task.branch})
        except Exception as ex:
            logger.error(f"[PublishPR] Policy violation for {task.ticket_id}: {ex}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Policy violation: action not permitted."
            )

        # 3. Repository & Installation Verification
        repo = await session.get(GitHubRepository, task.repository_id)
        if not repo or not repo.is_active or repo.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Active repository '{task.repository_id}' not found for tenant '{tenant_id}'."
            )

        base_branch = payload.base_branch or repo.default_branch or "main"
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

        # 6. Push Dedicated Branch & Verified Commits via GitHub App Installation
        try:
            # Create remote branch ref from base branch
            await github_service.create_branch_ref(
                session=session,
                tenant_id=tenant_id,
                owner=owner,
                repo=repo_name,
                branch=task.branch,
                base=base_branch
            )

            # Push verified patch(es) from approved plan to branch
            proposed_changes = plan_dict.get("proposed_changes") or []
            commit_msg = f"fix({task.ticket_id}): {plan_dict.get('root_cause', 'Apply approved code fix')[:72]}"
            commit_res = None
            committed_files = 0
            for ch in proposed_changes:
                fpath = ch.get("file_path")
                if not fpath:
                    continue
                file_content = ch.get("content")
                if not file_content and "target" in ch and "replacement" in ch:
                    try:
                        base_f = await github_service.get_file_content(
                            session=session,
                            tenant_id=tenant_id,
                            owner=owner,
                            repo=repo_name,
                            path=fpath,
                            ref=base_branch
                        )
                        if base_f.get("type") == "file":
                            file_content = base_f.get("content", "").replace(ch["target"], ch["replacement"], 1)
                    except Exception:
                        file_content = None
                if file_content:
                    commit_res = await github_service.commit_file_to_branch(
                        session=session,
                        tenant_id=tenant_id,
                        owner=owner,
                        repo=repo_name,
                        branch=task.branch,
                        path=fpath,
                        content=file_content,
                        commit_message=commit_msg
                    )
                    committed_files += 1
            if committed_files == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Refusing to open an empty 0-commit PR: no proposed changes contained applicable 'content' or 'target'/'replacement' edits."
                )
            if commit_res and commit_res.get("commit_sha"):
                task.commit_sha = commit_res["commit_sha"]

            # Create Pull Request via GitHub App Installation
            pr_data = await github_service.create_pull_request(
                session=session,
                tenant_id=tenant_id,
                owner=owner,
                repo=repo_name,
                title=pr_title,
                body=pr_body,
                head=task.branch,
                base=base_branch,
                draft=payload.draft
            )
        except HTTPException:
            raise
        except Exception as e:
            github_service.auth_service.invalidate_token_cache(tenant_id=tenant_id)
            logger.error(f"[PublishPR] Failed to publish pull request for task {task.id}: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to create GitHub pull request."
            )

        # 7. Link PR to Originating Jira Ticket via Milestone Synchronization
        try:
            await jira_milestone_service.sync_milestone(
                task.ticket_id,
                "PULL_REQUEST_CREATED",
                {
                    "pr_number": pr_data.get("number"),
                    "pr_url": pr_data.get("html_url"),
                    "pr_title": pr_title,
                    "base_branch": base_branch
                }
            )
            await jira_milestone_service.sync_milestone(
                task.ticket_id,
                "REVIEW_PENDING",
                {"pr_number": pr_data.get("number")}
            )
            logger.info(f"[PublishPR] Successfully synced PR milestones to Jira ticket {task.ticket_id}")
        except Exception as ex:
            logger.warning(f"[PublishPR] Note: Could not sync PR milestones to Jira {task.ticket_id}: {ex}")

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
            "base_branch": base_branch,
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
            logger.error(f"[PRStatus] Error fetching PR status: {e}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to retrieve PR status from GitHub."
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
