import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from sqlalchemy import select, func
from app.db.session import AsyncSessionLocal
from app.models.db_models import Project, Ticket, SyncState, Attachment
from app.services.project_discovery_service import project_discovery_service
from app.services.jira_sync_service import jira_sync_service

async def test_backfill_and_ingestion():
    print("--- [TEST 1/4] Initial Backfill & Payload Mapping ---")
    async with AsyncSessionLocal() as session:
        # First ensure discovery ran and projects exist
        await project_discovery_service.discover_and_sync_projects(session)

        # Enable project DEEP and KAN
        await project_discovery_service.set_project_enabled_status(session, "DEEP", True)
        await project_discovery_service.set_project_enabled_status(session, "KAN", True)

        # Run backfill for DEEP
        res_deep = await jira_sync_service.backfill_project(session, "DEEP")
        assert res_deep["success"] is True
        print(f"  [OK] Backfilled 'DEEP': {res_deep['tickets_synced']} tickets ingested.")

        # Run backfill for KAN
        res_kan = await jira_sync_service.backfill_project(session, "KAN")
        assert res_kan["success"] is True
        print(f"  [OK] Backfilled 'KAN': {res_kan['tickets_synced']} tickets ingested.")

        # Verify tickets in DB
        stmt = select(Ticket).where(Ticket.jira_project_key == "DEEP")
        res = await session.execute(stmt)
        deep_tickets = res.scalars().all()
        assert len(deep_tickets) > 0, "No tickets ingested for DEEP"

        t = deep_tickets[0]
        print(f"  [OK] Sample Ticket Ingested: [{t.id}] Status='{t.status}' Priority='{t.priority}' Reporter='{t.reporter_display_name}'")
        if t.salesforce_case_id:
            print(f"       Extracted SFDC Case ID: {t.salesforce_case_id}")
        print("  [PASSED] Ticket payloads cleanly mapped & persisted in PostgreSQL.\n")

async def test_sync_idempotency():
    print("--- [TEST 2/4] Sync Idempotency & Zero Duplication ---")
    async with AsyncSessionLocal() as session:
        # Get count before re-run
        res1 = await session.execute(select(func.count(Ticket.id)).where(Ticket.jira_project_key == "DEEP"))
        count_before = res1.scalar()

        # Re-run backfill on DEEP
        await jira_sync_service.backfill_project(session, "DEEP")

        res2 = await session.execute(select(func.count(Ticket.id)).where(Ticket.jira_project_key == "DEEP"))
        count_after = res2.scalar()

        assert count_before == count_after, f"Duplicate tickets created! {count_before} vs {count_after}"
        print(f"  [OK] Confirmed 0 duplicates created. Total tickets for 'DEEP': {count_after}")
        print("  [PASSED] Idempotent upsert verification complete.\n")

async def test_incremental_sync_and_cursor():
    print("--- [TEST 3/4] Incremental Sync & SyncState Cursor ---")
    async with AsyncSessionLocal() as session:
        inc_res = await jira_sync_service.incremental_sync_project(session, "DEEP")
        assert inc_res["success"] is True
        print(f"  [OK] Incremental sync result: {inc_res}")

        # Check sync_state table
        res = await session.execute(select(SyncState).where(SyncState.jira_project_key == "DEEP"))
        sync_st = res.scalar_one()
        assert sync_st.last_sync_status == "success"
        assert sync_st.last_sync_cursor is not None
        print(f"  [OK] SyncState updated: status='{sync_st.last_sync_status}' cursor='{sync_st.last_sync_cursor}'")
        print("  [PASSED] Incremental sync cursor operating correctly.\n")

async def test_disabled_project_isolation():
    print("--- [TEST 4/4] Disabled Project Isolation ---")
    async with AsyncSessionLocal() as session:
        # Disable project NRUC
        await project_discovery_service.set_project_enabled_status(session, "NRUC", False)

        # Attempt backfill on disabled project
        res = await jira_sync_service.backfill_project(session, "NRUC")
        assert res["success"] is False
        assert "disabled" in res["reason"]
        print(f"  [OK] Disabled project sync correctly rejected: '{res['reason']}'")
        print("  [PASSED] Disabled project isolation verified.\n")

async def main():
    await test_backfill_and_ingestion()
    await test_sync_idempotency()
    await test_incremental_sync_and_cursor()
    await test_disabled_project_isolation()
    print("[SUCCESS] SLICE 3 VERIFICATION PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(main())
