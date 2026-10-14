import asyncio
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
            print("Sample Ticket Keys:", [t.id for t in tix[:5]])

if __name__ == "__main__":
    asyncio.run(main())
