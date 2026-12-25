"""
Unified Approval Service coordinating all human approval workflows:
1. Ticket resolution plan approval + execution (tickets.py)
2. Standalone approval request decision + background execution (approvals.py)
3. Code execution plan approval + audit/Jira milestone sync (code_execution.py)
"""
from datetime import datetime, timezone
import logging
import uuid
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.db_models import CodeExecutionTask
from app.services.agent_run_store import agent_run_store
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.approval_request_service import approval_request_service
from app.services.approval_store import approval_store
from app.services.jira_milestone_service import jira_milestone_service
from app.services.jira_service import jira_service
from app.services.job_queue_service import job_queue_service
from app.services.policy import set_execution_context

logger = logging.getLogger(__name__)


class ApprovalService:
    """Centralizes approval validation, self-approval enforcement, and execution handoff."""

    async def get_or_restore_pending_plan(self, issue_key: str) -> Optional[Dict[str, Any]]:
        """Return staged plan from approval_store, restoring from agent_run_store if needed."""
        clean_key = issue_key.upper().strip()
        staged_plan = approval_store.get_pending_plan(clean_key)
        if not staged_plan:
            persisted = await agent_run_store.get_pending_plan(clean_key)
            if persisted and (persisted.get("operations") or persisted.get("proposed_plan")):
                try:
                    approval_store.stage_pending_plan(clean_key, persisted)
                    staged_plan = approval_store.get_pending_plan(clean_key)
                except Exception as exc:
                    logger.warning(f"Could not restore plan from agent_run_store for {clean_key}: {exc}")
        return staged_plan

    def grant_plan_approval(
        self,
        *,
        issue_key: str,
        reviewer_id: str,
        reviewer_email: str,
        client_plan_hash: str,
        ttl_seconds: Optional[int] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Validate staged plan and hash, record approval, and sync agent_run_store."""
        clean_key = issue_key.upper().strip()
        clean_hash = (client_plan_hash or "").strip()
        if not clean_hash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="plan_hash is required",
            )

        staged_plan = approval_store.get_pending_plan(clean_key)
        if not staged_plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No staged pending plan found for ticket {clean_key}.",
            )

        record_kwargs: Dict[str, Any] = {
            "issue_key": clean_key,
            "reviewer_id": reviewer_id,
            "reviewer_email": reviewer_email,
            "client_plan_hash": clean_hash,
        }
        if ttl_seconds is not None:
            record_kwargs["ttl_seconds"] = ttl_seconds

        approval_rec = approval_store.record_approval(**record_kwargs)
        agent_run_store.set_plan_approved_sync(clean_key, reviewer_email, clean_hash)
        return staged_plan, approval_rec

    async def approve_and_execute_ticket_plan(
        self,
        *,
        issue_key: str,
        reviewer_id: str,
        reviewer_email: str,
        client_plan_hash: str,
    ) -> Dict[str, Any]:
        """Approve a staged ticket resolution plan and execute it via agent_orchestrator."""
        clean_key = issue_key.upper().strip()
        staged_plan = await self.get_or_restore_pending_plan(clean_key)
        if not staged_plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No staged pending plan found for ticket {clean_key}.",
            )

        staged_plan, approval_rec = self.grant_plan_approval(
            issue_key=clean_key,
            reviewer_id=reviewer_id,
            reviewer_email=reviewer_email,
            client_plan_hash=client_plan_hash,
        )

        set_execution_context(actor="coordinator", env=staged_plan.get("env"), approver=reviewer_email)
        exec_result = await agent_orchestrator.execute_approved_plan(staged_plan)

        is_success = bool(exec_result.get("success", False))
        is_verified = bool(exec_result.get("verified", False))
        if "readback" in exec_result:
            is_verified = bool(exec_result["readback"].get("verified", False))

        approval_store.mark_execution_result(clean_key, verified=(is_success and is_verified), exec_result=exec_result)

        if is_success and is_verified:
            await jira_service.update_status(clean_key, "Resolved")
            sanitized_summary = (
                f"✅ **[NexusOps] Resolution Plan Approved & Executed**\n\n"
                f"| Metric | Detail |\n"
                f"| :--- | :--- |\n"
                f"| **Ticket Key** | `{clean_key}` |\n"
                f"| **Approver** | `{reviewer_email}` |\n"
                f"| **Plan Hash** | `{approval_rec['plan_hash'][:16]}...` |\n"
                f"| **Execution Status** | **Success (Verified)** |\n"
                f"| **Readback Check** | Verified True |\n"
            )
            await jira_service.add_comment(clean_key, sanitized_summary)
            await agent_run_store.mark_plan_executed(clean_key, exec_result)
            return {
                "success": True,
                "status": "success",
                "issue_key": clean_key,
                "verified": True,
                "approver": reviewer_email,
                "results": exec_result,
                "sf_id": exec_result.get("sf_id"),
                "url": exec_result.get("url"),
            }

        mismatches = exec_result.get("mismatches")
        mismatch_str = (
            "; ".join(str(m) for m in mismatches)
            if isinstance(mismatches, list)
            else str(mismatches)
        ) if mismatches else ""
        err_reason = (
            exec_result.get("error")
            or (f"Readback mismatch: {mismatch_str}" if mismatch_str else "")
            or (f"Execution status: {exec_result.get('status')}" if exec_result.get("status") else "")
            or "Execution verification failed."
        )
        try:
            await jira_service.update_status(clean_key, "Needs Human")
        except Exception as jira_err:
            logger.warning(f"Failed to transition {clean_key} to Needs Human after unverified execution: {jira_err}")

        sanitized_failure = (
            f"⚠️ **[NexusOps] Execution Unverified - Escalated to Needs Human**\n\n"
            f"The resolution plan was approved by `{reviewer_email}`, but post-execution verification failed.\n"
            f"**Reason:** {err_reason}\n\n"
            f"*Ticket transitioned to Needs Human for manual inspection.*"
        )
        await jira_service.add_comment(clean_key, sanitized_failure)
        await agent_run_store.mark_plan_rejected(clean_key, f"Execution unverified: {err_reason}")
        approval_store.clear_ticket(clean_key)
        return {
            "status": "needs_human",
            "issue_key": clean_key,
            "verified": False,
            "approver": reviewer_email,
            "error": f"Execution failed / unverified: {err_reason}",
        }

    async def record_request_decision_and_unlock(
        self,
        *,
        request_id: str,
        decision: str,
        approver_email: str,
        tenant_id: str,
        reviewer_id: Optional[str],
        comments: Optional[str],
        expected_plan_hash: Optional[str],
        decided_via: str,
    ) -> Dict[str, Any]:
        """Record an approval request decision and unlock/enqueue execution if approved."""
        try:
            result = await approval_request_service.record_decision(
                request_id=request_id,
                decision=decision,
                approver_email=approver_email,
                tenant_id=tenant_id,
                comments=comments,
                expected_plan_hash=expected_plan_hash,
            )
            result["decided_via"] = decided_via
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

        if result["status"] == "APPROVED":
            try:
                approval_store.record_approval(
                    issue_key=result["ticket_id"],
                    reviewer_id=reviewer_id or approver_email,
                    reviewer_email=approver_email,
                    client_plan_hash=result["plan_hash"],
                )
                agent_run_store.set_plan_approved_sync(
                    result["ticket_id"], approver_email, result["plan_hash"]
                )
                result["execution_unlocked"] = True
            except Exception as exc:
                logger.warning(f"[Approvals] Decision recorded but execution gate not unlocked for {result['ticket_id']}: {exc}")
                result["execution_unlocked"] = False
                result["warning"] = "Your decision was recorded, but the change was not started. Please open the ticket."
                return result

            try:
                queued = await job_queue_service.enqueue_ticket_resolution(
                    result["ticket_id"],
                    task_type="APPROVED_EXECUTION",
                    priority="High",
                    payload={
                        "approver_email": approver_email,
                        "requester_email": result.get("requested_by"),
                        "approval_request_id": result["request_id"],
                    },
                )
                result["execution_task_id"] = queued.get("task_id")
                result["execution_started"] = True
            except Exception as exc:
                logger.error(f"[Approvals] Could not start the approved change for {result['ticket_id']}: {exc}", exc_info=True)
                result["execution_started"] = False
                result["warning"] = (
                    "Your approval was recorded, but the change could not be started automatically. "
                    "Please open the ticket."
                )
        return result

    async def approve_code_execution_plan(
        self,
        *,
        issue_key: str,
        plan_hash: str,
        tenant_id: str,
        reviewer_id: str,
        reviewer_email: str,
        reviewer_username: str,
    ) -> Dict[str, Any]:
        """Approve a staged code execution plan, enforcing self-approval checks and DB audit trail."""
        async with AsyncSessionLocal() as session:
            stmt = select(CodeExecutionTask).where(
                CodeExecutionTask.ticket_id == issue_key,
                CodeExecutionTask.plan_hash == plan_hash,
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
                    issue_key=issue_key,
                    reviewer_id=reviewer_id,
                    reviewer_email=reviewer_email,
                    client_plan_hash=plan_hash,
                    ttl_seconds=86400,
                )
            except HTTPException:
                raise
            except Exception as exc:
                logger.error(f"[CodeExecutionAPI] Failed to record approval: {exc}", exc_info=True)
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Failed to record approval.",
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
                    "approval_id": approval_id,
                }]
                await session.commit()

            try:
                await jira_milestone_service.sync_milestone(
                    issue_key,
                    "PLAN_APPROVED",
                    {"approver": reviewer_email, "approval_id": approval_id, "plan_hash": plan_hash},
                )
            except Exception as j_err:
                logger.debug(f"[CodeExecution] Jira sync notice on approve: {j_err}")

        return {
            "status": "APPROVED",
            "ticket_id": issue_key,
            "plan_hash": plan_hash,
            "approval_id": approval_id,
            "reviewer_email": reviewer_email,
            "message": "Plan successfully approved for isolated sandbox execution.",
        }


approval_service = ApprovalService()
