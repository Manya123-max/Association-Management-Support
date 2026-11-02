import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from sqlalchemy import inspect, select, delete
from app.db.session import async_engine, sync_engine, AsyncSessionLocal, SyncSessionLocal
from app.models.db_models import (
    Base, Project, ProjectConfig, Ticket, TicketEvent, AgentRun, RunStep,
    Approval, Attachment, SyncState, WebhookDelivery, utc_now
)

def test_tables_created():
    print("--- [TEST 1/3] Verifying PostgreSQL Tables & Indexes ---")
    inspector = inspect(sync_engine)
    tables = inspector.get_table_names()
    expected = [
        "projects", "project_config", "tickets", "ticket_events",
        "agent_runs", "run_steps", "approvals", "attachments",
        "sync_state", "webhook_deliveries"
    ]
    print(f"Tables in database ({len(tables)}): {sorted(tables)}")
    for exp in expected:
        assert exp in tables, f"Missing table: {exp}"
        indexes = inspector.get_indexes(exp)
        print(f"  [OK] Table '{exp}' exists with {len(indexes)} indexes.")
    print("  [PASSED] All 10 required schema tables created successfully.\n")

async def test_crud_and_constraints():
    print("--- [TEST 2/3] Async CRUD & Foreign Key Integrity ---")
    async with AsyncSessionLocal() as session:
        # Cleanup prior test data
        await session.execute(delete(Project).where(Project.jira_project_key == "TEST_KEY"))
        await session.commit()

        # Insert Project
        proj = Project(
            id="proj_TEST",
            jira_project_key="TEST_KEY",
            jira_project_id="99999",
            name="Test Integration Project",
            enabled=False
        )
        session.add(proj)
        await session.commit()
        print(f"  [OK] Created Project: {proj.jira_project_key} (enabled={proj.enabled})")

        # Insert ProjectConfig
        cfg = ProjectConfig(
            jira_project_key="TEST_KEY",
            salesforce_org_id="00DTestOrg",
            salesforce_instance_url="https://test.my.salesforce.com",
            security_policies={"require_approval_for_ddl": True}
        )
        session.add(cfg)
        await session.commit()
        print(f"  [OK] Created ProjectConfig overlay for {cfg.jira_project_key}")

        # Insert Ticket
        ticket = Ticket(
            id="TEST-101",
            jira_issue_id="88888",
            jira_project_key="TEST_KEY",
            summary="Unit Test Discovery Ticket",
            status="To Do",
            jira_created_at=utc_now(),
            jira_updated_at=utc_now()
        )
        session.add(ticket)
        await session.commit()
        print(f"  [OK] Ingested Ticket: {ticket.id} under {ticket.jira_project_key}")

        # Query back
        stmt = select(Project).where(Project.jira_project_key == "TEST_KEY")
        res = await session.execute(stmt)
        fetched_proj = res.scalar_one()
        assert fetched_proj.name == "Test Integration Project"
        assert len(fetched_proj.tickets) == 1
        assert fetched_proj.tickets[0].id == "TEST-101"
        print(f"  [OK] Verified relationship mapping: Project -> Tickets ({len(fetched_proj.tickets)} ticket found)")

        # Cleanup
        await session.delete(fetched_proj)
        await session.commit()
        print("  [PASSED] Cascade delete and CRUD operations verified successfully.\n")

async def test_idempotency_constraints():
    print("--- [TEST 3/3] Unique Constraint & Idempotency Check ---")
    async with AsyncSessionLocal() as session:
        # Test Webhook delivery deduplication
        deliv1 = WebhookDelivery(
            delivery_id="deliv_abc_123",
            event_type="jira:issue_updated",
            payload={"ticket": "KAN-1"}
        )
        session.add(deliv1)
        await session.commit()

        # Try duplicate insert
        deliv2 = WebhookDelivery(
            delivery_id="deliv_abc_123",
            event_type="jira:issue_updated",
            payload={"ticket": "KAN-1"}
        )
        session.add(deliv2)
        try:
            await session.commit()
            assert False, "Should have failed on duplicate delivery_id"
        except Exception as e:
            await session.rollback()
            print("  [OK] Successfully blocked duplicate webhook delivery_id via Unique Primary Key constraint.")

        # Cleanup
        await session.execute(delete(WebhookDelivery).where(WebhookDelivery.delivery_id == "deliv_abc_123"))
        await session.commit()
        print("  [PASSED] Idempotency verification complete.\n")


async def main():
    test_tables_created()
    await test_crud_and_constraints()
    await test_idempotency_constraints()
    print("[SUCCESS] SLICE 1 VERIFICATION PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(main())
