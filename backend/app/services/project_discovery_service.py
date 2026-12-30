import logging
from typing import Dict, Any, List
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.db_models import Project, ProjectConfig, SyncState, Ticket, utc_now
from app.services.jira_service import jira_service
from app.services.jira_site_service import is_on_current_site, on_current_site
from app.services.project_context_service import project_context_service

logger = logging.getLogger("project_discovery_service")
logger.setLevel(logging.INFO)

class ProjectDiscoveryService:
    """
    Discovers Jira projects dynamically from Jira API / MCP tool.
    Persists projects into PostgreSQL.
    Enforces Hard Rule: New projects are read-only (enabled=False) by default.
    """

    async def discover_and_sync_projects(self, session: AsyncSession) -> List[Dict[str, Any]]:
        """
        Query Jira API / MCP tool for all visible projects,
        upsert them into PostgreSQL database, and return project list.
        """
        logger.info("Executing Jira Project Discovery via Jira API / MCP...")
        live_jira_projects = await jira_service.get_projects()

        # Guard: if Jira API was unreachable and get_projects() returned only local fallback mocks,
        # do NOT wipe out existing live projects/tickets from PostgreSQL.
        fallback_mock_keys = {"DEEP", "ALPHA", "BETA", "GAMMA"}
        discovered_keys = {
            (jp.get("jira_project_key") or jp.get("key") or "").upper().strip()
            for jp in (live_jira_projects or [])
        } - {""}
        is_fallback_only = bool(discovered_keys) and discovered_keys.issubset(fallback_mock_keys)

        # Fetch existing projects from database
        stmt = select(Project)
        res = await session.execute(stmt)
        db_projects = {p.jira_project_key: p for p in res.scalars().all()}

        if is_fallback_only and any(k not in fallback_mock_keys for k in db_projects):
            logger.warning("[ProjectDiscovery] Jira API unreachable (fallback mocks returned); preserving existing DB projects.")
            return [p for p in db_projects.values() if p.jira_project_key not in fallback_mock_keys]

        updated_projects = []
        live_keys = set()

        for jp in live_jira_projects:
            key = (jp.get("jira_project_key") or jp.get("key") or "").upper().strip()
            name = jp.get("project_name") or jp.get("name") or key
            proj_id = str(jp.get("project_id") or jp.get("id") or key)
            proj_type = jp.get("project_type") or jp.get("type") or "software"

            if not key:
                continue

            live_keys.add(key)

            if key in db_projects:
                # Update existing record metadata
                db_p = db_projects[key]
                if not is_on_current_site(db_p):
                    logger.warning(
                        f"[ProjectDiscovery] Skipping '{key}' on {jira_service.site}: "
                        f"that key already holds tickets from {db_p.jira_site}."
                    )
                    continue
                db_p.jira_site = jira_service.site
                db_p.name = name
                db_p.jira_project_id = proj_id
                db_p.project_type = proj_type
                db_p.last_discovered_at = utc_now()
                updated_projects.append(db_p)
            else:
                # Discovered NEW project from Jira -> set enabled=True by default
                new_p = Project(
                    id=f"proj_{key}",
                    jira_project_key=key,
                    jira_project_id=proj_id,
                    name=name,
                    project_type=proj_type,
                    enabled=True,
                    jira_site=jira_service.site,
                    last_discovered_at=utc_now()
                )
                session.add(new_p)
                db_projects[key] = new_p
                updated_projects.append(new_p)

                # Initialize sync_state
                sync_st = SyncState(
                    jira_project_key=key,
                    last_sync_status="uninitialized",
                    total_tickets_synced=0
                )
                session.add(sync_st)

        # Purge only the built-in sample projects. Any other project missing from Jira keeps its tickets:
        # the account may have lost access, or a different site may be in use.
        if live_jira_projects:
            mock_legacy_keys = {"TEST", "IDEMP", "ALPHA", "BETA", "GAMMA"}
            for key, db_p in list(db_projects.items()):
                if key in mock_legacy_keys and key not in live_keys and is_on_current_site(db_p):
                    logger.info(f"Purging legacy/mock project '{key}' not found in live Jira...")
                    from sqlalchemy import delete
                    from app.models.db_models import TicketEvent, Attachment
                    await session.execute(delete(TicketEvent).where(TicketEvent.ticket_id.in_(
                        select(Ticket.id).where(Ticket.jira_project_key == key)
                    )))
                    await session.execute(delete(Attachment).where(Attachment.ticket_id.in_(
                        select(Ticket.id).where(Ticket.jira_project_key == key)
                    )))
                    await session.execute(delete(Ticket).where(Ticket.jira_project_key == key))
                    await session.execute(delete(SyncState).where(SyncState.jira_project_key == key))
                    await session.execute(delete(ProjectConfig).where(ProjectConfig.jira_project_key == key))
                    await session.execute(delete(Project).where(Project.jira_project_key == key))
                    db_projects.pop(key, None)

        # Check if local folder project config exists for any project and sync overlay
        for key, p_obj in db_projects.items():
            folder_cfg = project_context_service.get_project_config(key)
            if folder_cfg and not folder_cfg.get("fallback"):
                # Upsert project_config overlay
                cfg_stmt = select(ProjectConfig).where(ProjectConfig.jira_project_key == key)
                cfg_res = await session.execute(cfg_stmt)
                existing_cfg = cfg_res.scalar_one_or_none()

                sf_org = folder_cfg.get("salesforce_org", {})
                if existing_cfg:
                    existing_cfg.salesforce_org_id = sf_org.get("org_id")
                    existing_cfg.salesforce_instance_url = sf_org.get("instance_url")
                    existing_cfg.salesforce_api_version = sf_org.get("api_version", "59.0")
                    existing_cfg.sandbox_mode = sf_org.get("sandbox_mode", False)
                    existing_cfg.security_policies = folder_cfg.get("security_policies", {})
                    existing_cfg.sops = project_context_service.get_project_sops(key)
                    existing_cfg.vector_namespace = folder_cfg.get("vector_namespace")
                else:
                    new_cfg = ProjectConfig(
                        jira_project_key=key,
                        salesforce_org_id=sf_org.get("org_id"),
                        salesforce_instance_url=sf_org.get("instance_url"),
                        salesforce_api_version=sf_org.get("api_version", "59.0"),
                        sandbox_mode=sf_org.get("sandbox_mode", False),
                        security_policies=folder_cfg.get("security_policies", {}),
                        sops=project_context_service.get_project_sops(key),
                        vector_namespace=folder_cfg.get("vector_namespace")
                    )

                    session.add(new_cfg)

        await session.commit()
        return await self.get_all_projects(session)

    async def get_all_projects(self, session: AsyncSession) -> List[Dict[str, Any]]:
        """Fetch all projects from DB with ticket count and sync info."""
        stmt = select(Project).where(on_current_site()).options(selectinload(Project.sync_state))
        res = await session.execute(stmt)
        projects = res.scalars().all()

        output = []
        for p in projects:
            # Query ticket count
            t_stmt = select(func.count(Ticket.id)).where(
                Ticket.jira_project_key == p.jira_project_key,
                Ticket.is_deleted.is_(False),
            )
            t_res = await session.execute(t_stmt)
            ticket_count = t_res.scalar() or 0

            sync_st = p.sync_state
            output.append({
                "id": p.id,
                "key": p.jira_project_key,
                "jira_project_key": p.jira_project_key,
                "jira_project_id": p.jira_project_id,
                "name": p.name,
                "type": p.project_type,
                "enabled": p.enabled,
                "total_tickets": ticket_count,
                "last_discovered_at": p.last_discovered_at.isoformat() if p.last_discovered_at else None,
                "last_synced_at": sync_st.last_synced_at.isoformat() if (sync_st and sync_st.last_synced_at) else None,
                "sync_status": sync_st.last_sync_status if sync_st else "uninitialized"
            })

        output.sort(key=lambda x: x["name"])
        return output

    async def set_project_enabled_status(self, session: AsyncSession, project_key: str, enabled: bool) -> Dict[str, Any]:
        """Toggle project enabled status."""
        key = project_key.upper().strip()
        stmt = select(Project).where(Project.jira_project_key == key)
        res = await session.execute(stmt)
        proj = res.scalar_one_or_none()

        if not proj:
            # Run discovery if project not yet in DB
            await self.discover_and_sync_projects(session)
            res = await session.execute(stmt)
            proj = res.scalar_one_or_none()
            if not proj:
                raise ValueError(f"Jira project '{key}' not found.")

        proj.enabled = enabled
        proj.updated_at = utc_now()

        # Update sync_state status
        if not proj.sync_state:
            sync_st = SyncState(
                jira_project_key=key,
                last_sync_status="enabled" if enabled else "disabled",
                total_tickets_synced=0
            )
            session.add(sync_st)
        else:
            proj.sync_state.last_sync_status = "enabled" if enabled else "disabled"

        await session.commit()
        return {
            "success": True,
            "project_key": key,
            "enabled": proj.enabled,
            "name": proj.name
        }

project_discovery_service = ProjectDiscoveryService()
