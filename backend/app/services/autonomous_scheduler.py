"""
Autonomous Queue Worker & Daily/Periodic Background Scheduler.
Continuously or periodically scans Jira for newly raised tickets:
- Low & Medium Effort: Autonomously resolved via Claude SDK Agent in Salesforce.
- High Effort & Security Sensitive: Halts in Awaiting Approval and alerts human manager.
"""
import asyncio
import time
import logging
from typing import Dict, Any, List, Optional

from app.services.jira_service import jira_service
from app.services.claude_agent_service import claude_agent_service
from app.services.notification_service import notification_service
from app.config import settings

logger = logging.getLogger("autonomous_scheduler")
logger.setLevel(logging.INFO)


class AutonomousSchedulerService:
    def __init__(self):
        self.enabled: bool = True
        self.poll_interval_seconds: int = 30  # Responsive: 30 seconds for near real-time background processing
        self._task: Optional[asyncio.Task] = None
        self._is_processing: bool = False
        self.last_run_timestamp: Optional[float] = None
        self.total_processed_count: int = 0
        self.total_auto_resolved: int = 0
        self.total_awaiting_approval: int = 0

    def get_status(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "is_running": self._task is not None and not self._task.done(),
            "is_processing_queue": self._is_processing,
            "poll_interval_seconds": self.poll_interval_seconds,
            "last_run_timestamp": self.last_run_timestamp,
            "last_run_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.last_run_timestamp)) if self.last_run_timestamp else None,
            "total_processed": self.total_processed_count,
            "total_auto_resolved": self.total_auto_resolved,
            "total_awaiting_approval": self.total_awaiting_approval
        }

    def toggle(self, enable: Optional[bool] = None) -> bool:
        if enable is None:
            self.enabled = not self.enabled
        else:
            self.enabled = enable
        logger.info(f"Autonomous Scheduler enabled state set to: {self.enabled}")
        return self.enabled

    async def process_queue_once(self) -> Dict[str, Any]:
        """
        Processes open tickets in FIFO queue order:
        1. Low/Medium effort -> Solved autonomously with Claude SDK Agent.
        2. High/Sensitive -> Paused for Human Manager Approval.
        """
        if self._is_processing:
            logger.info("Autonomous queue is already currently processing a batch. Skipping concurrent trigger.")
            return {"status": "in_progress", "message": "Queue already active"}

        self._is_processing = True
        self.last_run_timestamp = time.time()
        results = []

        try:
            # Query enabled projects from PostgreSQL database
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import Project
            from sqlalchemy import select
            from app.config import settings

            enabled_keys = []
            try:
                async with AsyncSessionLocal() as session:
                    stmt = select(Project.jira_project_key).where(Project.enabled == True)
                    res = await session.execute(stmt)
                    db_enabled_keys = [pk.strip().upper() for pk in res.scalars().all() if pk]
            except Exception as db_err:
                logger.warning(f"[Autonomous Queue] Could not load enabled projects from DB: {db_err}")
                db_enabled_keys = []

            # Reconcile DB enabled projects with configured Jira project keys (if set)
            configured_raw = getattr(settings, "jira_project_key", "") or ""
            configured_keys = [k.strip().upper() for k in configured_raw.split(",") if k.strip()]

            if configured_keys:
                # Retain only configured project keys that are explicitly enabled in PostgreSQL
                enabled_keys = [k for k in db_enabled_keys if k in configured_keys]
            else:
                enabled_keys = db_enabled_keys

            logger.info(f"[Autonomous Queue] Configured project keys in DB: {enabled_keys}")

            if not enabled_keys:
                logger.info("[Autonomous Queue] No enabled projects configured. Queue idle.")
                self._is_processing = False
                return {"status": "idle", "message": "No enabled projects configured", "results": []}

            if len(enabled_keys) == 1:
                proj_clause = f"project = '{enabled_keys[0]}'"
            else:
                proj_list = ", ".join(f"'{k}'" for k in enabled_keys)
                proj_clause = f"project in ({proj_list})"

            # Search across all open / active lifecycle states (excluding resolved / done / closed)
            jql = f'{proj_clause} AND status not in ("Done", "Resolved", "Closed") ORDER BY created ASC'
            sanitized_jql = jira_service._sanitize_jql(jql)
            logger.info(f"[Autonomous Queue] Executing sanitized JQL: {sanitized_jql}")

            try:
                issues = await jira_service.search_issues(jql=jql, max_results=25)
            except Exception as search_err:
                logger.error(f"[Autonomous Queue] Jira API search failure: {search_err}. Skipping cycle.")
                self._is_processing = False
                return {"status": "error", "message": f"Jira API search failed: {search_err}", "results": []}

            logger.info(f"[Autonomous Queue] Total raw issues returned by Jira: {len(issues)}")

            rejected_counts = {
                "status_done_or_resolved": 0,
                "already_resolved_comment": 0,
                "already_awaiting_approval": 0,
                "missing_issue_key": 0,
                "detail_fetch_error": 0
            }
            eligible_candidates = []

            for item in issues:
                issue_key = item.get("key")
                if not issue_key:
                    rejected_counts["missing_issue_key"] += 1
                    continue

                # Fetch full issue details to inspect comments & status
                try:
                    full_issue = await jira_service.get_issue(issue_key)
                    fields = full_issue.get("fields", {})
                    status_name = fields.get("status", {}).get("name", "To Do")

                    # Skip if already resolved or closed
                    if status_name in ["Done", "Resolved", "Closed"]:
                        rejected_counts["status_done_or_resolved"] += 1
                        continue

                    summary = fields.get("summary", item.get("summary", "Jira Ticket"))
                    priority_name = fields.get("priority", {}).get("name", "Medium") if fields.get("priority") else "Medium"
                    op_priority = "P1" if priority_name in ["Highest", "High"] else "P2"

                    # Check if already has an approval pause or resolution comment
                    comments = fields.get("comment", {}).get("comments", [])
                    has_approval_request = any(
                        any(marker in str(c.get("body", "")).upper() for marker in [
                            "APPROVAL REQUIRED", 
                            "AI RESOLUTION PLAN GENERATED", 
                            "AWAITING L1/L2 APPROVAL", 
                            "PENDING APPROVAL"
                        ])
                        for c in comments
                    )
                    has_resolved_comment = any(
                        any(marker in str(c.get("body", "")).upper() for marker in [
                            "AUTONOMOUS RESOLUTION COMPLETE",
                            "AI AGENT - LIVE REASONING", 
                            "HUMAN APPROVAL GRANTED",
                            "RESOLUTION PLAN APPROVED",
                            "SALESFORCE LIVE METADATA DEPLOYED"
                        ])
                        for c in comments
                    )

                    if has_resolved_comment:
                        rejected_counts["already_resolved_comment"] += 1
                        continue

                    if has_approval_request:
                        rejected_counts["already_awaiting_approval"] += 1
                        logger.info(f"Ticket {issue_key} is already in Awaiting Approval. Holding queue position.")
                        continue

                    eligible_candidates.append({
                        "issue_key": issue_key,
                        "summary": summary,
                        "op_priority": op_priority
                    })

                except Exception as ex:
                    logger.warning(f"[Autonomous Queue] Could not inspect issue {issue_key}: {ex}")
                    rejected_counts["detail_fetch_error"] += 1

            logger.info(
                f"[Autonomous Queue] Issues rejected by eligibility filters: "
                f"Resolved/Closed={rejected_counts['status_done_or_resolved']}, "
                f"AlreadyResolved={rejected_counts['already_resolved_comment']}, "
                f"AwaitingApproval={rejected_counts['already_awaiting_approval']}, "
                f"FetchErrors={rejected_counts['detail_fetch_error']}"
            )
            logger.info(f"[Autonomous Queue] Final eligible candidate count: {len(eligible_candidates)}")

            for candidate in eligible_candidates:
                issue_key = candidate["issue_key"]
                summary = candidate["summary"]
                op_priority = candidate["op_priority"]
                try:
                    # Evaluate effort & security
                    sum_lower = summary.lower()
                    is_high_effort = any(term in sum_lower for term in ["custom object", "relationship", "add field", "create object", "permission", "security", "bulk"])
                    effort_level = "High" if is_high_effort else "Low"
                    security_risk = "Sensitive" if is_high_effort else "Secure"

                    logger.info(f"[Autonomous Queue] Processing {issue_key}: Effort={effort_level}, Risk={security_risk}")

                    # Execute through Two-Tier Agent Orchestrator
                    from app.services.agents.agent_orchestrator import agent_orchestrator
                    agent_res = await agent_orchestrator.process_ticket(issue_key)
                    status = agent_res.get("status")

                    if status == "pending_approval":
                        self.total_awaiting_approval += 1
                        notification_service.add_notification(
                            ticket_id=issue_key,
                            notif_type="approval-required",
                            title=f"[ACTION REQUIRED] {summary}",
                            message=f"Effort: {effort_level} | Security Risk: {security_risk}. Human approval required in Resolution Workspace before executing Salesforce changes.",
                            severity="warning",
                            operational_priority=op_priority,
                            effort_level=effort_level,
                            security_risk=security_risk,
                            summary=summary
                        )
                        results.append({
                            "ticket_id": issue_key,
                            "action": "paused_awaiting_approval",
                            "plan_id": agent_res.get("plan_id"),
                            "effort": effort_level,
                            "security": security_risk
                        })

                    elif status == "resolved":
                        self.total_auto_resolved += 1
                        sf_result = agent_res.get("result", {})
                        sf_id = sf_result.get("sf_id")
                        sf_url = sf_result.get("url")

                        notification_service.add_notification(
                            ticket_id=issue_key,
                            notif_type="auto-resolved",
                            title=f"[AUTO-RESOLVED] {summary}",
                            message=f"Effort: {effort_level} | Security: {security_risk}. Ticket autonomously resolved in Salesforce ({sf_id or 'Completed'}).",
                            severity="success",
                            operational_priority=op_priority,
                            effort_level=effort_level,
                            security_risk=security_risk,
                            sfdc_case_id=sf_id,
                            sfdc_url=sf_url,
                            summary=summary
                        )
                        results.append({
                            "ticket_id": issue_key,
                            "action": "auto_resolved",
                            "salesforce_id": sf_id,
                            "salesforce_url": sf_url
                        })

                    self.total_processed_count += 1
                    # Gentle throttle between tickets
                    await asyncio.sleep(1.0)

                except Exception as ex:
                    logger.error(f"Error processing ticket {issue_key} in queue: {ex}")
                    results.append({"ticket_id": issue_key, "error": str(ex)})

        finally:
            self._is_processing = False

        return {
            "raw_issues_count": len(issues) if 'issues' in locals() else 0,
            "eligible_count": len(eligible_candidates) if 'eligible_candidates' in locals() else 0,
            "processed_count": len(results),
            "timestamp": time.time(),
            "results": results
        }

    async def _scheduler_loop(self):
        """Background loop executing queue runs on a recurring schedule."""
        logger.info(f"Autonomous Scheduler loop started (Poll Interval: {self.poll_interval_seconds}s)")
        # Small startup delay so server completely finishes booting
        await asyncio.sleep(5)

        while True:
            try:
                if self.enabled:
                    logger.info("[Autonomous Scheduler] Periodic cycle executing...")
                    await self.process_queue_once()
            except asyncio.CancelledError:
                logger.info("Autonomous Scheduler loop cancelled.")
                break
            except Exception as e:
                logger.error(f"Unexpected exception in scheduler loop: {e}")

            await asyncio.sleep(self.poll_interval_seconds)

    def start(self):
        """Launches the background asyncio task if not already started."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._scheduler_loop())
            logger.info("Autonomous Scheduler background task registered.")

    def stop(self):
        """Stops the background task."""
        if self._task and not self._task.done():
            self._task.cancel()
            logger.info("Autonomous Scheduler background task cancelled.")


autonomous_scheduler = AutonomousSchedulerService()
