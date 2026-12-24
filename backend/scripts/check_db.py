import sys
import os
import asyncio

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.core.tenant_context import DEFAULT_TENANT_ID, bind_tenant
from app.db.session import AsyncSessionLocal
from sqlalchemy import select
from app.models.db_models import Project, Ticket

async def main():
    async with AsyncSessionLocal() as session:
        res = await session.execute(select(Project))
        projs = res.scalars().all()
        print("Projects in DB:", [(p.jira_project_key, p.enabled) for p in projs])
        
        res2 = await session.execute(select(Ticket))
        tix = res2.scalars().all()
        print("Total Tickets in DB:", len(tix))
        if tix:
            print("Sample Tickets:", [(t.id, t.jira_project_key, t.status) for t in tix[:5]])

if __name__ == "__main__":
    bind_tenant(DEFAULT_TENANT_ID)
    asyncio.run(main())
