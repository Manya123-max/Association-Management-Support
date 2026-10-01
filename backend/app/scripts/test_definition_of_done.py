import asyncio
import sys
import os
import logging
from pathlib import Path
from datetime import datetime, timezone
import time

# Add backend directory to sys.path so `app...` imports work
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db.session import AsyncSessionLocal, sync_engine
from app.models.db_models import Project, Ticket, WebhookDelivery, AgentRun, RunStep, ProjectConfig
from app.services.project_discovery_service import project_discovery_service
from app.services.jira_sync_service import jira_sync_service
from app.services.jira_webhook_service import jira_webhook_service
from app.services.project_context_service import project_context_service
from sqlalchemy import select, func

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("test_dod")

async def test_definition_of_done():
    logger.info("=== STARTING DEFINITION OF DONE (DoD) FULL SUITE VERIFICATION ===")

    async with AsyncSessionLocal() as session:
        # 1. Project Discovery Check
        logger.info("[Check 1] Testing Project Discovery...")
        projects = await project_discovery_service.discover_and_sync_projects(session)
        logger.info(f"-> Discovered {len(projects)} projects from Jira MCP.")
        assert len(projects) > 0, "No projects discovered!"
        
        for p in projects:
            logger.info(f"   Project: {p['key']} ({p['name']}) | Enabled: {p['enabled']}")
        
        # Test toggle enabled status
        test_key = projects[0]["key"]
        logger.info(f"-> Toggling project {test_key} enabled status to True...")
        toggle_res = await project_discovery_service.set_project_enabled_status(session, test_key, True)
        assert toggle_res["enabled"] == True, "Failed to enable project!"

        # 2. Ticket Ingestion & Backfill Check
        logger.info("[Check 2] Testing Ticket Ingestion & Backfill...")
        stats = await jira_sync_service.backfill_project(session, test_key)
        logger.info(f"-> Backfill stats for {test_key}: {stats}")
        assert stats["success"] is True, "Backfill failed!"

        # 3. Idempotency Check (Run backfill again to ensure 0 duplicate records)
        logger.info("[Check 3] Testing Sync Idempotency (0 duplicates)...")
        tickets_before = (await session.execute(select(func.count()).select_from(Ticket))).scalar()
        stats_repeat = await jira_sync_service.backfill_project(session, test_key)
        tickets_after = (await session.execute(select(func.count()).select_from(Ticket))).scalar()
        logger.info(f"-> Tickets count before: {tickets_before}, after repeat sync: {tickets_after}")
        assert tickets_before == tickets_after, "Duplicate tickets were created on re-sync!"

        # 4. Webhook & Deduplication Check
        logger.info("[Check 4] Testing Webhook Delivery Processing & Deduplication...")
        unique_delivery_id = f"deliv-dod-{int(time.time())}"
        sample_payload = {
            "webhookEvent": "jira:issue_updated",
            "issue": {
                "id": "10099",
                "key": f"{test_key}-999",
                "fields": {
                    "summary": "DoD Webhook Test Issue",
                    "status": {"name": "In Progress"},
                    "priority": {"name": "High"},
                    "project": {"key": test_key, "name": projects[0]["name"]},
                    "created": "2026-01-01T00:00:00.000+0000",
                    "updated": datetime.now(timezone.utc).isoformat()
                }
            }
        }
        headers = {"x-atlassian-webhook-identifier": unique_delivery_id}
        deliv1 = await jira_webhook_service.process_webhook(session, headers, sample_payload)
        logger.info(f"-> First Webhook Delivery ({unique_delivery_id}) result: status={deliv1.get('status')}")
        assert deliv1.get("status") == "processed", f"First webhook failed: {deliv1}"
        
        deliv2 = await jira_webhook_service.process_webhook(session, headers, sample_payload)
        logger.info(f"-> Duplicate Webhook Delivery ({unique_delivery_id}) result: status={deliv2.get('status')}")
        assert deliv2.get("status") in ["already_processed", "duplicate"], f"Webhook deduplication failed: {deliv2}"

        # 5. Project Context & Overlay Check
        logger.info("[Check 5] Testing Project Context Resolution (DB Overlay + Disk Fallback)...")
        ctx = project_context_service.get_project_config(test_key)
        logger.info(f"-> Resolved Context for {test_key}: Suffix={ctx.get('ticket_prefix')}, Source={ctx.get('_source')}")
        assert ctx is not None, "Failed to resolve project context!"

        # 6. Database Schema & Migration Integrity Check
        logger.info("[Check 6] Testing Database Models & Agent Runs Migration Integrity...")
        runs_count = (await session.execute(select(func.count()).select_from(AgentRun))).scalar()
        steps_count = (await session.execute(select(func.count()).select_from(RunStep))).scalar()
        logger.info(f"-> DB Agent Runs Count: {runs_count}, Run Steps Count: {steps_count}")
        assert runs_count > 0, "No migrated agent runs found!"
        assert steps_count > 0, "No migrated run steps found!"

    logger.info("\n=========================================================")
    logger.info("  ALL DEFINITION OF DONE (DoD) CHECKS PASSED CLEANLY!  ")
    logger.info("=========================================================\n")

if __name__ == "__main__":
    asyncio.run(test_definition_of_done())
