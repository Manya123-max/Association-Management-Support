"""
Autonomous Queue Worker & Daily/Periodic Background Scheduler.
Continuously or periodically scans Jira for newly raised tickets:
- Low & Medium Effort: Autonomously resolved via Claude SDK Agent in Salesforce.
- High Effort & Security Sensitive: Halts in Awaiting Approval and alerts human manager.
"""
import asyncio
import time
import logging
import uuid
from typing import Dict, Any, List, Optional

from app.services.jira_service import jira_service
from app.core.tenant_context import PerTenant, is_default_tenant, scoped_key, tenant_scope

logger = logging.getLogger("autonomous_scheduler")
logger.setLevel(logging.INFO)


SCHEDULER_LOCK_KEY = "ams:lock:scheduler"


class AutonomousSchedulerService:
    # One background loop per process serves every company; the settings below are per company.
    _task: Optional[asyncio.Task] = None

    def __init__(self):
        self.enabled: bool = False
        self.poll_interval_seconds: int = 30  # Responsive: 30 seconds for near real-time background processing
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

    async def _configured_project_keys(self) -> List[str]:
        """Resolve all configured Jira project keys (config + active DB projects)."""
        from app.config import settings
        keys: List[str] = list(settings.jira_project_keys_list or []) if is_default_tenant() else []
        try:
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import Project
            from app.services.jira_site_service import on_current_site
            from sqlalchemy import select
            async with AsyncSessionLocal() as session:
                rows = (await session.execute(select(Project.jira_project_key).where(Project.enabled == True, on_current_site()))).scalars().all()
                for pk in rows:
                    clean = str(pk or "").strip().upper()
                    if clean and clean not in keys:
                        keys.append(clean)
        except Exception as db_err:
            logger.debug(f"[Autonomous Queue] Project DB lookup skipped: {db_err}")

        if not keys and getattr(jira_service, "project_key", None):
            keys.append(str(jira_service.project_key).strip().upper())
        return keys or (["KAN"] if is_default_tenant() else [])

    async def _acquire_scheduler_lock(self, ttl_seconds: int = 120) -> Optional[str]:
        """Acquire a Redis distributed lock so only one worker replica schedules a batch at once."""
        token = f"sched_{uuid.uuid4().hex[:12]}"
        try:
            from app.core.redis_client import get_async_redis
            client = await get_async_redis()
            if client is None:
                return token  # Single-process fallback when Redis is unavailable
            acquired = await client.set(scoped_key(SCHEDULER_LOCK_KEY), token, nx=True, ex=ttl_seconds)
            return token if acquired else None
        except Exception as e:
            logger.debug(f"[Autonomous Queue] Redis lock check fallback: {e}")
            return token

    async def _release_scheduler_lock(self, token: Optional[str]) -> None:
        if not token:
            return
        try:
            from app.core.redis_client import get_async_redis
            client = await get_async_redis()
            if client is None:
                return
            current = await client.get(scoped_key(SCHEDULER_LOCK_KEY))
            if current == token:
                await client.delete(scoped_key(SCHEDULER_LOCK_KEY))
        except Exception as e:
            logger.debug(f"[Autonomous Queue] Redis lock release note: {e}")

    async def process_queue_once(self) -> Dict[str, Any]:
        """
        Processes open tickets in FIFO queue order across all configured Jira projects:
        1. Acquires distributed Redis scheduler lock across worker replicas.
        2. Pages through all backlog issues so waiting tickets never block newer ones.
        3. Skips waiting/already-resolved/already-active tickets cleanly.
        """
        if self._is_processing:
            logger.info("Autonomous queue is already currently processing a batch. Skipping concurrent trigger.")
            return {"status": "in_progress", "message": "Queue already active"}

        lock_token = await self._acquire_scheduler_lock(ttl_seconds=120)
        if lock_token is None:
            logger.info("[Autonomous Queue] Scheduler lock held by another worker replica; skipping cycle.")
            return {"status": "locked_elsewhere", "message": "Scheduler lock held by another replica"}

        self._is_processing = True
        self.last_run_timestamp = time.time()
        results = []

        try:
            from app.services.job_queue_service import job_queue_service

            project_keys = await self._configured_project_keys()
            if not project_keys:
                return {"processed_count": 0, "timestamp": time.time(), "results": []}
            if len(project_keys) == 1:
                project_clause = f"project = {project_keys[0]}"
            else:
                quoted = ", ".join(project_keys)
                project_clause = f"project in ({quoted})"

            jql = f'{project_clause} AND status in ("To Do", "Open", "Backlog") ORDER BY created ASC'
            issues = await jira_service.search_all_issues(jql=jql, page_size=100)
            logger.info(f"[Autonomous Queue] Found {len(issues)} candidate ticket(s) across projects {project_keys}")

            waiting_statuses = {
                "done", "resolved", "closed",
                "waiting for approval", "awaiting approval", "pending approval", "waiting for customer"
            }

            for item in issues:
                issue_key = item.get("key")
                if not issue_key:
                    continue

                if job_queue_service.get_ticket_task(issue_key):
                    logger.info(f"Ticket {issue_key} is already active in job queue. Skipping so newer tickets advance.")
                    continue

                # Fetch full issue details to inspect comments & status
                try:
                    full_issue = await jira_service.get_issue(issue_key)
                    fields = full_issue.get("fields", {})
                    status_name = str(fields.get("status", {}).get("name", "To Do") or "").strip()

                    # Skip if resolved, closed, or waiting for external/approval action
                    if status_name.lower() in waiting_statuses:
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
                        # Already solved
                        continue

                    if has_approval_request:
                        # Already paused waiting for human approval
                        logger.info(f"Ticket {issue_key} is already in Awaiting Approval. Holding queue position.")
                        continue

                    # Evaluate effort & security
                    sum_lower = summary.lower()
                    is_high_effort = any(term in sum_lower for term in ["custom object", "relationship", "add field", "create object", "permission", "security", "bulk"])
                    effort_level = "High" if is_high_effort else "Low"
                    security_risk = "Sensitive" if is_high_effort else "Secure"

                    logger.info(f"[Autonomous Queue] Enqueueing {issue_key} to JobQueue: Effort={effort_level}, Risk={security_risk}")

                    # Enqueue through durable JobQueueService with idempotency lock & PostgreSQL audit
                    from app.services.job_queue_service import job_queue_service
                    queue_res = await job_queue_service.enqueue_ticket_resolution(
                        ticket_key=issue_key,
                        task_type="SCHEDULED_SCAN",
                        priority=priority_name
                    )

                    results.append({
                        "ticket_id": issue_key,
                        "task_id": queue_res.get("task_id"),
                        "action": "enqueued",
                        "status": queue_res.get("status"),
                        "effort": effort_level,
                        "security": security_risk
                    })

                    self.total_processed_count += 1
                    # Gentle throttle between tickets
                    await asyncio.sleep(0.5)

                except Exception as ex:
                    logger.error(f"Error processing ticket {issue_key} in queue: {ex}")
                    results.append({"ticket_id": issue_key, "error": str(ex)})

        finally:
            self._is_processing = False
            await self._release_scheduler_lock(lock_token)

        return {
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
                from app.services.company_service import company_service
                for tenant_id in await company_service.active_ids():
                    with tenant_scope(tenant_id):
                        if autonomous_scheduler.enabled:
                            logger.info(f"[Autonomous Scheduler] Periodic cycle executing for {tenant_id}...")
                            try:
                                await autonomous_scheduler.process_queue_once()
                            except Exception as e:
                                logger.error(f"[Autonomous Scheduler] Cycle failed for {tenant_id}: {e}")
            except asyncio.CancelledError:
                logger.info("Autonomous Scheduler loop cancelled.")
                break
            except Exception as e:
                logger.error(f"Unexpected exception in scheduler loop: {e}")

            await asyncio.sleep(self.poll_interval_seconds)

    def start(self):
        """Launches the background asyncio task if not already started."""
        if self._task is None or self._task.done():
            type(self)._task = asyncio.create_task(self._scheduler_loop())
            logger.info("Autonomous Scheduler background task registered.")

    def stop(self):
        """Stops the background task."""
        if self._task and not self._task.done():
            self._task.cancel()
            logger.info("Autonomous Scheduler background task cancelled.")


autonomous_scheduler = PerTenant(AutonomousSchedulerService)
