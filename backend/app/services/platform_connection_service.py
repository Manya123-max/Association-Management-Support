"""
Saved Salesforce orgs and Jira sites.

A company can save several connections per provider. Exactly one may be the default, and only the
default is loaded into that company's own `salesforce_service` / `jira_service`. With no default, the
first company falls back to the .env credentials and any other company has no connection.
"""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.tenant_context import current_tenant, is_default_tenant, scoped_key, tenant_scope
from app.db.session import AsyncSessionLocal
from app.models.db_models import PlatformConnection, PlatformOAuthGrant, utc_now
from app.services.jira_service import JiraService, jira_service
from app.services.job_queue_service import job_queue_service
from app.services.salesforce_service import SalesforceService, salesforce_service

logger = logging.getLogger("nexusops.platform_connections")

SYNC_INTERVAL_SECONDS = 20.0
REFRESH_MARGIN = timedelta(minutes=10)


def same_salesforce_org(left: Optional[str], right: Optional[str]) -> bool:
    """Compares org ids by their first 15 characters, since the 18-character form only adds a checksum."""
    a, b = (left or "").strip(), (right or "").strip()
    return bool(a and b and a[:15] == b[:15])


def expected_salesforce_org() -> str:
    """The org pinned in .env, which applies to the first company only."""
    return (settings.sf_expected_org_id or "").strip() if is_default_tenant() else ""


def expiry_from(token_body: Dict[str, Any]) -> Optional[datetime]:
    try:
        return utc_now() + timedelta(seconds=int(token_body["expires_in"]))
    except (KeyError, TypeError, ValueError):
        return None


def site_host(url: Optional[str]) -> str:
    return (urlparse(url or "").netloc or "").lower()


class PlatformConnectionService:
    def __init__(self) -> None:
        # What each service was last loaded with, by company and provider, so an unchanged row is not reloaded.
        self._applied: Dict[tuple, Optional[tuple]] = {}
        self._sync_lock: Optional[asyncio.Lock] = None
        self._sync_lock_loop: Optional[asyncio.AbstractEventLoop] = None
        self._sync_task: Optional[asyncio.Task] = None

    # ── Lookups ────────────────────────────────────────────────────────────

    async def list_for(
        self, session: AsyncSession, tenant_id: str, provider: Optional[str] = None
    ) -> List[PlatformConnection]:
        stmt = select(PlatformConnection).where(PlatformConnection.tenant_id == tenant_id)
        if provider:
            stmt = stmt.where(PlatformConnection.provider == provider)
        stmt = stmt.order_by(PlatformConnection.created_at, PlatformConnection.id)
        return list((await session.execute(stmt)).scalars().all())

    async def get(self, session: AsyncSession, tenant_id: str, connection_id: str) -> Optional[PlatformConnection]:
        stmt = select(PlatformConnection).where(
            PlatformConnection.id == connection_id, PlatformConnection.tenant_id == tenant_id
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def get_default(self, session: AsyncSession, tenant_id: str, provider: str) -> Optional[PlatformConnection]:
        stmt = select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant_id,
            PlatformConnection.provider == provider,
            PlatformConnection.is_default.is_(True),
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    # ── Saving ─────────────────────────────────────────────────────────────

    async def save_grant(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        provider: str,
        account_id: str,
        access_token: str,
        refresh_token: Optional[str],
        expires_at: Optional[datetime],
    ) -> PlatformOAuthGrant:
        stmt = (
            select(PlatformOAuthGrant)
            .where(
                PlatformOAuthGrant.tenant_id == tenant_id,
                PlatformOAuthGrant.provider == provider,
                PlatformOAuthGrant.external_account_id == account_id,
            )
            .with_for_update()
        )
        grant = (await session.execute(stmt)).scalar_one_or_none()
        if not grant:
            grant = PlatformOAuthGrant(
                id=str(uuid.uuid4()), tenant_id=tenant_id, provider=provider, external_account_id=account_id
            )
            session.add(grant)
        grant.encrypted_access_token = encrypt_secret(access_token)
        if refresh_token:
            grant.encrypted_refresh_token = encrypt_secret(refresh_token)
        grant.token_expires_at = expires_at
        grant.updated_at = utc_now()
        await session.flush()
        return grant

    async def upsert(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        user_id: str,
        provider: str,
        existing: Optional[PlatformConnection],
        values: Dict[str, Any],
    ) -> PlatformConnection:
        """
        Creates or refreshes one saved connection and marks it connected.

        The first working connection for a provider becomes the default. Later ones are only saved,
        so adding an org or site never moves ticket processing to it.
        """
        siblings = await self.list_for(session, tenant_id, provider)
        conn = existing
        if conn is None:
            conn = PlatformConnection(
                id=str(uuid.uuid4()), tenant_id=tenant_id, user_id=user_id, provider=provider, is_default=False
            )
            session.add(conn)
            newly_connected = True
        else:
            newly_connected = conn.status == "disconnected"

        for key, value in values.items():
            setattr(conn, key, value)
        conn.user_id = user_id
        conn.status = "connected"
        conn.last_error = None
        conn.last_verified_at = utc_now()
        conn.updated_at = utc_now()

        others_in_use = any(s.id != conn.id and s.status != "disconnected" for s in siblings)
        if newly_connected and not others_in_use:
            conn.is_default = True
        await session.flush()
        return conn

    # ── Choosing the default ───────────────────────────────────────────────

    async def tickets_in_progress(self) -> int:
        """How many of this company's tickets any process is working on now, from the ticket locks."""
        from app.services.job_queue_service import REDIS_LOCK_PREFIX

        busy = {key for key, lock in job_queue_service._in_memory_locks.items() if lock.locked()}
        busy |= {k for k, t in job_queue_service._active_tasks.items() if t.get("status") == "running"}
        client = await job_queue_service._get_redis()
        if client:
            async for key in client.scan_iter(match=f"{REDIS_LOCK_PREFIX}*"):
                name = key.decode() if isinstance(key, bytes) else str(key)
                busy.add(name[len(REDIS_LOCK_PREFIX):])
        prefix = scoped_key("")
        return sum(1 for key in busy if (key.startswith(prefix) if prefix else "|" not in key))

    async def set_default(
        self, session: AsyncSession, tenant_id: str, provider: str, conn: Optional[PlatformConnection]
    ) -> None:
        """Makes `conn` the default, or the .env credentials when `conn` is None."""
        await session.execute(
            update(PlatformConnection)
            .where(
                PlatformConnection.tenant_id == tenant_id,
                PlatformConnection.provider == provider,
                PlatformConnection.is_default.is_(True),
            )
            .values(is_default=False)
        )
        if conn is not None:
            conn.is_default = True
            conn.updated_at = utc_now()
        await session.flush()

    # ── Loading into the shared services ───────────────────────────────────

    async def _credentials(self, session: AsyncSession, conn: PlatformConnection):
        """Returns (access token, refresh token, expiry, fingerprint) for a connection."""
        holder: Any = conn
        grant = None
        if conn.oauth_grant_id:
            grant = await session.get(PlatformOAuthGrant, conn.oauth_grant_id)
            holder = grant or conn
        fingerprint = (conn.id, conn.updated_at, grant.updated_at if grant else None)
        return (
            decrypt_secret(holder.encrypted_access_token),
            decrypt_secret(holder.encrypted_refresh_token),
            holder.token_expires_at,
            fingerprint,
        )

    def _load_jira(self, service: JiraService, conn: PlatformConnection, token: str, refresh: Optional[str]) -> None:
        service.set_runtime_credentials(
            base_url=conn.instance_url,
            token=token,
            email=conn.external_account_email,
            auth_type="bearer" if conn.auth_method == "oauth2" else "basic",
            refresh_token=refresh,
            tenant_id=conn.tenant_id,
            connection_id=conn.id,
            connection_key=conn.external_org_id,
            site_url=conn.site_url,
        )

    def _load_salesforce(
        self, service: SalesforceService, conn: PlatformConnection, token: str, refresh: Optional[str]
    ) -> None:
        service.set_runtime_oauth(
            conn.instance_url,
            token,
            refresh_token=refresh,
            env=conn.environment if conn.environment in ("sandbox", "production") else None,
            tenant_id=conn.tenant_id,
            connection_id=conn.id,
            connection_key=conn.external_org_id,
        )
        if conn.external_org_id:
            service.set_connected_org_metadata(org_id=conn.external_org_id)

    async def activate(self, session: AsyncSession, conn: PlatformConnection) -> bool:
        """Loads a default connection into the service every ticket uses."""
        token, refresh, _expires, fingerprint = await self._credentials(session, conn)
        if conn.tenant_id != current_tenant():
            raise PermissionError("A connection can only be loaded for its own company.")
        slot = (conn.tenant_id, conn.provider)
        if self._applied.get(slot) == fingerprint:
            return True
        if not token or not conn.instance_url:
            logger.warning(f"[Connections] Default {conn.provider} connection {conn.id} has no usable credentials.")
            return False
        previous = self._applied.get(slot)
        if conn.provider == "salesforce":
            pinned = expected_salesforce_org()
            if pinned and conn.external_org_id and not same_salesforce_org(conn.external_org_id, pinned):
                logger.warning(
                    f"[Connections] Refusing Salesforce org {conn.external_org_id}: SF_EXPECTED_ORG_ID is {pinned}."
                )
                return False
            self._load_salesforce(salesforce_service, conn, token, refresh)
            if not previous or previous[0] != conn.id:
                self._forget_salesforce_metadata()
        elif conn.provider == "jira":
            self._load_jira(jira_service, conn, token, refresh)
        self._applied[slot] = fingerprint
        return True

    def deactivate(self, provider: str) -> None:
        """Drops this company's loaded connection."""
        if provider == "salesforce":
            salesforce_service.clear_runtime_oauth()
            self._forget_salesforce_metadata()
        elif provider == "jira":
            jira_service.clear_runtime_credentials()
        self._applied[(current_tenant(), provider)] = None

    @staticmethod
    def _forget_salesforce_metadata() -> None:
        from app.services.salesforce_metadata_service import salesforce_metadata_service

        salesforce_metadata_service.clear_cache()

    async def sync_all(self) -> None:
        """Brings every company's connections in this process up to date. One failing does not stop the rest."""
        from app.services.company_service import company_service

        for tenant_id in await company_service.active_ids():
            try:
                await self.sync_runtime(tenant_id)
            except Exception as e:
                logger.warning(f"[Connections] Could not sync {tenant_id}: {e}")

    async def sync_runtime(self, tenant_id: Optional[str] = None) -> None:
        with tenant_scope(tenant_id or current_tenant()):
            await self._sync_current()

    async def _sync_current(self) -> None:
        """
        Brings this process in line with the saved defaults.

        The API and the worker are separate processes, so a default chosen in one, or a token
        refreshed in one, reaches the other through here.
        """
        tenant_id = current_tenant()
        loop = asyncio.get_running_loop()
        if self._sync_lock is None or self._sync_lock_loop is not loop:
            self._sync_lock, self._sync_lock_loop = asyncio.Lock(), loop
        async with self._sync_lock:
            refresh_due = False
            async with AsyncSessionLocal() as session:
                for provider in ("salesforce", "jira"):
                    conn = await self.get_default(session, tenant_id, provider)
                    if conn is None:
                        if self._applied.get((tenant_id, provider)):
                            self.deactivate(provider)
                        continue
                    if not await self.activate(session, conn):
                        # Never keep working in the previous org because the chosen one cannot load.
                        if self._applied.get((tenant_id, provider)):
                            self.deactivate(provider)
                        continue
                    if provider == "jira" and conn.auth_method == "oauth2" and conn.status == "connected":
                        _t, refresh, expires_at, _f = await self._credentials(session, conn)
                        refresh_due = bool(refresh) and (expires_at is None or expires_at - utc_now() < REFRESH_MARGIN)
            if refresh_due:
                # Atlassian access tokens last about an hour; renew before a ticket needs one.
                await jira_service.refresh_oauth_token()

    async def _sync_loop(self) -> None:
        while True:
            await asyncio.sleep(SYNC_INTERVAL_SECONDS)
            try:
                await self.sync_all()
            except Exception as e:
                logger.warning(f"[Connections] Could not sync saved connections: {e}")

    async def start(self) -> None:
        """Loads the saved defaults when a process starts, then labels older projects with their site."""
        from app.services.jira_site_service import claim_unlabelled_projects

        await self.sync_all()
        async with AsyncSessionLocal() as session:
            await claim_unlabelled_projects(session)

    def start_sync(self) -> None:
        if self._sync_task is None or self._sync_task.done():
            self._sync_task = asyncio.create_task(self._sync_loop())

    def stop_sync(self) -> None:
        if self._sync_task and not self._sync_task.done():
            self._sync_task.cancel()

    # ── Health ─────────────────────────────────────────────────────────────

    async def probe(self, session: AsyncSession, conn: PlatformConnection) -> Dict[str, Any]:
        """Checks one saved connection without touching the services tickets are using."""
        token, refresh, _expires, _fp = await self._credentials(session, conn)
        if not token or not conn.instance_url:
            return {"connected": False, "error": "No saved credentials. Sign in again."}
        if conn.provider == "jira":
            jira = JiraService(use_env=False)
            self._load_jira(jira, conn, token, refresh)
            return await jira.test_connection()

        sf = SalesforceService(use_env=False)
        self._load_salesforce(sf, conn, token, refresh)
        result = await asyncio.to_thread(sf.test_connection)
        if result.get("connected") and not same_salesforce_org(result.get("org_id"), conn.external_org_id):
            return {
                "connected": False,
                "error": f"Expected org {conn.external_org_id} but reached {result.get('org_id')}.",
            }
        return result


def current_binding() -> Dict[str, str]:
    """The org and site in use now, recorded on each plan when it is prepared."""
    return {
        "salesforce": salesforce_service.connection_key or "env",
        "jira": jira_service.connection_key or "env",
    }


def binding_problem(plan: Dict[str, Any]) -> Optional[str]:
    """Explains why a plan must not run now: it was prepared for a different org or site."""
    bound = plan.get("connection_binding")
    if not isinstance(bound, dict):
        return None
    now = current_binding()
    names = {"salesforce": "Salesforce org", "jira": "Jira site"}
    for provider, name in names.items():
        if bound.get(provider) and bound[provider] != now[provider]:
            return (
                f"This plan was prepared for {name} {bound[provider]}, but the default is now {now[provider]}. "
                "Switch the default back, or run the ticket again."
            )
    return None


platform_connection_service = PlatformConnectionService()
