"""
Console accounts: creation, sign-in, identity linking and the first-administrator bootstrap.

Sign-in failures are deliberately indistinguishable from each other, so this never reveals
whether an address has an account.
"""
import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.db_models import Tenant, User, UserIdentity
from app.services.identity.password import hash_password, validate_password, verify_password
from app.services.identity.role_sync_service import role_sync_service

logger = logging.getLogger("identity.users")

DEFAULT_TENANT = "tenant_default"


class AuthError(Exception):
    """Sign-in refused. The message is safe to show and never says which part was wrong."""


class RegistrationError(Exception):
    """The account could not be created."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _LoginThrottle:
    """Slows down guessing per address. In-process; a shared store is needed once there are several workers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: Dict[str, List[float]] = {}

    def check(self, key: str) -> None:
        with self._lock:
            cutoff = time.monotonic() - settings.auth_login_lockout_seconds
            recent = [t for t in self._failures.get(key, []) if t > cutoff]
            self._failures[key] = recent
            if len(recent) >= settings.auth_max_login_attempts:
                raise AuthError("Too many sign-in attempts. Please wait a few minutes and try again.")

    def record_failure(self, key: str) -> None:
        with self._lock:
            self._failures.setdefault(key, []).append(time.monotonic())

    def clear(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


class ChooseWorkspace(Exception):
    """The email and password are right in more than one workspace."""

    def __init__(self, workspaces: List[Dict[str, str]]) -> None:
        super().__init__("Choose which workspace to open.")
        self.workspaces = workspaces


class UserService:
    def __init__(self) -> None:
        self.throttle = _LoginThrottle()

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def normalise_email(email: str) -> str:
        return (email or "").strip().lower()

    def check_email_allowed(self, email: str, tenant_id: str = DEFAULT_TENANT) -> None:
        """The list in the settings names our own domains, so it says nothing about a customer's."""
        allowed = settings.allowed_email_domains_list
        if not allowed or tenant_id != DEFAULT_TENANT:
            return
        domain = self.normalise_email(email).rpartition("@")[2]
        if domain not in allowed:
            raise RegistrationError("That email domain is not allowed to sign in to this console.")

    @staticmethod
    async def _ensure_tenant(session, tenant_id: str) -> None:
        if (await session.execute(select(Tenant.id).where(Tenant.id == tenant_id))).first():
            return
        if tenant_id != DEFAULT_TENANT:  # customers are added on purpose, never by a sign-in
            raise RegistrationError("That workspace does not exist.")
        session.add(Tenant(id=tenant_id, name="Default Organization", slug=tenant_id.replace("tenant_", "") or "default"))
        await session.flush()

    # ------------------------------------------------------------------ reads

    async def get_by_email(self, email: str, tenant_id: str = DEFAULT_TENANT) -> Optional[User]:
        low = self.normalise_email(email)
        async with AsyncSessionLocal() as session:
            stmt = select(User).where(func.lower(User.email) == low, User.tenant_id == tenant_id)
            return (await session.execute(stmt)).scalars().first()

    async def get_by_id(self, user_id: str) -> Optional[User]:
        async with AsyncSessionLocal() as session:
            return await session.get(User, user_id)

    async def count_users(self, tenant_id: str = DEFAULT_TENANT) -> int:
        async with AsyncSessionLocal() as session:
            stmt = select(func.count()).select_from(User).where(User.tenant_id == tenant_id)
            return int((await session.execute(stmt)).scalar() or 0)

    async def list_users(self, tenant_id: str = DEFAULT_TENANT) -> List[Dict[str, Any]]:
        async with AsyncSessionLocal() as session:
            stmt = select(User).where(User.tenant_id == tenant_id).order_by(User.email)
            return [self.to_public(u) for u in (await session.execute(stmt)).scalars().all()]

    @staticmethod
    def to_public(user: User) -> Dict[str, Any]:
        return {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "derived_role": user.derived_role,
            "role_override": user.role_override,
            "role_sources": user.role_sources or [],
            "is_active": user.is_active,
            "email_verified": user.is_email_verified,
            "must_change_password": user.must_change_password,
            "tenant_id": user.tenant_id,
            "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
            "has_password": bool(user.password_hash),
        }

    # ------------------------------------------------------------------ writes

    async def create_user(
        self,
        email: str,
        *,
        tenant_id: str = DEFAULT_TENANT,
        password: Optional[str] = None,
        full_name: Optional[str] = None,
        email_verified: bool = False,
        invited_by: Optional[str] = None,
        role_override: Optional[str] = None,
        must_change_password: bool = False,
    ) -> Dict[str, Any]:
        low = self.normalise_email(email)
        if "@" not in low:
            raise RegistrationError("Please provide a valid email address.")
        self.check_email_allowed(low, tenant_id)
        if password is not None:
            validate_password(password, low)

        async with AsyncSessionLocal() as session:
            await self._ensure_tenant(session, tenant_id)
            existing = (await session.execute(
                select(User).where(func.lower(User.email) == low, User.tenant_id == tenant_id)
            )).scalars().first()
            if existing:
                raise RegistrationError("An account already exists for that email address.")

            user = User(
                tenant_id=tenant_id,
                email=low,
                full_name=full_name,
                password_hash=hash_password(password) if password else None,
                email_verified_at=_now() if email_verified else None,
                invited_by=invited_by,
                role_override=role_override,
                must_change_password=must_change_password,
                derived_role="viewer",
            )
            session.add(user)
            if email_verified:
                await role_sync_service.sync_user(user)
            await session.commit()
            await session.refresh(user)
            logger.info(f"[Users] Created {low} in {tenant_id} (role {user.role})")
            return self.to_public(user)

    async def set_password(self, user_id: str, new_password: str) -> None:
        async with AsyncSessionLocal() as session:
            user = await session.get(User, user_id)
            if not user:
                raise AuthError("Account not found.")
            validate_password(new_password, user.email)
            user.password_hash = hash_password(new_password)
            user.must_change_password = False
            user.session_version = (user.session_version or 1) + 1  # sign out everywhere
            await session.commit()

    @staticmethod
    async def _in_tenant(session, user_id: str, tenant_id: str) -> User:
        """An administrator may only touch accounts in their own workspace, whatever id they send."""
        user = await session.get(User, user_id)
        if not user or user.tenant_id != tenant_id:
            raise AuthError("Account not found.")
        return user

    async def set_active(self, user_id: str, is_active: bool, tenant_id: str = DEFAULT_TENANT) -> Dict[str, Any]:
        async with AsyncSessionLocal() as session:
            user = await self._in_tenant(session, user_id, tenant_id)
            user.is_active = is_active
            if not is_active:
                user.session_version = (user.session_version or 1) + 1
            await session.commit()
            await session.refresh(user)
            return self.to_public(user)

    async def set_role_override(
        self, user_id: str, role: Optional[str], tenant_id: str = DEFAULT_TENANT
    ) -> Dict[str, Any]:
        allowed = {None, "viewer", "operator", "approver", "admin"}
        if role not in allowed:
            raise RegistrationError(f"Role must be one of {sorted(r for r in allowed if r)}.")
        async with AsyncSessionLocal() as session:
            user = await self._in_tenant(session, user_id, tenant_id)
            user.role_override = role
            await session.commit()
            await session.refresh(user)
            return self.to_public(user)

    async def resync_role(self, user_id: str, tenant_id: str = DEFAULT_TENANT) -> Dict[str, Any]:
        async with AsyncSessionLocal() as session:
            user = await self._in_tenant(session, user_id, tenant_id)
            await role_sync_service.sync_user(user)
            await session.commit()
            await session.refresh(user)
            return self.to_public(user)

    # ------------------------------------------------------------------ sign in

    async def authenticate(self, email: str, password: str, tenant_id: Optional[str] = None) -> User:
        """
        Finds the workspace from the email and password. The same person may have an account in
        several; ChooseWorkspace is raised only when the password is right in more than one, so it
        tells nothing to someone who does not know it.
        """
        low = self.normalise_email(email)
        self.throttle.check(low)  # per address, or each workspace would allow its own round of guesses

        async with AsyncSessionLocal() as session:
            found = select(User).join(Tenant, Tenant.id == User.tenant_id).where(
                func.lower(User.email) == low, User.is_active.is_(True), Tenant.is_active.is_(True),
                User.password_hash.is_not(None),
            )
            if tenant_id:
                found = found.where(User.tenant_id == tenant_id)
            matches = [
                u for u in (await session.execute(found.order_by(User.tenant_id))).scalars().all()
                if await asyncio.to_thread(verify_password, password, u.password_hash)
            ]
            if not matches:
                self.throttle.record_failure(low)
                # Deliberately the same message in every failure case.
                raise AuthError("Invalid email or password.")

            self.throttle.clear(low)
            if len(matches) > 1:
                names = dict((await session.execute(
                    select(Tenant.id, Tenant.name).where(Tenant.id.in_([u.tenant_id for u in matches])))).all())
                raise ChooseWorkspace([{"id": u.tenant_id, "name": names[u.tenant_id]} for u in matches])

            user = matches[0]
            user.last_login_at = _now()
            await role_sync_service.sync_user(user)
            await session.commit()
            await session.refresh(user)
            return user

    # ------------------------------------------------------------------ external identities

    async def upsert_from_salesforce(
        self,
        *,
        salesforce_user_id: str,
        organization_id: str,
        email: str,
        full_name: Optional[str],
        tenant_id: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> Tuple[User, bool]:
        """
        Signs a person in from a verified Salesforce identity, creating the account on first use.
        The caller must already have found the workspace that this organization belongs to.
        Returns (user, was_created).
        """
        low = self.normalise_email(email)
        if "@" not in low:
            raise AuthError("Salesforce did not return a usable email address for this user.")
        self.check_email_allowed(low, tenant_id)

        async with AsyncSessionLocal() as session:
            await self._ensure_tenant(session, tenant_id)
            identity = (await session.execute(
                select(UserIdentity).where(
                    UserIdentity.provider == "salesforce",
                    UserIdentity.provider_user_id == salesforce_user_id,
                )
            )).scalars().first()

            user = await session.get(User, identity.user_id) if identity else None
            if user and user.tenant_id != tenant_id:
                # Their org has moved to another workspace. The old account stays behind.
                user = None
            created = False

            if not user:
                user = (await session.execute(
                    select(User).where(func.lower(User.email) == low, User.tenant_id == tenant_id)
                )).scalars().first()

            if not user:
                if not settings.auth_allow_self_signup and await self._has_any_user(session, tenant_id):
                    raise AuthError(
                        "This Salesforce account is not registered on the console. "
                        "Ask an administrator to invite you."
                    )
                user = User(tenant_id=tenant_id, email=low, full_name=full_name, derived_role="viewer")
                session.add(user)
                await session.flush()
                created = True

            # Signing in through Salesforce proves the address.
            user.email_verified_at = user.email_verified_at or _now()
            user.full_name = user.full_name or full_name
            user.is_active = True if created else user.is_active
            if not user.is_active:
                raise AuthError("This account has been deactivated.")

            if not identity:
                session.add(UserIdentity(
                    user_id=user.id,
                    provider="salesforce",
                    provider_user_id=salesforce_user_id,
                    provider_email=low,
                    provider_org_id=organization_id,
                    details=details or {},
                ))
            elif identity.user_id != user.id:
                # Assigned through the relationship: the old account must not delete it as an orphan.
                identity.user = user
                identity.provider_org_id = organization_id

            user.last_login_at = _now()
            await role_sync_service.sync_user(user)
            await session.commit()
            await session.refresh(user)
            logger.info(f"[Users] Salesforce sign-in for {low} (created={created}, role={user.role})")
            return user, created

    @staticmethod
    async def _has_any_user(session, tenant_id: str) -> bool:
        stmt = select(func.count()).select_from(User).where(User.tenant_id == tenant_id)
        return int((await session.execute(stmt)).scalar() or 0) > 0


user_service = UserService()
