"""
Customers of this console, each a workspace with its own people, org and Jira site.

Sign in with Salesforce finds the workspace from the org the person belongs to. An org nobody has
connected belongs to no workspace, and its people cannot get in.
"""
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select

from app.core.tenant_context import DEFAULT_TENANT_ID
from app.db.session import AsyncSessionLocal
from app.models.db_models import PlatformConnection, Tenant, User

logger = logging.getLogger("identity.workspaces")

STATE_TTL_SECONDS = 30  # how long a suspended workspace can keep working on other servers


class OrgLookupUnavailable(Exception):
    """The org could not be checked right now. Not the same as an unknown org."""


class WorkspaceService:
    def __init__(self) -> None:
        self._cache: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}

    async def get(self, tenant_id: str) -> Optional[Dict[str, Any]]:
        """{id, name, is_active}, briefly cached because every request asks."""
        known = self._cache.get(tenant_id)
        if known and time.monotonic() - known[0] < STATE_TTL_SECONDS:
            return known[1]
        async with AsyncSessionLocal() as session:
            row = (await session.execute(
                select(Tenant.id, Tenant.name, Tenant.is_active).where(Tenant.id == tenant_id)
            )).first()
        found = {"id": row.id, "name": row.name, "is_active": row.is_active} if row else None
        self._cache[tenant_id] = (time.monotonic(), found)
        return found

    async def is_active(self, tenant_id: str) -> bool:
        found = await self.get(tenant_id)
        return bool(found and found["is_active"])

    async def for_salesforce_org(self, organization_id: Optional[str]) -> Optional[str]:
        """The tenant this org belongs to, or None. Raises OrgLookupUnavailable if that cannot be told."""
        from app.services.connector_oauth_service import env_salesforce_org, same_account

        if not organization_id or len(organization_id) < 15:
            return None
        async with AsyncSessionLocal() as session:
            # A connection that needs renewing still counts: its admin must get in to renew it.
            rows = (await session.execute(
                select(PlatformConnection.tenant_id, PlatformConnection.external_org_id).where(
                    PlatformConnection.provider == "salesforce",
                    PlatformConnection.status != "disconnected",
                    (PlatformConnection.tenant_id == DEFAULT_TENANT_ID)
                    | (func.left(PlatformConnection.external_org_id, 15) == organization_id[:15]),
                )
            )).all()
        for row in rows:
            if same_account("salesforce", row.external_org_id, organization_id):
                return row.tenant_id
        if any(row.tenant_id == DEFAULT_TENANT_ID for row in rows):
            return None  # the default workspace has connected an org, so the one in .env no longer counts

        configured, org_id = await env_salesforce_org()
        if configured and not org_id:
            raise OrgLookupUnavailable()
        return DEFAULT_TENANT_ID if same_account("salesforce", org_id, organization_id) else None

    async def list_all(self) -> List[Dict[str, Any]]:
        async with AsyncSessionLocal() as session:
            people = dict((await session.execute(
                select(User.tenant_id, func.count()).group_by(User.tenant_id))).all())
            orgs = dict((await session.execute(
                select(PlatformConnection.tenant_id, PlatformConnection.external_org_name).where(
                    PlatformConnection.provider == "salesforce", PlatformConnection.status != "disconnected"))).all())
            rows = (await session.execute(
                select(Tenant.id, Tenant.name, Tenant.slug, Tenant.is_active).order_by(Tenant.created_at))).all()
        return [{"id": r.id, "name": r.name, "slug": r.slug, "is_active": r.is_active,
                 "people": people.get(r.id, 0), "salesforce": orgs.get(r.id)} for r in rows]

    async def create(self, name: str, admin_email: str, password: str,
                     slug: Optional[str] = None, admin_name: Optional[str] = None) -> Dict[str, Any]:
        """
        A new customer and its first administrator, together or not at all. The role is set by hand
        because there is no org to derive it from until this person connects one.
        """
        from app.services.identity.password import hash_password, validate_password
        from app.services.identity.user_service import RegistrationError, user_service

        name = (name or "").strip()
        slug = (slug or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))[:40]
        if not name or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
            raise RegistrationError("Give the customer a name, and a short id of letters, numbers and dashes.")
        email = user_service.normalise_email(admin_email)
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise RegistrationError("Please provide a valid email address for the administrator.")
        validate_password(password, email)

        tenant_id = f"tenant_{slug}"
        async with AsyncSessionLocal() as session:
            taken = (await session.execute(
                select(Tenant.id).where((Tenant.id == tenant_id) | (Tenant.slug == slug)))).first()
            if taken:
                raise RegistrationError(f"A customer with the id '{slug}' already exists.")
            session.add(Tenant(id=tenant_id, name=name[:255], slug=slug))
            await session.flush()
            session.add(User(
                tenant_id=tenant_id, email=email, full_name=admin_name, password_hash=hash_password(password),
                email_verified_at=func.now(), role_override="admin", derived_role="operator", must_change_password=True,
            ))
            await session.commit()
        self._cache.pop(tenant_id, None)
        logger.info("[Workspaces] Created %s", tenant_id)
        return {"id": tenant_id, "name": name, "slug": slug, "admin_email": email}

    async def set_active(self, slug: str, active: bool) -> Dict[str, Any]:
        from app.services.identity.user_service import RegistrationError

        async with AsyncSessionLocal() as session:
            tenant = (await session.execute(select(Tenant).where(Tenant.slug == slug))).scalars().first()
            if not tenant:
                raise RegistrationError(f"There is no customer with the id '{slug}'.")
            if tenant.id == DEFAULT_TENANT_ID and not active:
                raise RegistrationError("The default workspace cannot be suspended.")
            tenant.is_active = active
            await session.commit()
            self._cache.pop(tenant.id, None)
            return {"id": tenant.id, "name": tenant.name, "is_active": active}


workspace_service = WorkspaceService()
