"""
The same sign-in on several separate installations.

Each installation keeps its own database. When SHARED_ACCOUNTS_DATABASE_URL is set, accounts and company
names are also kept in one small database that every installation can reach:

- Signing in first copies that person's account here, so this installation's own tables stay the ones
  everything else reads. If the shared database is down, the last copy is used.
- A change to a shared account is written there before it is saved here. If that fails, nothing changes.

Tickets, connections, files and roles worked out from Salesforce and Jira are never shared. An account
that was never shared keeps working only where it was made (see share_accounts.py).
"""
import asyncio
import logging
import ssl
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg
import certifi
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT, check_tenant_id, system_scope
from app.db.company_schema import create_company_schema
from app.db.session import AsyncSessionLocal
from app.models.db_models import Tenant, User, utc_now

logger = logging.getLogger("identity.shared_accounts")

TIMEOUT_SECONDS = 5
RETRY_AFTER_SECONDS = 15     # how long sign-ins use the local copy after a failed attempt
REFRESH_SECONDS = 60         # how soon a change made elsewhere reaches people already signed in
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_CHANGEABLE = {"password_hash", "role_override", "is_active", "must_change_password"}

_TABLES = """
SELECT pg_advisory_xact_lock(724119);
CREATE TABLE IF NOT EXISTS shared_companies (
    id varchar(64) PRIMARY KEY,
    name varchar(255) NOT NULL,
    slug varchar(64) NOT NULL,
    is_active boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS shared_accounts (
    email varchar(255) PRIMARY KEY CHECK (email = lower(email)),
    company_id varchar(64) NOT NULL REFERENCES shared_companies(id),
    full_name varchar(255),
    password_hash varchar(255),
    role_override varchar(32),
    is_active boolean NOT NULL DEFAULT true,
    email_verified boolean NOT NULL DEFAULT false,
    must_change_password boolean NOT NULL DEFAULT false
);
"""
_ACCOUNTS = """
SELECT a.*, c.name AS company_name, c.slug AS company_slug, c.is_active AS company_active
FROM shared_accounts a JOIN shared_companies c ON c.id = a.company_id
"""


class SharedAccountsUnavailable(Exception):
    """The shared accounts database could not be used. The message is safe to show."""


class AlreadyShared(Exception):
    """Another installation already has an account with this address."""


def connect_options(url: str) -> Dict[str, Any]:
    """asyncpg arguments for a connection string as a hosting provider shows it. Always encrypted off this PC."""
    parts = urlsplit((url or "").strip())
    if parts.scheme.split("+")[0] not in ("postgres", "postgresql") or not parts.hostname:
        raise ValueError("SHARED_ACCOUNTS_DATABASE_URL must look like postgresql://user:password@host/database.")
    query = dict(parse_qsl(parts.query))
    mode = query.pop("sslmode", "")
    query.pop("channel_binding", None)
    local = parts.hostname in _LOCAL_HOSTS
    if mode == "disable" and not local:
        raise ValueError("SHARED_ACCOUNTS_DATABASE_URL must use an encrypted connection.")
    return {
        "dsn": urlunsplit(("postgresql", parts.netloc, parts.path, urlencode(query), "")),
        "ssl": False if local and mode in ("", "disable") else ssl.create_default_context(cafile=certifi.where()),
        "timeout": TIMEOUT_SECONDS,
        "command_timeout": TIMEOUT_SECONDS,
        "statement_cache_size": 0,  # poolers in front of hosted databases do not keep prepared statements
    }


class SharedAccountsService:
    def __init__(self) -> None:
        self._tables_ready_for = ""
        self._failed_at = float("-inf")
        self._refreshed_at = float("-inf")
        self._changes = 0
        self._task: Optional[asyncio.Task] = None

    @property
    def enabled(self) -> bool:
        return bool((settings.shared_accounts_database_url or "").strip())

    @asynccontextmanager
    async def _connection(self):
        """One transaction in the shared database."""
        url = settings.shared_accounts_database_url
        conn = None
        try:
            conn = await asyncpg.connect(**connect_options(url))
            async with conn.transaction():
                if self._tables_ready_for != url:
                    await conn.execute(_TABLES)
                yield conn
            self._tables_ready_for = url
            self._failed_at = float("-inf")
        except (OSError, asyncio.TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError, ValueError) as e:
            self._failed_at = time.monotonic()
            # Only the kind of failure: the full message can name the server and user.
            logger.warning("Shared accounts database could not be used (%s).", type(e).__name__)
            raise SharedAccountsUnavailable(
                "The shared accounts database cannot be reached, so nothing was changed. Please try again shortly."
            ) from e
        finally:
            if conn is not None:
                await self._close(conn)

    @staticmethod
    async def _close(conn) -> None:
        try:
            await conn.close(timeout=TIMEOUT_SECONDS)
        except Exception:
            conn.terminate()

    # ------------------------------------------------------------------ shared -> here

    async def fetch(self, email: Optional[str] = None) -> List[Dict[str, Any]]:
        async with self._connection() as conn:
            if email is None:
                rows = await conn.fetch(_ACCOUNTS + " ORDER BY a.email")
            else:
                rows = await conn.fetch(_ACCOUNTS + " WHERE a.email = $1", email.strip().lower())
        return [dict(row) for row in rows]

    async def before_sign_in(self, email: str) -> None:
        """Brings one account up to date. Falls back to the copy already here when that is not possible."""
        if not self.enabled or time.monotonic() - self._failed_at < RETRY_AFTER_SECONDS:
            return
        try:
            await self._bring_in(email)
        except SharedAccountsUnavailable:
            logger.warning("Signing in with the last saved copy of the accounts.")

    async def refresh(self) -> None:
        """Brings every shared account up to date, or raises SharedAccountsUnavailable."""
        if self.enabled:
            self._refreshed_at = time.monotonic()
            await self._bring_in(None)

    async def refresh_for_reading(self) -> None:
        """For lists of people and companies, which are still worth showing when they may be out of date."""
        try:
            await self.refresh()
        except SharedAccountsUnavailable:
            pass

    def refresh_soon(self) -> None:
        """Called on every request, so a deactivation elsewhere also ends sessions here within about a minute."""
        if not self.enabled or time.monotonic() - self._refreshed_at < REFRESH_SECONDS:
            return
        self._refreshed_at = time.monotonic()
        self._task = asyncio.create_task(self._refresh_quietly())

    async def _refresh_quietly(self) -> None:
        try:
            await self.refresh()
        except SharedAccountsUnavailable:
            pass
        except Exception as e:
            logger.error("Shared accounts could not be copied here: %s", e)

    async def _bring_in(self, email: Optional[str]) -> None:
        changes = self._changes
        for row in await self.fetch(email):
            if self._changes != changes:
                return  # Something was changed here after this was read; the next refresh has the result.
            try:
                await self._save_here(row)
            except (IntegrityError, ValueError) as e:
                # Another request is adding the same account, or its company cannot exist here.
                logger.warning("A shared account was not copied here (%s).", type(e).__name__)

    async def _save_here(self, row: Dict[str, Any]) -> None:
        with system_scope():
            async with AsyncSessionLocal() as session:
                company = await session.get(Tenant, row["company_id"])
                if company is None:
                    company = Tenant(
                        id=check_tenant_id(row["company_id"]),
                        name=row["company_name"],
                        slug=row["company_slug"],
                        is_active=row["company_active"],
                    )
                    session.add(company)
                    await session.flush()
                    if company.id != DEFAULT_TENANT:
                        await (await session.connection()).run_sync(create_company_schema, company.id)
                elif company.id != DEFAULT_TENANT and company.is_active != row["company_active"]:
                    company.is_active = row["company_active"]

                user = (
                    await session.execute(select(User).where(func.lower(User.email) == row["email"]))
                ).scalars().first()
                if user is None:
                    user = User(
                        tenant_id=company.id, email=row["email"], full_name=row["full_name"], derived_role="viewer",
                        invited_by="shared_accounts", password_hash=row["password_hash"], is_active=row["is_active"],
                    )
                    session.add(user)
                elif user.tenant_id != company.id:
                    # Moving a person between companies would show them someone else's data.
                    logger.error("Account %s belongs to a different company here, so its shared copy is ignored.", user.id)
                    return
                if user.password_hash != row["password_hash"] or (user.is_active and not row["is_active"]):
                    user.session_version = (user.session_version or 1) + 1  # sign out everywhere here too
                for field in _CHANGEABLE:
                    if getattr(user, field) != row[field]:
                        setattr(user, field, row[field])
                if row["email_verified"] and not user.email_verified_at:
                    user.email_verified_at = utc_now()
                if session.new or session.dirty:
                    await session.commit()

    # ------------------------------------------------------------------ here -> shared

    async def add(self, user: User, company: Tenant) -> None:
        """Shares a new account and its company. Call just before saving the account here."""
        if not self.enabled:
            return
        self._changes += 1
        async with self._connection() as conn:
            await conn.execute(
                "INSERT INTO shared_companies (id, name, slug, is_active) VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING",
                company.id, company.name, company.slug, bool(company.is_active),
            )
            added = await conn.fetchval(
                """INSERT INTO shared_accounts (email, company_id, full_name, password_hash, role_override,
                       is_active, email_verified, must_change_password)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT DO NOTHING RETURNING email""",
                user.email.lower(), company.id, user.full_name, user.password_hash, user.role_override,
                user.is_active is not False, bool(user.email_verified_at), bool(user.must_change_password),
            )
            if not added:
                raise AlreadyShared()  # also undoes the company, which would have nobody in it

    async def change(self, email: str, **fields: Any) -> None:
        """Changes a shared account. Call just before saving here. Does nothing for one that is not shared."""
        if not self.enabled:
            return
        if not fields or not set(fields) <= _CHANGEABLE:
            raise ValueError("Unknown account field.")
        self._changes += 1
        columns = ", ".join(f"{name} = ${i}" for i, name in enumerate(fields, start=2))
        async with self._connection() as conn:
            await conn.execute(f"UPDATE shared_accounts SET {columns} WHERE email = $1", email.lower(), *fields.values())

    async def change_company(self, company_id: str, is_active: bool) -> None:
        if not self.enabled:
            return
        self._changes += 1
        async with self._connection() as conn:
            await conn.execute("UPDATE shared_companies SET is_active = $2 WHERE id = $1", company_id, is_active)


shared_accounts = SharedAccountsService()
