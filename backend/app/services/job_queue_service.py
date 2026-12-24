import os
import json
import time
import uuid
import asyncio
import logging
from typing import Dict, Any, Optional, List
from sqlalchemy import select

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT_ID, current_tenant_id, tenant_session
from app.db.session import AsyncSessionLocal
from app.models.db_models import AgentRun, RunStep, Ticket, utc_now

logger = logging.getLogger("job_queue_service")
logger.setLevel(logging.INFO)

REDIS_QUEUE_KEY = "ams:queue:tasks"
REDIS_LOCK_PREFIX = "ams:lock:ticket:"
MAX_TASK_RETRIES = 3
LOCK_TTL_SECONDS = 300  # longer than the slowest task's own time limit


def _scoped(ticket_key: str) -> str:
    """Identifies a ticket within the current tenant: two tenants can both have a KAN-1."""
    clean_key = ticket_key.upper().strip()
    tenant_id = current_tenant_id()
    return clean_key if tenant_id == DEFAULT_TENANT_ID else f"{tenant_id}:{clean_key}"


class JobQueueService:
    """
    Durable Asynchronous Job Queue & Idempotent Worker Engine:
    - Backed by Redis with resilient in-memory fallback for local/offline environments.
    - Enforces distributed idempotency locks to eliminate duplicate task executions.
    - Persists task status, retry counts, and execution history in PostgreSQL (AgentRun & RunStep).
    - Guarantees safe failure escalation and real-time SSE telemetry.
    """

    def __init__(self):
        self._redis_client = None
        self._redis_available: Optional[bool] = None
        self._last_redis_check: float = 0.0
        self._in_memory_queue: asyncio.Queue = asyncio.Queue()
        self._in_memory_locks: Dict[str, asyncio.Lock] = {}
        self._active_tasks: Dict[str, Dict[str, Any]] = {}
        self._worker_task: Optional[asyncio.Task] = None
        self._is_running = False

    async def _get_redis(self):
        """Lazy-connects to Redis asynchronously; marks offline on connection failure."""
        if self._redis_client is not None:
            return self._redis_client

        # Throttle reconnect attempts to once every 30 seconds to prevent log spam
        now = time.time()
        if self._redis_available is False and (now - self._last_redis_check) < 30.0:
            return None

        self._last_redis_check = now
        try:
            import redis.asyncio as aioredis
            redis_host = settings.redis_host
            redis_port = settings.redis_port
            redis_password = settings.redis_password or os.environ.get("REDIS_PASSWORD") or None

            client = aioredis.Redis(
                host=redis_host,
                port=redis_port,
                password=redis_password,
                socket_connect_timeout=2.0,
                decode_responses=True
            )
            # Ping test
            await client.ping()
            self._redis_client = client
            self._redis_available = True
            logger.info(f"[JobQueue] Connected to Redis queue at {redis_host}:{redis_port}")
            return self._redis_client
        except Exception as e:
            if self._redis_available is not False:
                logger.info(f"[JobQueue] Redis not available ({e}); utilizing resilient in-memory queue fallback.")
            self._redis_available = False
            self._redis_client = None
            return None

    async def acquire_ticket_lock(self, ticket_key: str, ttl_seconds: int = 180) -> bool:
        """
        Acquires distributed execution lock on a ticket to prevent concurrent duplicate execution.
        """
        clean_key = _scoped(ticket_key)
        client = await self._get_redis()
        if client:
            try:
                lock_key = f"{REDIS_LOCK_PREFIX}{clean_key}"
                token = f"worker_{uuid.uuid4().hex[:8]}"
                acquired = await client.set(lock_key, token, nx=True, ex=ttl_seconds)
                return bool(acquired)
            except Exception as e:
                logger.warning(f"[JobQueue] Redis lock acquisition warning for {clean_key}: {e}")

        # In-memory lock fallback
        if clean_key not in self._in_memory_locks:
            self._in_memory_locks[clean_key] = asyncio.Lock()
        lock = self._in_memory_locks[clean_key]
        if lock.locked():
            return False
        await lock.acquire()
        return True

    async def release_ticket_lock(self, ticket_key: str) -> None:
        """Releases the execution lock for a ticket."""
        clean_key = _scoped(ticket_key)
        client = await self._get_redis()
        if client:
            try:
                lock_key = f"{REDIS_LOCK_PREFIX}{clean_key}"
                await client.delete(lock_key)
            except Exception as e:
                logger.warning(f"[JobQueue] Redis lock release warning for {clean_key}: {e}")

        if clean_key in self._in_memory_locks:
            lock = self._in_memory_locks[clean_key]
            if lock.locked():
                try:
                    lock.release()
                except RuntimeError:
                    pass

    async def enqueue_ticket_resolution(
        self,
        ticket_key: str,
        task_type: str = "TICKET_RESOLUTION",
        priority: str = "Medium",
        payload: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Idempotently enqueues a ticket processing task.
        If a task is already active or queued for this ticket, returns the existing task state.
        Persists queued state in PostgreSQL and dispatches to queue.
        """
        clean_key = ticket_key.upper().strip()
        active_key = _scoped(clean_key)

        # Check existing active/queued task
        if active_key in self._active_tasks:
            existing = self._active_tasks[active_key]
            if existing.get("status") in ["queued", "running"]:
                logger.info(f"[JobQueue] Ticket {clean_key} already active in queue (Status: {existing['status']}). Skipping duplicate.")
                return {
                    "task_id": existing["task_id"],
                    "ticket_key": clean_key,
                    "status": existing["status"],
                    "duplicate_suppressed": True
                }

        task_id = f"task_{clean_key.lower()}_{uuid.uuid4().hex[:6]}"
        task_data = {
            "task_id": task_id,
            "ticket_key": clean_key,
            # Whose Salesforce and Jira the worker must use when it picks this up.
            "tenant_id": current_tenant_id(),
            "task_type": task_type,
            "priority": priority,
            "payload": payload or {},
            "attempt": 0,
            "max_retries": MAX_TASK_RETRIES,
            "enqueued_at": time.time(),
            "status": "queued"
        }
        self._active_tasks[active_key] = task_data

        # Persist queued AgentRun in PostgreSQL
        try:
            async with AsyncSessionLocal() as session:
                project_key = clean_key.split("-")[0] if "-" in clean_key else "KAN"
                stmt = select(AgentRun).where(AgentRun.ticket_id == clean_key).order_by(AgentRun.started_at.desc())
                res = await session.execute(stmt)
                existing_run = res.scalars().first()

                if existing_run and existing_run.status in ["running", "awaiting_approval"]:
                    run_id = existing_run.run_id
                else:
                    run_id = f"run_{clean_key}_{int(time.time())}"
                    run_rec = AgentRun(
                        run_id=run_id,
                        ticket_id=clean_key,
                        project_key=project_key,
                        summary=f"Automated resolution task for {clean_key}",
                        priority=priority,
                        status="running"
                    )
                    session.add(run_rec)
                    await session.commit()
                task_data["run_id"] = run_id
        except Exception as e:
            logger.warning(f"[JobQueue] Could not stage AgentRun in PostgreSQL for {clean_key}: {e}")

        # Enqueue to Redis or fallback
        client = await self._get_redis()
        if client:
            try:
                await client.lpush(REDIS_QUEUE_KEY, json.dumps(task_data))
                logger.info(f"[JobQueue] Enqueued task {task_id} to Redis for ticket {clean_key}.")
            except Exception as e:
                logger.warning(f"[JobQueue] Redis lpush failed for {clean_key}: {e}. Enqueueing to in-memory fallback.")
                await self._in_memory_queue.put(task_data)
        else:
            await self._in_memory_queue.put(task_data)
            logger.info(f"[JobQueue] Enqueued task {task_id} to in-memory queue for ticket {clean_key}.")

        return {
            "task_id": task_id,
            "ticket_key": clean_key,
            "status": "queued",
            "duplicate_suppressed": False
        }

    async def execute_task(self, task_data: Dict[str, Any]) -> Dict[str, Any]:
        """Runs a task as the tenant that queued it."""
        # Tasks queued before tenants were recorded can only have been the default tenant's.
        from app.services.tenant_connection_service import TenantConnectionUnavailable
        try:
            async with tenant_session(task_data.get("tenant_id") or DEFAULT_TENANT_ID):
                return await self._execute_task(task_data)
        except TenantConnectionUnavailable as e:
            # Nothing has run yet, and the task is already off the queue, so put it back.
            logger.warning(f"[JobQueue] Re-queueing {task_data['ticket_key']}: {e}")
            await asyncio.sleep(5.0)
            client = await self._get_redis()
            if client:
                await client.lpush(REDIS_QUEUE_KEY, json.dumps(task_data))
            else:
                await self._in_memory_queue.put(task_data)
            return {"status": "requeued", "reason": "connection_unavailable"}

    async def _execute_task(self, task_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a single task with mutual exclusion lock, retry handling, and PostgreSQL audit logging.
        """
        clean_key = task_data["ticket_key"]
        active_key = _scoped(clean_key)
        task_id = task_data["task_id"]
        attempt = task_data.get("attempt", 0) + 1
        task_data["attempt"] = attempt

        # Acquire distributed lock
        lock_acquired = await self.acquire_ticket_lock(clean_key, ttl_seconds=LOCK_TTL_SECONDS)
        if not lock_acquired:
            logger.info(f"[JobQueue] Lock busy for {clean_key}. Re-queueing with backoff...")
            await asyncio.sleep(1.0)
            client = await self._get_redis()
            if client:
                await client.rpush(REDIS_QUEUE_KEY, json.dumps(task_data))
            else:
                await self._in_memory_queue.put(task_data)
            return {"status": "requeued", "reason": "lock_contention"}

        task_data["status"] = "running"
        # Track this very object: after a trip through Redis it is a copy of the one enqueued, and
        # after a restart nothing is tracked at all.
        self._active_tasks[active_key] = task_data
        start_time = time.time()

        try:
            logger.info(f"[JobQueue] Starting execution of task {task_id} for {clean_key} (Attempt {attempt}/{MAX_TASK_RETRIES})...")
            from app.services.agents.agent_orchestrator import agent_orchestrator
            from app.core.agent_limits import run_with_limits

            task_kind = task_data.get("task_type") or "TICKET_RESOLUTION"
            if task_kind == "APPROVED_EXECUTION":
                # Someone has approved; carry the plan out rather than classifying the ticket again.
                from app.services.approval_execution_service import approval_execution_service
                payload = task_data.get("payload") or {}
                result = await run_with_limits(
                    approval_execution_service.execute_after_approval(
                        clean_key,
                        payload.get("approver_email") or "unknown",
                        requester_email=payload.get("requester_email"),
                        approval_request_id=payload.get("approval_request_id"),
                    ),
                    timeout_seconds=180.0,
                    ticket_id=clean_key,
                )
            else:
                # Run with execution timeout limits
                result = await run_with_limits(
                    agent_orchestrator.process_ticket(clean_key),
                    timeout_seconds=120.0,
                    ticket_id=clean_key
                )

            if isinstance(result, dict) and result.get("status") == "retry_later":
                # Transient LLM outage: reuse the normal retry/backoff path instead of marking the task done.
                raise RuntimeError(result.get("message") or "LLM temporarily unavailable")

            duration_ms = int((time.time() - start_time) * 1000)
            task_data["status"] = "completed"
            task_data["result"] = result
            task_data["duration_ms"] = duration_ms

            # Update PostgreSQL AgentRun
            try:
                async with AsyncSessionLocal() as session:
                    stmt = select(AgentRun).where(AgentRun.ticket_id == clean_key).order_by(AgentRun.started_at.desc())
                    res = await session.execute(stmt)
                    run_rec = res.scalars().first()
                    if run_rec:
                        run_rec.status = "completed" if result.get("status") == "resolved" else ("awaiting_approval" if result.get("requires_approval") else run_rec.status)
                        run_rec.finished_at = utc_now()
                        run_rec.duration_ms = duration_ms
                        await session.commit()
            except Exception as e:
                logger.warning(f"[JobQueue] Could not update AgentRun in PostgreSQL for {clean_key}: {e}")

            logger.info(f"[JobQueue] Task {task_id} completed successfully for {clean_key} in {duration_ms}ms.")
            return {"status": "success", "result": result, "duration_ms": duration_ms}

        except Exception as e:
            duration_ms = int((time.time() - start_time) * 1000)
            logger.error(f"[JobQueue] Execution error on task {task_id} for {clean_key}: {e}")

            if attempt < MAX_TASK_RETRIES:
                backoff_seconds = 2 ** attempt
                logger.info(f"[JobQueue] Scheduling retry {attempt + 1}/{MAX_TASK_RETRIES} for {clean_key} after {backoff_seconds}s backoff...")
                await asyncio.sleep(backoff_seconds)
                client = await self._get_redis()
                if client:
                    await client.rpush(REDIS_QUEUE_KEY, json.dumps(task_data))
                else:
                    await self._in_memory_queue.put(task_data)
                return {"status": "retrying", "attempt": attempt, "error": str(e)}
            else:
                # Retries exhausted: escalate ticket safely
                task_data["status"] = "failed"
                task_data["error"] = str(e)
                try:
                    from app.services.jira_service import jira_service
                    await jira_service.add_comment(
                        clean_key,
                        f"🚨 **NexusOps Queue Failure Notice**\n\nAutomated processing failed after {MAX_TASK_RETRIES} attempts.\n**Error:** `{str(e)}`\n\n*Ticket transitioned to Needs Human for engineer inspection.*"
                    )
                    await jira_service.transition_issue(clean_key, "Needs Human")
                except Exception as j_err:
                    logger.warning(f"Could not escalate Jira ticket {clean_key}: {j_err}")

                return {"status": "failed", "attempts": attempt, "error": str(e)}

        finally:
            await self.release_ticket_lock(clean_key)
            if self._active_tasks.get(active_key, {}).get("status") in ["completed", "failed"]:
                del self._active_tasks[active_key]

    async def _worker_loop(self):
        """Continuous background task consumer loop."""
        logger.info("[JobQueue] Background worker consumer loop started.")
        while self._is_running:
            try:
                task_data = None
                client = await self._get_redis()
                if client:
                    try:
                        raw = await client.rpop(REDIS_QUEUE_KEY)
                        if raw:
                            task_data = json.loads(raw)
                    except Exception as e:
                        logger.warning(f"[JobQueue] Redis rpop error: {e}")

                if not task_data:
                    try:
                        task_data = await asyncio.wait_for(self._in_memory_queue.get(), timeout=1.0)
                    except asyncio.TimeoutError:
                        task_data = None

                if task_data:
                    await self.execute_task(task_data)
                else:
                    await asyncio.sleep(0.5)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[JobQueue] Worker loop error: {e}")
                await asyncio.sleep(1.0)

        logger.info("[JobQueue] Background worker consumer loop stopped.")

    def start_worker(self):
        """Starts the background worker task."""
        if not self._is_running:
            self._is_running = True
            self._worker_task = asyncio.create_task(self._worker_loop())
            logger.info("[JobQueue] Worker service initiated.")

    def stop_worker(self):
        """Stops the background worker task."""
        self._is_running = False
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
        logger.info("[JobQueue] Worker service terminated.")

    def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Returns the task data dictionary for a task_id if active in memory."""
        for t_key, t_data in self._active_tasks.items():
            if t_data.get("task_id") == task_id:
                return dict(t_data)
        return None

    def get_ticket_task(self, ticket_key: str) -> Optional[Dict[str, Any]]:
        """Returns the active task for a ticket key."""
        task = self._active_tasks.get(_scoped(ticket_key))
        return dict(task) if task else None

    def get_queue_metrics(self) -> Dict[str, Any]:
        return {
            "is_running": self._is_running,
            "redis_connected": bool(self._redis_available),
            "active_tasks_count": len(self._active_tasks),
            "in_memory_queue_size": self._in_memory_queue.qsize(),
            "active_tickets": [
                t["ticket_key"] for t in self._active_tasks.values() if t.get("tenant_id") == current_tenant_id()
            ]
        }

job_queue_service = JobQueueService()

