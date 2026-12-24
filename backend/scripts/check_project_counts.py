import sys
import os
import asyncio

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.core.tenant_context import DEFAULT_TENANT_ID, bind_tenant
from app.db.session import AsyncSessionLocal
from sqlalchemy import select
from app.models.db_models import Ticket, Project

async def main():
    async with AsyncSessionLocal() as session:
        res = await session.execute(select(Project))
        projects = res.scalars().all()
        print("Projects in DB:", [(p.jira_project_key, p.enabled) for p in projects])
        
        res2 = await session.execute(select(Ticket))
        tickets = res2.scalars().all()
        counts = {}
        for t in tickets:
            counts[t.jira_project_key] = counts.get(t.jira_project_key, 0) + 1
        print("Ticket counts per project_key:", counts)

if __name__ == "__main__":
    bind_tenant(DEFAULT_TENANT_ID)
    asyncio.run(main())
