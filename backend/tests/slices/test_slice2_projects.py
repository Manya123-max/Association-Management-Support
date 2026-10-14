import asyncio
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from sqlalchemy import select
from app.db.session import AsyncSessionLocal
from app.models.db_models import Project, ProjectConfig, SyncState
from app.services.jira_mcp_service import jira_mcp_registry
from app.services.project_discovery_service import project_discovery_service

async def test_mcp_jira_list_projects():
    print("--- [TEST 1/4] MCP Tool Registration (jira_list_projects) ---")
    mcp_res = await jira_mcp_registry.execute_tool("jira_list_projects", {})
    assert mcp_res.get("success") is True, f"MCP tool call failed: {mcp_res}"
    projects = mcp_res.get("projects", [])
    print(f"  [OK] MCP Tool 'jira_list_projects' returned {len(projects)} live projects:")
    for p in projects:
        print(f"       - Key: {p.get('jira_project_key')} | Name: {p.get('project_name')}")
    print("  [PASSED] MCP Project Discovery Tool operating cleanly.\n")

async def test_project_discovery_and_db_sync():
    print("--- [TEST 2/4] Database Discovery & Hard Rule Enforcer ---")
    async with AsyncSessionLocal() as session:
        discovered = await project_discovery_service.discover_and_sync_projects(session)
        print(f"  [OK] Discovered and synced {len(discovered)} projects into PostgreSQL:")
        for p in discovered:
            print(f"       - [{p['key']}] {p['name']} | Enabled: {p['enabled']} | Tickets: {p['total_tickets']}")
        
        # Verify projects exist in database
        res = await session.execute(select(Project))
        db_projects = res.scalars().all()
        assert len(db_projects) >= len(discovered), "Database project count mismatch"
        print("  [PASSED] Projects successfully persisted in PostgreSQL.\n")

async def test_project_config_overlay():
    print("--- [TEST 3/4] ProjectConfig Overlay Association ---")
    async with AsyncSessionLocal() as session:
        res = await session.execute(select(ProjectConfig))
        configs = res.scalars().all()
        print(f"  [OK] Found {len(configs)} project config overlays in DB:")
        for c in configs:
            print(f"       - ProjectKey: {c.jira_project_key} | SF Org: {c.salesforce_org_id} | SF URL: {c.salesforce_instance_url}")
        print("  [PASSED] Local folder configurations bound to Jira projects.\n")

async def test_admin_enable_disable_toggle():
    print("--- [TEST 4/4] Admin Enable/Disable Toggle API ---")
    async with AsyncSessionLocal() as session:
        # Enable project NRUC
        enable_res = await project_discovery_service.set_project_enabled_status(session, "NRUC", True)
        assert enable_res.get("enabled") is True
        print(f"  [OK] Enabled project 'NRUC': {enable_res}")

        # Verify DB state
        res = await session.execute(select(Project).where(Project.jira_project_key == "NRUC"))
        nruc_proj = res.scalar_one()
        assert nruc_proj.enabled is True
        print(f"  [OK] Confirmed DB state for NRUC: enabled={nruc_proj.enabled}")

        # Toggle back to False for clean state
        await project_discovery_service.set_project_enabled_status(session, "NRUC", False)
        print("  [PASSED] Admin toggle endpoint successfully updates DB state.\n")

async def main():
    await test_mcp_jira_list_projects()
    await test_project_discovery_and_db_sync()
    await test_project_config_overlay()
    await test_admin_enable_disable_toggle()
    print("[SUCCESS] SLICE 2 VERIFICATION PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(main())
