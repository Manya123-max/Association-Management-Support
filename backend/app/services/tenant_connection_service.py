"""
Loads a tenant's stored Salesforce and Jira credentials into that tenant's own clients.

platform_connections is the source of truth. Each process re-checks it every few seconds, so
connecting, refreshing or disconnecting on one instance reaches the others without a restart.
"""
import logging
import time
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select

from app.core.crypto import decrypt_secret
from app.core.tenant_context import bind_tenant
from app.db.session import AsyncSessionLocal
from app.models.db_models import PlatformConnection
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("tenant_connection_service")
logger.setLevel(logging.INFO)

RECHECK_SECONDS = 30.0
PROVIDERS = ("salesforce", "jira")
_UNKNOWN = object()


class TenantConnectionUnavailable(RuntimeError):
    """The tenant's stored connection could not be read, so we do not know which org is theirs."""


class TenantConnectionService:
    def __init__(self) -> None:
        self._checked_at: Dict[str, float] = {}
        # (tenant, provider) -> what is loaded in the client now; None means nothing stored.
        self._loaded: Dict[Tuple[str, str], Any] = {}
        self._changes: Dict[str, int] = {}

    def mark_stale(self, tenant_id: str) -> None:
        """Forces the next use to re-read the database. Call after changing a stored connection."""
        self._changes[tenant_id] = self._changes.get(tenant_id, 0) + 1
        self._checked_at.pop(tenant_id, None)
        for provider in PROVIDERS:
            self._loaded.pop((tenant_id, provider), None)

    async def act_for(self, tenant_id: str) -> None:
        """Binds the rest of the current request to this tenant, with its credentials loaded."""
        bind_tenant(tenant_id)
        await self.ensure_loaded(tenant_id)

    async def ensure_loaded(self, tenant_id: str) -> None:
        checked = self._checked_at.get(tenant_id)
        if checked is not None and time.monotonic() - checked < RECHECK_SECONDS:
            return
        changes = self._changes.get(tenant_id, 0)
        try:
            async with AsyncSessionLocal() as session:
                rows = (await session.execute(
                    select(PlatformConnection).where(PlatformConnection.tenant_id == tenant_id)
                )).scalars().all()
        except Exception as e:
            logger.error("Could not read stored connections for %s: %s", tenant_id, e)
            if any((tenant_id, provider) in self._loaded for provider in PROVIDERS):
                return  # keep using what was loaded before
            # Carrying on could act on the .env org when the tenant has connected a different one.
            raise TenantConnectionUnavailable(
                "The stored Salesforce and Jira connections could not be read. Please try again."
            ) from e

        if self._changes.get(tenant_id, 0) != changes:
            return await self.ensure_loaded(tenant_id)  # changed while we were reading; read again

        by_provider = {r.provider: r for r in rows if r.status != "disconnected"}
        for provider in PROVIDERS:
            row = by_provider.get(provider)
            signature = self._signature(row)
            if self._loaded.get((tenant_id, provider), _UNKNOWN) == signature:
                continue
            try:
                self._apply(tenant_id, provider, row)
                self._loaded[(tenant_id, provider)] = signature
            except Exception as e:
                logger.error("Could not load the %s connection for %s: %s", provider, tenant_id, e)
        self._checked_at[tenant_id] = time.monotonic()

    @staticmethod
    def _signature(row: Optional[PlatformConnection]) -> Optional[Tuple[Any, ...]]:
        if row is None or not row.encrypted_access_token or not row.instance_url:
            return None
        return (
            row.instance_url, row.environment, row.auth_method, row.external_account_email,
            row.encrypted_access_token, row.encrypted_refresh_token,
        )

    def _apply(self, tenant_id: str, provider: str, row: Optional[PlatformConnection]) -> None:
        token = decrypt_secret(row.encrypted_access_token) if self._signature(row) else None
        if provider == "salesforce":
            client = salesforce_service.for_tenant(tenant_id)
            # Replace in one step. Clearing first would briefly expose the .env org to other threads.
            if not token:
                client.clear_runtime_oauth()
            else:
                client.set_runtime_oauth(
                    row.instance_url,
                    token,
                    refresh_token=decrypt_secret(row.encrypted_refresh_token),
                    env=row.environment or "sandbox",
                )
        else:
            client = jira_service.for_tenant(tenant_id)
            if not token:
                client.clear_runtime_credentials()
            else:
                client.set_runtime_credentials(
                    base_url=row.instance_url,
                    token=token,
                    email=row.external_account_email,
                    auth_type="bearer" if row.auth_method == "oauth2" else "basic",
                    refresh_token=decrypt_secret(row.encrypted_refresh_token),
                )
        if token:
            logger.info("Loaded the %s connection for %s.", provider, tenant_id)


tenant_connection_service = TenantConnectionService()
