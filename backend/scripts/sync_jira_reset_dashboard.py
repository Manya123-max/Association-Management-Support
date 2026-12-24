import asyncio
import logging
from app.core.tenant_context import DEFAULT_TENANT_ID, tenant_session
from app.db.session import AsyncSessionLocal
from app.services.jira_service import jira_service
from app.services.jira_sync_service import jira_sync_service
from app.services.project_discovery_service import project_discovery_service
from app.models.db_models import Ticket, Project
from sqlalchemy import select

logging.basicConfig(level=logging.INFO)

async def main():
    async with tenant_session(DEFAULT_TENANT_ID):
        await _sync()

async def _sync():
    async with AsyncSessionLocal() as session:
        print("=== 1. Discovering and enabling Jira projects ===")
        projects = await project_discovery_service.discover_and_sync_projects(session)
        print(f"Discovered {len(projects)} projects: {[p['key'] for p in projects]}")
        
        for p in projects:
            pkey = p['key']
            proj_obj = (await session.execute(select(Project).where(Project.jira_project_key == pkey))).scalar_one_or_none()
            if proj_obj:
                proj_obj.enabled = True
        await session.commit()

        print("=== 2. Invalidating cache and syncing all Jira projects ===")
        jira_service.invalidate_cache()
        synced_count = await jira_sync_service.sync_all_enabled_projects(session)
        print(f"Synced {synced_count} tickets from Jira.")

        print("=== 3. Listing current DB tickets ===")
        res = await session.execute(select(Ticket).order_by(Ticket.jira_updated_at.desc()))
        tickets = res.scalars().all()
        print(f"Total DB tickets: {len(tickets)}")
        for t in tickets:
            print(f"  - [{t.id}] Project: {t.jira_project_key} | Status: {t.status} | Priority: {t.priority} | Summary: {t.summary[:70]}")

if __name__ == "__main__":
    asyncio.run(main())
