"""
Works out a console role from the connected systems.

A role is never typed in by hand. It is derived from whoever the connected Salesforce org and
Jira account say holds administrative access, matched on an email address the person has proven
they own. That means switching to a different org or Jira account re-derives everyone's role.
"""
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select

from app.config import settings
from app.core.tenant_context import tenant_session
from app.services.approver_directory_service import approver_directory_service
from app.services.tenant_connection_service import TenantConnectionUnavailable

logger = logging.getLogger("identity.role_sync")

ADMIN = "admin"
APPROVER = "approver"
OPERATOR = "operator"
VIEWER = "viewer"

# Sources that prove administrative authority, strongest first.
ADMIN_SOURCES = {"salesforce_administrator"}
APPROVER_SOURCES = {"jira_project_admin", "jira_project_lead", "salesforce_manager", "salesforce_role_parent"}


class RoleSyncService:

    async def _tenant_project_keys(self, tenant_id: str) -> List[str]:
        """Jira projects this tenant works with, from its own records rather than a fixed list."""
        keys: List[str] = []
        try:
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import Project
            async with AsyncSessionLocal() as session:
                stmt = select(Project.jira_project_key).where(Project.tenant_id == tenant_id)
                keys = [k for k in (await session.execute(stmt)).scalars().all() if k]
        except Exception as e:
            logger.warning(f"Could not read tenant projects for role sync: {e}")
        if not keys:
            keys = settings.jira_project_keys_list
        return keys[:10]

    async def derive_role(self, email: str, tenant_id: str = "tenant_default") -> Tuple[str, List[Dict[str, Any]]]:
        """Returns (role, the evidence it was based on). Never raises."""
        low = (email or "").strip().lower()
        if not low:
            return VIEWER, []

        sources: List[Dict[str, Any]] = []
        role = OPERATOR

        try:
            org_directory = await approver_directory_service.resolve(None)
            for approver in org_directory.approvers:
                if (approver.email or "").lower() == low and approver.source in ADMIN_SOURCES:
                    sources.append({"source": approver.source, "detail": approver.source_detail, "scope": "org"})
                    role = ADMIN
        except Exception as e:
            logger.warning(f"Role sync could not read the connected Salesforce org: {e}")

        if role != ADMIN:
            for project_key in await self._tenant_project_keys(tenant_id):
                try:
                    directory = await approver_directory_service.resolve(project_key)
                except Exception as e:
                    logger.warning(f"Role sync could not read Jira project {project_key}: {e}")
                    continue
                for approver in directory.approvers:
                    if (approver.email or "").lower() != low:
                        continue
                    sources.append({"source": approver.source, "detail": approver.source_detail, "scope": project_key})
                    if approver.source in ADMIN_SOURCES:
                        role = ADMIN
                    elif approver.source in APPROVER_SOURCES and role != ADMIN:
                        role = APPROVER

        return role, sources

    async def sync_user(self, user: Any) -> str:
        """Updates a user's derived role in place. An explicit override still wins at read time."""
        from datetime import datetime, timezone

        if not user.is_email_verified:
            # An unverified address must never inherit someone else's access.
            user.derived_role = VIEWER
            user.role_sources = [{"source": "email_not_verified"}]
            user.role_synced_at = datetime.now(timezone.utc)
            return user.role

        # Sign-in runs before any tenant is set, and an admin may be syncing someone else.
        try:
            async with tenant_session(user.tenant_id):
                role, sources = await self.derive_role(user.email, user.tenant_id)
        except TenantConnectionUnavailable as e:
            logger.warning(f"[RoleSync] Kept the current role for {user.email}: {e}")
            return user.role
        user.derived_role = role
        user.role_sources = sources
        user.role_synced_at = datetime.now(timezone.utc)
        logger.info(f"[RoleSync] {user.email} -> {role} (sources: {[s['source'] for s in sources]})")
        return user.role


role_sync_service = RoleSyncService()
