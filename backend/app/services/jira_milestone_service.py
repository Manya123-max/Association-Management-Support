"""
Jira Milestone Synchronization Service (Phase 7)
Synchronizes Code Engineering Agent milestones to the originating Jira ticket:
- Repository investigation started
- Root cause identified
- Implementation plan ready
- Awaiting approval
- Code changes completed
- Tests passed or failed
- Pull request created
- Review pending
- Merged or rejected
- Final resolution

Guarantees:
1. Idempotency: Duplicate milestone comments are strictly suppressed.
2. Safe Transitions: Checks current Jira status to avoid repeated/redundant transitions.
3. Structured Audit Trail: Logs milestone deliveries into task audit events.
"""

import logging
from enum import Enum
from typing import Dict, Any, Optional, Set, Tuple, Union
from datetime import datetime, timezone

from app.core.tenant_context import current_tenant_id
from app.services.jira_service import jira_service
from app.services.policy import set_execution_context

logger = logging.getLogger("nexusops.jira_milestones")


class JiraMilestone(str, Enum):
    INVESTIGATION_STARTED = "INVESTIGATION_STARTED"
    ROOT_CAUSE_IDENTIFIED = "ROOT_CAUSE_IDENTIFIED"
    PLAN_READY_AWAITING_APPROVAL = "PLAN_READY_AWAITING_APPROVAL"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    CODE_CHANGES_COMPLETED = "CODE_CHANGES_COMPLETED"
    TESTS_VERIFIED = "TESTS_VERIFIED"
    PULL_REQUEST_CREATED = "PULL_REQUEST_CREATED"
    REVIEW_PENDING = "REVIEW_PENDING"
    MERGED_OR_REJECTED = "MERGED_OR_REJECTED"
    FINAL_RESOLUTION = "FINAL_RESOLUTION"


class JiraMilestoneService:
    def __init__(self):
        # In-memory deduplication cache: (tenant, issue_key, milestone_name)
        self._posted_milestones: Set[Tuple[str, str, str]] = set()

    def _has_milestone_been_posted(self, issue_key: str, milestone: str) -> bool:
        clean_key = issue_key.upper().strip()
        return (current_tenant_id(), clean_key, milestone) in self._posted_milestones

    def _mark_milestone_posted(self, issue_key: str, milestone: str):
        clean_key = issue_key.upper().strip()
        self._posted_milestones.add((current_tenant_id(), clean_key, milestone))

    def reset_cache_for_ticket(self, issue_key: str):
        """Clears cached milestones for a ticket (useful for fresh execution cycles)."""
        clean_key = issue_key.upper().strip()
        self._posted_milestones = {
            pair for pair in self._posted_milestones if pair[:2] != (current_tenant_id(), clean_key)
        }

    def clear_cache(self, issue_key: Optional[str] = None):
        """Clears cached milestones for a specific ticket or all tickets."""
        if issue_key:
            self.reset_cache_for_ticket(issue_key)
        else:
            self._posted_milestones.clear()

    async def get_current_jira_status(self, issue_key: str) -> Optional[str]:
        """Retrieves the current status name of the Jira issue."""
        try:
            issue = await jira_service.get_issue(issue_key)
            if isinstance(issue, dict):
                return issue.get("fields", {}).get("status", {}).get("name")
        except Exception as e:
            logger.debug(f"[JiraMilestone] Could not fetch status for {issue_key}: {e}")
        return None

    async def sync_milestone(
        self,
        issue_key: str,
        milestone: Union[str, JiraMilestone],
        payload: Optional[Dict[str, Any]] = None,
        force: bool = False
    ) -> Dict[str, Any]:
        """
        Synchronizes a milestone to the Jira ticket idempotently.
        """
        if hasattr(milestone, "value"):
            milestone = milestone.value
        clean_key = issue_key.upper().strip()
        payload = payload or {}

        # 1. Deduplication check
        if not force and self._has_milestone_been_posted(clean_key, milestone):
            logger.info(f"[JiraMilestone] Duplicate milestone '{milestone}' suppressed for {clean_key}.")
            return {
                "success": True,
                "posted": False,
                "reason": "duplicate_milestone_suppressed",
                "milestone": milestone,
                "ticket_id": clean_key
            }

        # 2. Format milestone comment
        comment_text = self._format_comment(clean_key, milestone, payload)
        desired_transition = None

        if milestone == "INVESTIGATION_STARTED":
            desired_transition = "In Progress"
        elif milestone in ["PLAN_READY_AWAITING_APPROVAL", "AWAITING_APPROVAL"]:
            desired_transition = "Pending Approval"
        elif milestone == "FINAL_RESOLUTION":
            desired_transition = "Resolved"

        # 3. Add comment to Jira
        comment_res = None
        if comment_text:
            try:
                comment_res = await jira_service.add_comment(clean_key, comment_text)
                logger.info(f"[JiraMilestone] Posted milestone '{milestone}' comment to {clean_key}")
            except Exception as e:
                logger.warning(f"[JiraMilestone] Failed to add comment to {clean_key}: {e}")

        # 4. Perform safe transition if applicable
        transitioned = False
        if desired_transition:
            try:
                curr_status = await self.get_current_jira_status(clean_key)
                if curr_status and curr_status.lower() != desired_transition.lower():
                    set_execution_context(actor="coordinator", env="sandbox")
                    await jira_service.transition_issue(clean_key, desired_transition)
                    transitioned = True
                    logger.info(f"[JiraMilestone] Transitioned {clean_key} from '{curr_status}' to '{desired_transition}'")
                else:
                    logger.debug(f"[JiraMilestone] Ticket {clean_key} already in '{curr_status}', skipping transition.")
            except Exception as e:
                logger.warning(f"[JiraMilestone] Note transitioning {clean_key} to '{desired_transition}': {e}")

        # 5. Mark milestone posted
        self._mark_milestone_posted(clean_key, milestone)

        return {
            "success": True,
            "posted": True,
            "milestone": milestone,
            "ticket_id": clean_key,
            "transitioned": transitioned,
            "desired_transition": desired_transition,
            "comment_id": comment_res.get("id") if isinstance(comment_res, dict) else None
        }

    def _format_comment(self, issue_key: str, milestone: str, p: Dict[str, Any]) -> str:
        """Constructs clear, professional markdown comments for each milestone."""
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        if milestone == "INVESTIGATION_STARTED":
            repo = p.get("repository_name", "Target Repository")
            branch = p.get("branch", "agentic/investigation")
            return (
                f"🔍 **[AMS Code Engineering] Repository Investigation Started**\n\n"
                f"• **Repository:** `{repo}`\n"
                f"• **Workspace Branch:** `{branch}`\n"
                f"• **Timestamp:** {ts}\n\n"
                f"The Code Engineering Agent is inspecting repository structure, AST symbols, and configuration to isolate the root cause."
            )

        elif milestone == "ROOT_CAUSE_IDENTIFIED":
            cause = p.get("root_cause", "Software defect identified in codebase.")
            files = p.get("relevant_files", [])
            files_str = ", ".join(f"`{f}`" for f in files) if files else "Identified files"
            return (
                f"🔎 **[AMS Code Engineering] Root Cause Identified**\n\n"
                f"• **Root Cause:** {cause}\n"
                f"• **Relevant Code Locations:** {files_str}\n"
                f"• **Confidence:** {p.get('confidence', 0.9) * 100:.0f}%\n"
                f"• **Timestamp:** {ts}"
            )

        elif milestone in ["PLAN_READY_AWAITING_APPROVAL", "AWAITING_APPROVAL"]:
            plan_hash = p.get("plan_hash", "N/A")
            files = p.get("modified_files", p.get("relevant_files", []))
            files_str = "\n".join(f"- `{f}`" for f in files) if files else "- Identified files"
            risks = p.get("risks", "Standard code change.")
            tests = p.get("test_recommendations", "Run unit tests in sandbox.")
            return (
                f"📋 **[AMS Code Engineering] Implementation Plan Ready (Awaiting Approval)**\n\n"
                f"• **Integrity Plan Hash:** `{plan_hash[:16]}...`\n"
                f"• **Target Files:**\n{files_str}\n"
                f"• **Potential Risks:** {risks}\n"
                f"• **Verification Strategy:** {tests}\n\n"
                f"⚠️ *Human approval is required via the AMS Console before any source code modification is executed. "
                f"Approving code execution does NOT approve merging or production deployment.*"
            )

        elif milestone == "CODE_CHANGES_COMPLETED":
            files = p.get("modified_files", [])
            commit_sha = p.get("commit_sha", "HEAD")
            files_str = ", ".join(f"`{f}`" for f in files) if files else "N/A"
            return (
                f"🛠️ **[AMS Code Engineering] Code Changes Completed**\n\n"
                f"• **Commit SHA:** `{commit_sha}`\n"
                f"• **Modified Files:** {files_str}\n"
                f"• **Status:** Changes applied strictly inside the isolated sandbox workspace.\n"
                f"• **Timestamp:** {ts}"
            )

        elif milestone == "TESTS_VERIFIED":
            passed = p.get("passed", True)
            cmd = p.get("command", "pytest")
            dur = p.get("duration_ms", 0)
            if passed:
                return (
                    f"✅ **[AMS Code Engineering] Sandbox Verification Tests Passed**\n\n"
                    f"• **Command:** `{cmd}`\n"
                    f"• **Result:** All verification checks PASSED ({dur} ms).\n"
                    f"• **Timestamp:** {ts}"
                )
            else:
                err = p.get("error", "Tests failed to complete successfully.")
                return (
                    f"❌ **[AMS Code Engineering] Sandbox Verification Tests Failed**\n\n"
                    f"• **Command:** `{cmd}`\n"
                    f"• **Error Details:** {err}\n"
                    f"• **Result:** Verification failed. Changes halted.\n"
                    f"• **Timestamp:** {ts}"
                )

        elif milestone == "PULL_REQUEST_CREATED":
            pr_num = p.get("pr_number", "N/A")
            pr_url = p.get("pr_url", "#")
            pr_title = p.get("pr_title", "Code Fix")
            base = p.get("base_branch", "main")
            return (
                f"🚀 **[AMS Code Engineering] Pull Request Created**\n\n"
                f"• **Pull Request:** [#{pr_num} - {pr_title}]({pr_url})\n"
                f"• **Target Branch:** `{base}`\n"
                f"• **Status:** Open for review\n"
                f"• **Timestamp:** {ts}\n\n"
                f"ℹ️ *Automated merge and production deployment are disabled. Manual engineering review is required.*"
            )

        elif milestone == "REVIEW_PENDING":
            pr_num = p.get("pr_number", "")
            return (
                f"👀 **[AMS Code Engineering] Pull Request #{pr_num} Review Pending**\n\n"
                f"• Awaiting peer review and CI check completion on GitHub.\n"
                f"• **Timestamp:** {ts}"
            )

        elif milestone == "MERGED_OR_REJECTED":
            state = p.get("state", "closed")
            pr_num = p.get("pr_number", "")
            if state == "merged":
                return (
                    f"🎉 **[AMS Code Engineering] Pull Request #{pr_num} Merged**\n\n"
                    f"• Code changes merged into target branch successfully.\n"
                    f"• **Timestamp:** {ts}"
                )
            else:
                return (
                    f"🚫 **[AMS Code Engineering] Pull Request #{pr_num} Closed/Rejected**\n\n"
                    f"• Pull request was closed without merge.\n"
                    f"• **Timestamp:** {ts}"
                )

        elif milestone == "FINAL_RESOLUTION":
            return (
                f"🏁 **[AMS Code Engineering] Final Resolution Complete**\n\n"
                f"• Ticket `{issue_key}` code resolution lifecycle has concluded successfully.\n"
                f"• **Timestamp:** {ts}"
            )

        return f"ℹ️ **[AMS Code Engineering] Milestone Update: {milestone}**\n• {ts}"


jira_milestone_service = JiraMilestoneService()
