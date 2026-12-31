"""
What happens after someone approves.

Approving from an email or from the Approvals page has to do the same thing as approving in the
workspace: carry out the plan, check by reading the result back, update Jira, and tell whoever
raised the request. This is the one place that sequence lives, so every approval route behaves
identically.

The completion message is only sent when the readback actually verified. Telling someone their
access is ready when it may not be is worse than telling them nothing.
"""
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, select

from app.config import settings
from app.core.tenant_context import current_tenant
from app.db.session import AsyncSessionLocal
from app.models.db_models import ApprovalRequest
from app.services.approval_emails import completed_email, could_not_complete_email
from app.services.approval_store import approval_store
from app.services.email_service import email_service
from app.services.jira_service import jira_service
from app.services.license_compatibility_service import (
    license_compatibility_service,
    looks_like_a_licence_refusal,
)
from app.services.notification_service import notification_service

logger = logging.getLogger("approval_execution")


def describe_changes(plan: Dict[str, Any]) -> List[str]:
    """Plain-language list of what the plan actually did, from its own operations."""
    lines: List[str] = []
    for op in plan.get("operations") or []:
        if op.get("status") == "already_done":
            continue
        action = str(op.get("op") or "step").replace("_", " ")
        target = (
            op.get("permission_set_label") or op.get("permission_set_name")
            or op.get("license_developer_name") or op.get("profile_name") or op.get("role_name")
        )
        who = op.get("username_or_email")
        piece = action
        if target:
            piece += f" '{target}'"
        if who:
            piece += f" for {who}"
        lines.append(piece)
    return lines or ["The requested change was applied."]


class ApprovalExecutionService:

    def _ticket_url(self, issue_key: str) -> str:
        base = (settings.approval_console_base_url or settings.ams_public_url or "").rstrip("/")
        return f"{base}/tickets/{issue_key}" if base else ""

    async def _requester_for(self, issue_key: str, given: Optional[str]) -> Optional[str]:
        if given:
            return given
        try:
            async with AsyncSessionLocal() as session:
                stmt = (
                    select(ApprovalRequest)
                    .where(ApprovalRequest.ticket_id == issue_key.upper())
                    .order_by(desc(ApprovalRequest.created_at))
                    .limit(1)
                )
                row = (await session.execute(stmt)).scalars().first()
                return row.requested_by if row else None
        except Exception as e:
            logger.warning(f"[ApprovalExecution] Could not find who raised {issue_key}: {e}")
            return None

    async def _tell_requester(
        self, issue_key: str, requester: Optional[str], title: str, verified: bool,
        changes: List[str], reason: str, request_id: Optional[str]
    ) -> None:
        """Never raises: a notification problem must not change the outcome of the work."""
        if not requester:
            return
        try:
            name = requester.split("@")[0].replace(".", " ").title()
            url = self._ticket_url(issue_key)
            if verified:
                message = completed_email(
                    requester_name=name, ticket_id=issue_key, title=title,
                    what_changed=changes, ticket_url=url,
                )
                purpose, dedupe = "approval_completed", f"approval_completed:{request_id or issue_key}"
            else:
                message = could_not_complete_email(
                    requester_name=name, ticket_id=issue_key, title=title,
                    reason=reason, ticket_url=url,
                )
                purpose, dedupe = "approval_failed", f"approval_failed:{request_id or issue_key}"

            await email_service.queue(
                to_email=requester,
                subject=message["subject"],
                body_text=message["text"],
                body_html=message["html"],
                purpose=purpose,
                related_type="approval_request",
                related_id=request_id or issue_key,
                dedupe_key=dedupe,
            )
            notification_service.add_notification(
                ticket_id=issue_key,
                notif_type="auto-resolved" if verified else "escalated",
                title=f"{issue_key} is done" if verified else f"{issue_key} needs a person to finish it",
                message="; ".join(changes) if verified else reason,
                severity="success" if verified else "warning",
                summary=title,
                recipient_email=requester,
            )
        except Exception as e:
            logger.warning(f"[ApprovalExecution] Could not tell {requester} about {issue_key}: {e}")

    async def _learn_from_licences(
        self, plan: Dict[str, Any], exec_result: Dict[str, Any], verified: bool, ticket_id: str
    ) -> None:
        """
        Records what this org just demonstrated about licence pairings, so the same request is
        answered up front next time instead of being sent for approval and then refused.
        Never raises: this is bookkeeping, not part of the outcome.
        """
        try:
            user_licence = plan.get("user_license_name")
            required = plan.get("permission_set_licenses") or []
            if not user_licence or not required:
                return

            from app.services.approver_directory_service import approver_directory_service
            identity = await approver_directory_service.get_connection_identity()
            if not identity.salesforce_org_id:
                return

            error_text = str(exec_result.get("error") or exec_result)
            refused_on_licence = looks_like_a_licence_refusal(error_text)
            if not verified and not refused_on_licence:
                # It failed for some other reason, which says nothing about licences.
                return

            for psl in required:
                await license_compatibility_service.record(
                    salesforce_org_id=identity.salesforce_org_id,
                    user_license_name=user_licence,
                    permission_set_license=psl,
                    is_compatible=verified,
                    evidence=("Assigned successfully." if verified else error_text),
                    ticket_id=ticket_id,
                    tenant_id=current_tenant(),
                )
        except Exception as e:
            logger.warning(f"[ApprovalExecution] Could not record licence notes for {ticket_id}: {e}")

    async def execute_after_approval(
        self,
        issue_key: str,
        approver_email: str,
        *,
        requester_email: Optional[str] = None,
        approval_request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Carries out an already-approved plan and reports the outcome. Never raises."""
        clean_key = (issue_key or "").upper().strip()
        from app.services.agents.agent_orchestrator import agent_orchestrator
        from app.services.agent_run_store import agent_run_store
        from app.services.policy import set_execution_context

        staged_plan = approval_store.get_pending_plan(clean_key)
        if not staged_plan:
            try:
                persisted = await agent_run_store.get_pending_plan(clean_key)
                if persisted and (persisted.get("operations") or persisted.get("proposed_plan")):
                    approval_store.stage_pending_plan(clean_key, persisted)
                    staged_plan = approval_store.get_pending_plan(clean_key)
            except Exception as e:
                logger.warning(f"[ApprovalExecution] Could not restore the plan for {clean_key}: {e}")
        if not staged_plan:
            logger.error(f"[ApprovalExecution] No plan is staged for {clean_key}; nothing was executed.")
            return {"executed": False, "verified": False, "reason": "no_staged_plan"}

        title = staged_plan.get("plan_summary") or clean_key
        requester = await self._requester_for(clean_key, requester_email)

        from app.services.platform_connection_service import binding_problem
        problem = binding_problem(staged_plan)
        if problem:
            # Jira is left alone: the default site may have changed, and the same key there is another ticket.
            logger.error(f"[ApprovalExecution] {clean_key} was not executed: {problem}")
            approval_store.mark_execution_result(clean_key, verified=False, exec_result={"error": problem})
            await self._tell_requester(
                clean_key, requester, title, False, describe_changes(staged_plan), problem, approval_request_id
            )
            return {"executed": False, "verified": False, "reason": problem}

        set_execution_context(actor="coordinator", approver=approver_email)
        try:
            exec_result = await agent_orchestrator.execute_approved_plan(staged_plan)
        except Exception as e:
            logger.error(f"[ApprovalExecution] Execution failed for {clean_key}: {e}", exc_info=True)
            exec_result = {"success": False, "verified": False, "error": str(e)}

        verified = bool(exec_result.get("success")) and bool(exec_result.get("verified"))
        if "readback" in exec_result:
            verified = bool(exec_result.get("success")) and bool(exec_result["readback"].get("verified"))

        try:
            approval_store.mark_execution_result(clean_key, verified=verified, exec_result=exec_result)
        except Exception as e:
            logger.warning(f"[ApprovalExecution] Could not record the execution result for {clean_key}: {e}")

        await self._learn_from_licences(staged_plan, exec_result, verified, clean_key)

        changes = describe_changes(staged_plan)
        # Each part is a separate fallback; a conditional inside an `or` chain would bind
        # to the whole chain and swallow the earlier values.
        mismatches = exec_result.get("mismatches")
        status_text = exec_result.get("status")
        reason = (
            exec_result.get("error")
            or (f"Readback mismatch: {mismatches}" if mismatches else "")
            or (f"Execution status: {status_text}" if status_text else "")
            or "The change could not be verified after it ran."
        )

        try:
            if verified:
                await jira_service.update_status(clean_key, "Resolved")
                await jira_service.add_comment(
                    clean_key,
                    f"**[NexusOps] Approved change completed and verified**\n\n"
                    f"Approved by `{approver_email}`.\n\n"
                    + "\n".join(f"- {c}" for c in changes)
                    + "\n\nThe result was read back from Salesforce and matched what was expected."
                )
                await agent_run_store.mark_plan_executed(clean_key, exec_result)
            else:
                await jira_service.update_status(clean_key, "Needs Human")
                await jira_service.add_comment(
                    clean_key,
                    f"**[NexusOps] Approved change could not be verified**\n\n"
                    f"Approved by `{approver_email}`, but the result could not be confirmed.\n"
                    f"**Reason:** {reason}\n\n*Passed to a person to look at.*"
                )
                await agent_run_store.mark_plan_rejected(clean_key, f"Execution unverified: {reason}")
                approval_store.clear_ticket(clean_key)
        except Exception as e:
            logger.warning(f"[ApprovalExecution] Could not update Jira for {clean_key}: {e}")

        await self._tell_requester(clean_key, requester, title, verified, changes, reason, approval_request_id)

        logger.info(f"[ApprovalExecution] {clean_key} executed (verified={verified}) after approval by {approver_email}")
        return {
            "executed": True,
            "verified": verified,
            "issue_key": clean_key,
            "approver": approver_email,
            "changes": changes,
            "reason": None if verified else reason,
            "result": exec_result,
        }


approval_execution_service = ApprovalExecutionService()
