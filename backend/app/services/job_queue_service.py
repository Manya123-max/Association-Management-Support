import json
import time
import uuid
import asyncio
import logging
from typing import Dict, Any, Optional
from sqlalchemy import select

from app.core.tenant_context import DEFAULT_TENANT, current_tenant, scoped_key, tenant_scope
from app.db.session import AsyncSessionLocal
from app.models.db_models import AgentRun, Ticket, utc_now

logger = logging.getLogger("job_queue_service")
logger.setLevel(logging.INFO)

REDIS_QUEUE_KEY = "ams:queue:tasks"
REDIS_PROCESSING_KEY = "ams:queue:processing"
REDIS_LOCK_PREFIX = "ams:lock:ticket:"
MAX_TASK_RETRIES = 3
MAX_CONCURRENT_JOBS = 5

class JobQueueService:
    """
    Durable Asynchronous Job Queue & Idempotent Worker Engine:
    - Backed by Redis with reliable processing-list ACK (`RPOPLPUSH` + `LREM`) and TLS support.
    - Enforces distributed idempotency locks to eliminate duplicate task executions.
    - Supports up to MAX_CONCURRENT_JOBS (5) concurrent background jobs.
    - Persists task status, retry counts, and execution history in PostgreSQL (AgentRun & RunStep).
    """

    def __init__(self):
        self._redis_client = None
        self._redis_loop_id: Optional[int] = None
        self._redis_available: Optional[bool] = None
        self._last_redis_check: float = 0.0
        self._in_memory_queue: asyncio.Queue = asyncio.Queue()
        self._in_memory_locks: Dict[str, asyncio.Lock] = {}
        self._active_tasks: Dict[str, Dict[str, Any]] = {}
        self._worker_task: Optional[asyncio.Task] = None
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._inflight_tasks: set = set()
        self._is_running = False

    async def _get_redis(self):
        """Lazy-connects to Redis asynchronously (with optional TLS); recreates client if event loop changed."""
        try:
            current_loop_id = id(asyncio.get_running_loop())
        except RuntimeError:
            current_loop_id = None

        if self._redis_client is not None and self._redis_loop_id == current_loop_id:
            return self._redis_client
        self._redis_client = None

        # Throttle reconnect attempts to once every 30 seconds to prevent log spam
        now = time.time()
        if self._redis_available is False and (now - self._last_redis_check) < 30.0:
            return None

        self._last_redis_check = now
        try:
            import redis.asyncio as aioredis
            from app.core.redis_client import build_redis_connection_kwargs

            kwargs = build_redis_connection_kwargs()
            client = aioredis.Redis(**kwargs)
            await client.ping()
            self._redis_client = client
            self._redis_loop_id = current_loop_id
            self._redis_available = True
            logger.info(f"[JobQueue] Connected to Redis queue at {kwargs.get('host')}:{kwargs.get('port')}")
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
        clean_key = scoped_key(ticket_key.upper().strip())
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
        clean_key = scoped_key(ticket_key.upper().strip())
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

        # Check existing active/queued task
        if scoped_key(clean_key) in self._active_tasks:
            existing = self._active_tasks[scoped_key(clean_key)]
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
            "tenant_id": current_tenant(),
            "ticket_key": clean_key,
            "task_type": task_type,
            "priority": priority,
            "payload": payload or {},
            "attempt": 0,
            "max_retries": MAX_TASK_RETRIES,
            "enqueued_at": time.time(),
            "status": "queued"
        }
        self._active_tasks[scoped_key(clean_key)] = task_data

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

    async def _rebuild_task_from_db(self, clean_key: str, task_data: Dict[str, Any]) -> Dict[str, Any]:
        """Rebuild missing in-memory task metadata from PostgreSQL (e.g. after worker restart)."""
        rebuilt = dict(task_data or {})
        rebuilt.setdefault("ticket_key", clean_key)
        rebuilt.setdefault("task_id", f"task_{clean_key.lower()}_{uuid.uuid4().hex[:6]}")
        rebuilt.setdefault("task_type", "TICKET_RESOLUTION")
        rebuilt.setdefault("priority", "Medium")
        rebuilt.setdefault("payload", {})
        rebuilt.setdefault("attempt", 0)
        rebuilt.setdefault("max_retries", MAX_TASK_RETRIES)
        rebuilt.setdefault("enqueued_at", time.time())
        rebuilt["status"] = "running"

        try:
            async with AsyncSessionLocal() as session:
                run_stmt = select(AgentRun).where(AgentRun.ticket_id == clean_key).order_by(AgentRun.started_at.desc())
                existing_run = (await session.execute(run_stmt)).scalars().first()
                if existing_run:
                    rebuilt.setdefault("run_id", existing_run.run_id)
                    if not rebuilt.get("priority") and existing_run.priority:
                        rebuilt["priority"] = existing_run.priority

                ticket_row = (await session.execute(select(Ticket).where(Ticket.id == clean_key))).scalars().first()
                if ticket_row and ticket_row.priority and rebuilt["priority"] == "Medium":
                    rebuilt["priority"] = ticket_row.priority
        except Exception as e:
            logger.warning(f"[JobQueue] Could not enrich rebuilt task from DB for {clean_key}: {e}")

        self._active_tasks[scoped_key(clean_key)] = rebuilt
        return rebuilt

    async def _is_task_already_completed(self, clean_key: str, task_kind: str) -> Optional[Dict[str, Any]]:
        """Check persistent DB / approval state before retrying a write/execution."""
        if task_kind == "APPROVED_EXECUTION":
            try:
                from app.services.approval_store import approval_store
                if approval_store.is_plan_executed(clean_key):
                    return {"status": "already_executed", "ticket_key": clean_key}
            except Exception as e:
                logger.warning(f"[JobQueue] Approval store check failed for {clean_key}: {e}")

        try:
            async with AsyncSessionLocal() as session:
                run_stmt = select(AgentRun).where(AgentRun.ticket_id == clean_key).order_by(AgentRun.started_at.desc())
                run_rec = (await session.execute(run_stmt)).scalars().first()
                if run_rec and str(run_rec.status or "").lower() in {"completed", "resolved", "executed_verified"}:
                    return {"status": run_rec.status, "run_id": run_rec.run_id, "ticket_key": clean_key}

                if task_kind != "APPROVED_EXECUTION":
                    t_rec = (await session.execute(select(Ticket).where(Ticket.id == clean_key))).scalars().first()
                    if t_rec and str(t_rec.status or "").lower() in {"resolved", "done", "closed"}:
                        return {"status": t_rec.status, "ticket_key": clean_key}
        except Exception as e:
            logger.warning(f"[JobQueue] DB completion check failed for {clean_key}: {e}")
        return None

    async def execute_task(self, task_data: Dict[str, Any]) -> Dict[str, Any]:
        """Runs a task for the company that queued it. Tasks queued before there were companies are the first one's."""
        from app.services.company_service import company_service

        tenant_id = task_data.get("tenant_id") or DEFAULT_TENANT
        with tenant_scope(tenant_id):
            if tenant_id != DEFAULT_TENANT and tenant_id not in await company_service.active_ids():
                logger.info(f"[JobQueue] Dropped {task_data.get('ticket_key')}: {tenant_id} is paused.")
                self._active_tasks.pop(scoped_key(str(task_data.get("ticket_key") or "").upper().strip()), None)
                return {"status": "skipped", "reason": "company_paused"}
            return await self._execute_task(task_data)

    async def _execute_task(self, task_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes a single task with mutual exclusion lock, retry handling, and PostgreSQL audit logging.
        """
        clean_key = task_data["ticket_key"].upper().strip()
        task_data["ticket_key"] = clean_key
        task_id = task_data.get("task_id") or f"task_{clean_key.lower()}_{uuid.uuid4().hex[:6]}"
        task_data["task_id"] = task_id
        attempt = task_data.get("attempt", 0) + 1
        task_data["attempt"] = attempt

        # Acquire distributed lock
        lock_acquired = await self.acquire_ticket_lock(clean_key, ttl_seconds=180)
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
        slot = scoped_key(clean_key)
        if slot not in self._active_tasks:
            rebuilt = await self._rebuild_task_from_db(clean_key, task_data)
            task_data.update({k: v for k, v in rebuilt.items() if k not in task_data})
        # Track this copy: a task read back from Redis is not the object that was stored when it was queued,
        # and its final status has to be seen below or the ticket would count as running forever.
        self._active_tasks[slot] = task_data
        start_time = time.time()

        task_kind = task_data.get("task_type") or "TICKET_RESOLUTION"
        if attempt > 1:
            already = await self._is_task_already_completed(clean_key, task_kind)
            if already:
                logger.info(f"[JobQueue] Retry {attempt} skipped for {clean_key}: current state already completed ({already}).")
                self._active_tasks[slot]["status"] = "completed"
                await self.release_ticket_lock(clean_key)
                if slot in self._active_tasks:
                    del self._active_tasks[slot]
                return {"status": "success", "already_completed": True, "state": already, "duration_ms": 0}

        try:
            # Taken after the ticket lock: the default cannot be switched while a lock is held.
            from app.services.platform_connection_service import platform_connection_service
            await platform_connection_service.sync_runtime()
            logger.info(f"[JobQueue] Starting execution of task {task_id} for {clean_key} (Attempt {attempt}/{MAX_TASK_RETRIES})...")
            from app.services.agents.agent_orchestrator import agent_orchestrator
            from app.core.agent_limits import run_with_limits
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

            already = await self._is_task_already_completed(clean_key, task_kind)
            if already:
                logger.info(f"[JobQueue] Error occurred for {clean_key}, but persistent state is already completed ({already}); skipping retry.")
                task_data["status"] = "completed"
                return {"status": "success", "already_completed": True, "state": already, "duration_ms": duration_ms}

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
                # Retries exhausted: escalate ticket safely and fire monitoring alert
                task_data["status"] = "failed"
                task_data["error"] = str(e)
                try:
                    from app.core.monitoring import monitoring_service
                    await monitoring_service.record_job_failure(clean_key, task_id, str(e), attempt)
                except Exception as mon_err:
                    logger.warning(f"Monitoring alert failed for {clean_key}: {mon_err}")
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
            if slot in self._active_tasks and self._active_tasks[slot].get("status") in ["completed", "failed"]:
                del self._active_tasks[slot]

    async def _dequeue_reliable_task(self) -> Optional[Dict[str, Any]]:
        """Atomically moves a task from REDIS_QUEUE_KEY into REDIS_PROCESSING_KEY until ACKed."""
        client = await self._get_redis()
        if not client:
            return None
        try:
            raw = await client.rpoplpush(REDIS_QUEUE_KEY, REDIS_PROCESSING_KEY)
            if not raw:
                return None
            task_data = json.loads(raw)
            task_data["_raw_queue_item"] = raw
            return task_data
        except Exception as e:
            logger.warning(f"[JobQueue] Reliable dequeue error: {e}")
            return None

    async def _ack_reliable_task(self, task_data: Optional[Dict[str, Any]]) -> None:
        """Removes an acknowledged task from REDIS_PROCESSING_KEY after execution/requeue completes."""
        if not isinstance(task_data, dict):
            return
        raw_item = task_data.pop("_raw_queue_item", None)
        if not raw_item:
            return
        client = await self._get_redis()
        if not client:
            return
        try:
            await client.lrem(REDIS_PROCESSING_KEY, 1, raw_item)
        except Exception as e:
            logger.warning(f"[JobQueue] Reliable ACK error: {e}")

    async def _recover_orphaned_processing_tasks(self) -> int:
        """Requeues any unacknowledged jobs left in REDIS_PROCESSING_KEY after a worker crash."""
        client = await self._get_redis()
        if not client:
            return 0
        recovered = 0
        try:
            items = await client.lrange(REDIS_PROCESSING_KEY, 0, -1)
            for raw_item in items:
                try:
                    parsed = json.loads(raw_item)
                    t_key = str(parsed.get("ticket_key") or "").upper().strip()
                    with tenant_scope(parsed.get("tenant_id") or DEFAULT_TENANT):
                        lock_key = f"{REDIS_LOCK_PREFIX}{scoped_key(t_key)}"
                    if t_key and await client.exists(lock_key):
                        continue
                except Exception as _exc:
                    logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/job_queue_service.py', 448, _exc)
                await client.lpush(REDIS_QUEUE_KEY, raw_item)
                await client.lrem(REDIS_PROCESSING_KEY, 1, raw_item)
                recovered += 1
            if recovered:
                logger.info(f"[JobQueue] Recovered {recovered} orphaned processing task(s) back to queue.")
        except Exception as e:
            logger.warning(f"[JobQueue] Orphan recovery warning: {e}")
        return recovered

    async def _run_worker_item(self, task_data: Dict[str, Any]) -> None:
        try:
            clean_payload = {k: v for k, v in task_data.items() if k != "_raw_queue_item"}
            await self.execute_task(clean_payload)
        finally:
            await self._ack_reliable_task(task_data)
            if self._semaphore is not None:
                self._semaphore.release()

    async def _worker_loop(self):
        """Continuous reliable background task consumer loop supporting up to MAX_CONCURRENT_JOBS workers."""
        logger.info(f"[JobQueue] Background worker consumer loop started (concurrency={MAX_CONCURRENT_JOBS}).")
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_JOBS)
        await self._recover_orphaned_processing_tasks()

        while self._is_running:
            try:
                await self._semaphore.acquire()
                acquired = True
                try:
                    task_data = await self._dequeue_reliable_task()
                    if not task_data:
                        try:
                            task_data = await asyncio.wait_for(self._in_memory_queue.get(), timeout=1.0)
                        except asyncio.TimeoutError:
                            task_data = None

                    if task_data:
                        acquired = False  # Released by _run_worker_item
                        worker_coro = self._run_worker_item(task_data)
                        t = asyncio.create_task(worker_coro)
                        self._inflight_tasks.add(t)
                        t.add_done_callback(self._inflight_tasks.discard)
                    else:
                        self._semaphore.release()
                        acquired = False
                        await asyncio.sleep(0.25)
                finally:
                    if acquired:
                        self._semaphore.release()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[JobQueue] Worker loop error: {e}")
                await asyncio.sleep(1.0)

        if self._inflight_tasks:
            await asyncio.gather(*list(self._inflight_tasks), return_exceptions=True)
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
            if t_data.get("task_id") == task_id and self._is_own(t_data):
                return dict(t_data)
        return None

    def get_ticket_task(self, ticket_key: str) -> Optional[Dict[str, Any]]:
        """Returns the active task for a ticket key."""
        clean_key = scoped_key(ticket_key.upper().strip())
        if clean_key in self._active_tasks:
            return dict(self._active_tasks[clean_key])
        return None

    @staticmethod
    def _is_own(task: Dict[str, Any]) -> bool:
        return (task.get("tenant_id") or DEFAULT_TENANT) == current_tenant()

    def get_queue_metrics(self) -> Dict[str, Any]:
        own = [key.split("|", 1)[-1] for key, task in self._active_tasks.items() if self._is_own(task)]
        return {
            "is_running": self._is_running,
            "redis_connected": bool(self._redis_available),
            "active_tasks_count": len(own),
            "in_memory_queue_size": self._in_memory_queue.qsize(),
            "active_tickets": own
        }

job_queue_service = JobQueueService()

