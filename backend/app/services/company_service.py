"""Companies on this platform: creating them, listing them and pausing them."""
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select

from app.core.tenant_context import DEFAULT_TENANT, system_scope
from app.db.company_schema import create_company_schema, drop_company_schema
from app.db.session import AsyncSessionLocal
from app.models.db_models import Tenant, User
from app.services.identity.shared_accounts_service import shared_accounts
from app.services.identity.user_service import user_service

logger = logging.getLogger("nexusops.companies")


class CompanyError(Exception):
    """The company could not be created or changed. The message is safe to show."""


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")[:32].strip("_")


class CompanyService:
    async def active_ids(self) -> List[str]:
        """Every company whose background work should run, the first one first."""
        with system_scope():
            async with AsyncSessionLocal() as session:
                ids = (await session.execute(select(Tenant.id).where(Tenant.is_active.is_(True)))).scalars().all()
        return sorted(ids, key=lambda i: (i != DEFAULT_TENANT, i))

    async def list_companies(self) -> List[Dict[str, Any]]:
        await shared_accounts.refresh_for_reading()
        with system_scope():
            async with AsyncSessionLocal() as session:
                people = dict(
                    (await session.execute(select(User.tenant_id, func.count()).group_by(User.tenant_id))).all()
                )
                rows = (await session.execute(select(Tenant).order_by(Tenant.created_at, Tenant.id))).scalars().all()
                return [self._view(row, people.get(row.id, 0)) for row in rows]

    @staticmethod
    def _view(row: Tenant, people: int) -> Dict[str, Any]:
        return {
            "id": row.id,
            "name": row.name,
            "is_active": row.is_active,
            "is_platform_owner": row.id == DEFAULT_TENANT,
            "user_count": people,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    async def create(
        self,
        name: str,
        *,
        admin_email: str,
        admin_password: str,
        admin_name: Optional[str] = None,
        invited_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates an empty workspace and its first administrator. Leaves nothing behind if either fails."""
        clean_name = (name or "").strip()
        slug = _slug(clean_name)
        if not slug or slug == "default":
            raise CompanyError("Please give the company a name with letters or numbers.")
        tenant_id = f"tenant_{slug}"

        with system_scope():
            await user_service.check_can_register(admin_email, admin_password)
            async with AsyncSessionLocal() as session:
                taken = (
                    await session.execute(
                        select(Tenant.id).where((Tenant.id == tenant_id) | (func.lower(Tenant.name) == clean_name.lower()))
                    )
                ).first()
                if taken:
                    raise CompanyError("A company with that name already exists.")
                row = Tenant(id=tenant_id, name=clean_name, slug=slug.replace("_", "-"), is_active=True)
                session.add(row)
                await session.flush()
                connection = await session.connection()
                await connection.run_sync(create_company_schema, tenant_id)
                await session.commit()

        try:
            admin = await user_service.create_user(
                admin_email,
                tenant_id=tenant_id,
                password=admin_password,
                full_name=admin_name,
                email_verified=True,
                invited_by=invited_by,
                role_override="admin",
                must_change_password=True,
            )
        except Exception:
            await self._discard(tenant_id)
            raise
        logger.info(f"[Companies] Created {tenant_id}.")
        return {**self._view(row, 1), "admin": admin}

    async def _discard(self, tenant_id: str) -> None:
        """Removes a company that was created moments ago and never used."""
        with system_scope():
            async with AsyncSessionLocal() as session:
                connection = await session.connection()
                await connection.run_sync(drop_company_schema, tenant_id)
                await session.delete(await session.get(Tenant, tenant_id))
                await session.commit()

    async def set_active(self, tenant_id: str, is_active: bool) -> Dict[str, Any]:
        """Pauses or resumes a company. Its people cannot sign in while paused; its data is kept."""
        if tenant_id == DEFAULT_TENANT:
            raise CompanyError("The platform owner's company cannot be paused.")
        with system_scope():
            async with AsyncSessionLocal() as session:
                row = await session.get(Tenant, tenant_id)
                if not row:
                    raise CompanyError("Company not found.")
                row.is_active = is_active
                await shared_accounts.change_company(tenant_id, is_active)
                await session.commit()
                count = (
                    await session.execute(select(func.count()).select_from(User).where(User.tenant_id == tenant_id))
                ).scalar()
                return self._view(row, int(count or 0))


company_service = CompanyService()

