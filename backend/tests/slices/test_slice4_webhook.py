import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from sqlalchemy import select
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, WebhookDelivery, TicketEvent, Project
from app.services.project_discovery_service import project_discovery_service
from app.services.jira_webhook_service import jira_webhook_service

async def test_webhook_ingestion():
    print("--- [TEST 1/4] Webhook Processing & Ticket Update ---")
    async with AsyncSessionLocal() as session:
        # Ensure KAN project is enabled
        await project_discovery_service.discover_and_sync_projects(session)
        await project_discovery_service.set_project_enabled_status(session, "KAN", True)

        sample_webhook_payload = {
            "webhookEvent": "jira:issue_updated",
            "timestamp": "2026-09-30T16:30:00.000Z",
            "issue": {
                "id": "10127",
                "key": "KAN-104",
                "fields": {
                    "summary": "Please update my account details (Updated via Webhook)",
                    "description": "User requested account update.",
                    "status": {"name": "In Progress", "statusCategory": {"key": "in_progress"}},
                    "priority": {"name": "High"},
                    "project": {"key": "KAN", "name": "Salesforce Helpdesk"},
                    "created": "2026-09-15T16:20:48.000Z",
                    "updated": "2026-09-30T16:30:00.000Z"
                }
            }
        }
        headers = {"x-atlassian-webhook-identifier": "deliv_unique_test_101"}

        res = await jira_webhook_service.process_webhook(session, headers, sample_webhook_payload)
        assert res.get("status") == "processed", f"Unexpected webhook status: {res}"
        print(f"  [OK] Processed Webhook: {res}")

        # Verify Ticket in DB
        t_res = await session.execute(select(Ticket).where(Ticket.id == "KAN-104"))
        t = t_res.scalar_one()
        assert t.status == "In Progress"
        print(f"  [OK] Verified DB Ticket update: [{t.id}] Status='{t.status}' Summary='{t.summary}'")
        print("  [PASSED] Incoming webhook correctly updated PostgreSQL ticket record.\n")

async def test_webhook_deduplication():
    print("--- [TEST 2/4] Webhook Deduplication (Same Delivery ID) ---")
    async with AsyncSessionLocal() as session:
        duplicate_payload = {
            "webhookEvent": "jira:issue_updated",
            "issue": {"key": "KAN-104", "fields": {"project": {"key": "KAN"}}}
        }
        headers = {"x-atlassian-webhook-identifier": "deliv_unique_test_101"}

        res = await jira_webhook_service.process_webhook(session, headers, duplicate_payload)
        assert res.get("status") == "already_processed", f"Expected already_processed, got: {res}"
        print(f"  [OK] Deduplication response: {res}")
        print("  [PASSED] Duplicate webhook prevented cleanly via delivery_id primary key constraint.\n")

async def test_disabled_project_webhook_isolation():
    print("--- [TEST 3/4] Disabled Project Webhook Isolation ---")
    async with AsyncSessionLocal() as session:
        # Disable project NRUC
        await project_discovery_service.set_project_enabled_status(session, "NRUC", False)

        disabled_payload = {
            "webhookEvent": "jira:issue_updated",
            "issue": {
                "id": "20001",
                "key": "NRUC-1",
                "fields": {
                    "summary": "Unapproved project ticket",
                    "project": {"key": "NRUC"}
                }
            }
        }
        headers = {"x-atlassian-webhook-identifier": "deliv_nruc_test_999"}

        res = await jira_webhook_service.process_webhook(session, headers, disabled_payload)
        assert res.get("status") == "ignored", f"Expected ignored, got: {res}"
        print(f"  [OK] Webhook for disabled project correctly ignored: '{res.get('reason')}'")
        print("  [PASSED] Disabled project isolation verified.\n")

async def test_reconciliation_poll():
    print("--- [TEST 4/4] Reconciliation Poll Execution ---")
    async with AsyncSessionLocal() as session:
        poll_res = await jira_webhook_service.reconciliation_poll(session)
        assert poll_res.get("status") == "completed"
        print(f"  [OK] Reconciliation poll result: {poll_res}")
        print("  [PASSED] Periodic reconciliation poll completed across all enabled projects.\n")

async def main():
    await test_webhook_ingestion()
    await test_webhook_deduplication()
    await test_disabled_project_webhook_isolation()
    await test_reconciliation_poll()
    print("[SUCCESS] SLICE 4 VERIFICATION PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(main())
