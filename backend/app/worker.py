"""
Dedicated background worker entrypoint (`python -m app.worker`).
Runs the reliable Redis job queue (up to MAX_CONCURRENT_JOBS concurrent tasks),
email outbox delivery worker, and distributed-locked autonomous scheduler
independently from API HTTP worker processes.
"""
import asyncio
import logging
import os
import signal
import sys
from typing import Optional

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.config import settings
from app.core.monitoring import configure_logging
from app.core.tenant_context import DEFAULT_TENANT, set_current_tenant
from app.db.json_state_migration import migrate_json_state_to_db
from app.db.session import AsyncSessionLocal, async_engine
from app.main import _verify_database_on_startup
from app.services.autonomous_scheduler import autonomous_scheduler
from app.services.email_service import email_service
from app.services.job_queue_service import MAX_CONCURRENT_JOBS, job_queue_service
from app.services.platform_connection_service import platform_connection_service
from app.services.tenant_repository_service import tenant_repository_service

configure_logging("cms-worker")
logger = logging.getLogger("resolvenow.worker")


async def run_worker(stop_event: Optional[asyncio.Event] = None) -> None:
    """Boots background workers cleanly and blocks until stop_event or termination signal."""
    settings.validate_secrets()
    # Startup work and the background loops begin as the first company; each loop then sets its own.
    set_current_tenant(DEFAULT_TENANT)
    await _verify_database_on_startup(async_engine, max_attempts=5, delay_seconds=2.0)

    async with AsyncSessionLocal() as session:
        await tenant_repository_service.ensure_default_tenant(session)
    await asyncio.to_thread(migrate_json_state_to_db)
    await platform_connection_service.start()
    platform_connection_service.start_sync()

    job_queue_service.start_worker()
    email_service.start_worker()
    if not getattr(settings, "is_mock_allowed", False):
        autonomous_scheduler.start()

    logger.info(
        f"[Worker] ResolveNow background worker active "
        f"(queue_concurrency={MAX_CONCURRENT_JOBS}, scheduler_lock=enabled)."
    )

    shutdown_event = stop_event or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, shutdown_event.set)
        except (NotImplementedError, RuntimeError):
            pass

    try:
        await shutdown_event.wait()
    finally:
        logger.info("[Worker] Shutting down background workers...")
        if not getattr(settings, "is_mock_allowed", False):
            autonomous_scheduler.stop()
        platform_connection_service.stop_sync()
        job_queue_service.stop_worker()
        email_service.stop_worker()
        logger.info("[Worker] Shutdown complete.")


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        pass
