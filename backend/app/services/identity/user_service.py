"""
Console accounts: creation, sign-in, identity linking and the first-administrator bootstrap.

Sign-in failures are deliberately indistinguishable from each other, so this never reveals
whether an address has an account.
"""
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT, system_scope, tenant_scope
from app.db.session import AsyncSessionLocal
from app.models.db_models import Tenant, User, UserIdentity
from app.services.identity.password import hash_password, validate_password, verify_password
from app.services.identity.role_sync_service import role_sync_service
from app.services.identity.shared_accounts_service import AlreadyShared, shared_accounts

logger = logging.getLogger("identity.users")


class AuthError(Exception):
    """Sign-in refused. The message is safe to show and never says which part was wrong."""


class RegistrationError(Exception):
    """The account could not be created."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _LoginThrottle:
    """
    Slows down password guessing per address.
    Uses Redis sorted sets when available so lockouts are shared across API replicas,
    with an in-process thread-safe fallback when Redis is unreachable.
    """

    KEY_PREFIX = "ams:auth:fail:"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: Dict[str, List[float]] = {}

    def _redis(self):
        try:
            from app.core.redis_client import get_sync_redis
            return get_sync_redis()
        except Exception:
            return None

    def check(self, key: str) -> None:
        client = self._redis()
        if client is not None:
            try:
                rkey = f"{self.KEY_PREFIX}{key}"
                cutoff = time.time() - settings.auth_login_lockout_seconds
                pipe = client.pipeline()
                pipe.zremrangebyscore(rkey, "-inf", cutoff)
                pipe.zcard(rkey)
                _, recent_count = pipe.execute()
                if int(recent_count or 0) >= settings.auth_max_login_attempts:
                    raise AuthError("Too many sign-in attempts. Please wait a few minutes and try again.")
                return
            except AuthError:
                raise
            except Exception as e:
                logger.debug(f"[LoginThrottle] Redis check fallback: {e}")

        with self._lock:
            cutoff = time.monotonic() - settings.auth_login_lockout_seconds
            recent = [t for t in self._failures.get(key, []) if t > cutoff]
            self._failures[key] = recent
            if len(recent) >= settings.auth_max_login_attempts:
                raise AuthError("Too many sign-in attempts. Please wait a few minutes and try again.")

    def record_failure(self, key: str) -> None:
        client = self._redis()
        if client is not None:
            try:
                rkey = f"{self.KEY_PREFIX}{key}"
                now = time.time()
                member = f"{now:.6f}:{time.monotonic_ns()}"
                ttl = max(60, int(settings.auth_login_lockout_seconds) + 5)
                pipe = client.pipeline()
                pipe.zadd(rkey, {member: now})
                pipe.expire(rkey, ttl)
                pipe.execute()
                return
            except Exception as e:
                logger.debug(f"[LoginThrottle] Redis record fallback: {e}")

        with self._lock:
            self._failures.setdefault(key, []).append(time.monotonic())

    def clear(self, key: str) -> None:
        client = self._redis()
        if client is not None:
            try:
                client.delete(f"{self.KEY_PREFIX}{key}")
            except Exception as e:
                logger.debug(f"[LoginThrottle] Redis clear fallback: {e}")

        with self._lock:
            self._failures.pop(key, None)


class UserService:
    def __init__(self) -> None:
        self.throttle = _LoginThrottle()

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def normalise_email(email: str) -> str:
        return (email or "").strip().lower()

    def check_email_allowed(self, email: str, tenant_id: str = DEFAULT_TENANT) -> None:
        allowed = settings.allowed_email_domains_list
        # The server's list names the first company's domains. Others are vouched for by their own administrators.
        if not allowed or tenant_id != DEFAULT_TENANT:
            return
        domain = self.normalise_email(email).rpartition("@")[2]
        if domain not in allowed:
            raise RegistrationError("That email domain is not allowed to sign in to this console.")

    @staticmethod
    async def _ensure_tenant(session, tenant_id: str) -> None:
        if await session.get(Tenant, tenant_id):
            return
        session.add(Tenant(id=tenant_id, name="Default Organization", slug=tenant_id.replace("tenant_", "") or "default"))
        await session.flush()

    async def check_can_register(self, email: str, password: str) -> None:
        """Raises before anything is created if an account with these details would be refused."""
        low = self.normalise_email(email)
        if "@" not in low:
            raise RegistrationError("Please provide a valid email address.")
        validate_password(password, low)
        await shared_accounts.refresh()
        with system_scope():
            async with AsyncSessionLocal() as session:
                if (await session.execute(select(User.id).where(func.lower(User.email) == low))).first():
                    raise RegistrationError("An account already exists for that email address.")

    @staticmethod
    async def _own_user(session, user_id: str, tenant_id: str) -> User:
        """An account, only if it belongs to the given company."""
        user = await session.get(User, user_id)
        if not user or user.tenant_id != tenant_id:
            raise AuthError("Account not found.")
        return user

    # ------------------------------------------------------------------ reads

    async def get_with_company(self, user_id: str) -> Tuple[Optional[User], Optional[Tenant]]:
        """An account and its company. Used before the company is known."""
        with system_scope():
            async with AsyncSessionLocal() as session:
                user = await session.get(User, user_id)
                tenant = await session.get(Tenant, user.tenant_id) if user else None
                return user, tenant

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
        await shared_accounts.refresh_for_reading()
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

        with tenant_scope(tenant_id):
            return await self._create_user(
                low, tenant_id, password, full_name, email_verified, invited_by, role_override, must_change_password
            )

    async def _create_user(
        self, low, tenant_id, password, full_name, email_verified, invited_by, role_override, must_change_password
    ) -> Dict[str, Any]:
        async with AsyncSessionLocal() as session:
            await self._ensure_tenant(session, tenant_id)
            existing = (await session.execute(select(User).where(func.lower(User.email) == low))).scalars().first()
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
            await self._share_new(session, user)
            await session.commit()
            await session.refresh(user)
            logger.info(f"[Users] Created {low} in {tenant_id} (role {user.role})")
            return self.to_public(user)

    @staticmethod
    async def _share_new(session, user: User) -> None:
        """Adds a new account to the shared accounts, if this installation uses them."""
        if not shared_accounts.enabled:
            return
        await session.flush()
        try:
            await shared_accounts.add(user, await session.get(Tenant, user.tenant_id))
        except AlreadyShared:
            raise RegistrationError("An account already exists for that email address.")

    async def set_password(self, user_id: str, new_password: str) -> None:
        async with AsyncSessionLocal() as session:
            user = await session.get(User, user_id)
            if not user:
                raise AuthError("Account not found.")
            validate_password(new_password, user.email)
            user.password_hash = hash_password(new_password)
            user.must_change_password = False
            user.session_version = (user.session_version or 1) + 1  # sign out everywhere
            await shared_accounts.change(user.email, password_hash=user.password_hash, must_change_password=False)
            await session.commit()

    async def set_active(self, user_id: str, is_active: bool, *, tenant_id: str) -> Dict[str, Any]:
        async with AsyncSessionLocal() as session:
            user = await self._own_user(session, user_id, tenant_id)
            user.is_active = is_active
            if not is_active:
                user.session_version = (user.session_version or 1) + 1
            await shared_accounts.change(user.email, is_active=is_active)
            await session.commit()
            await session.refresh(user)
            return self.to_public(user)

    async def set_role_override(self, user_id: str, role: Optional[str], *, tenant_id: str) -> Dict[str, Any]:
        allowed = {None, "viewer", "operator", "approver", "admin"}
        if role not in allowed:
            raise RegistrationError(f"Role must be one of {sorted(r for r in allowed if r)}.")
        async with AsyncSessionLocal() as session:
            user = await self._own_user(session, user_id, tenant_id)
            user.role_override = role
            await shared_accounts.change(user.email, role_override=role)
            await session.commit()
            await session.refresh(user)
            return self.to_public(user)

    async def resync_role(self, user_id: str, *, tenant_id: str) -> Dict[str, Any]:
        async with AsyncSessionLocal() as session:
            user = await self._own_user(session, user_id, tenant_id)
            await role_sync_service.sync_user(user)
            await session.commit()
            await session.refresh(user)
            return self.to_public(user)

    # ------------------------------------------------------------------ sign in

    async def authenticate(self, email: str, password: str) -> User:
        """Checks a password. The address decides the company, since it belongs to only one."""
        low = self.normalise_email(email)
        throttle_key = f"{DEFAULT_TENANT}:{low}"
        self.throttle.check(throttle_key)
        await shared_accounts.before_sign_in(low)

        with system_scope():
            async with AsyncSessionLocal() as session:
                row = (await session.execute(
                    select(User.tenant_id, Tenant.is_active)
                    .join(Tenant, Tenant.id == User.tenant_id)
                    .where(func.lower(User.email) == low)
                )).first()
        tenant_id, company_active = row or (DEFAULT_TENANT, True)

        # The role is worked out from this company's own Salesforce and Jira.
        with tenant_scope(tenant_id):
            return await self._authenticate(low, password, throttle_key, company_active)

    async def _authenticate(self, low: str, password: str, throttle_key: str, company_active: bool) -> User:
        async with AsyncSessionLocal() as session:
            user = (await session.execute(select(User).where(func.lower(User.email) == low))).scalars().first()

            if not user or not user.password_hash or not verify_password(password, user.password_hash):
                self.throttle.record_failure(throttle_key)
                # Deliberately the same message in every failure case.
                raise AuthError("Invalid email or password.")
            if not user.is_active or not company_active:
                self.throttle.record_failure(throttle_key)
                raise AuthError("Invalid email or password.")

            self.throttle.clear(throttle_key)
            user.last_login_at = _now()
            await role_sync_service.sync_user(user)
            await session.commit()
            await session.refresh(user)
            return user

    # ------------------------------------------------------------------ external identities

    async def company_for_salesforce(self, identity: Dict[str, Any]) -> str:
        """
        Which company a person proven by Salesforce signs in to.

        `companies` are the ones whose default org they came from. An account in any other company is
        never considered, because an org's administrator can put any address on a user there.
        """
        companies = identity["companies"]
        if len(companies) == 1:
            return companies[0]
        low = self.normalise_email(identity.get("email") or "")
        await shared_accounts.before_sign_in(low)
        with system_scope():
            async with AsyncSessionLocal() as session:
                stmt = select(User.tenant_id).where(func.lower(User.email) == low, User.tenant_id.in_(companies))
                tenant_id = (await session.execute(stmt)).scalars().first()
        if not tenant_id:
            raise AuthError("This Salesforce account is not registered on the console. Ask an administrator to invite you.")
        return tenant_id

    async def upsert_from_salesforce(
        self,
        *,
        salesforce_user_id: str,
        organization_id: str,
        email: str,
        full_name: Optional[str],
        tenant_id: str = DEFAULT_TENANT,
        details: Optional[Dict[str, Any]] = None,
    ) -> Tuple[User, bool]:
        """
        Signs a person in from a verified Salesforce identity, creating the account on first use.
        The caller must already have checked the organization is the connected one.
        Returns (user, was_created).
        """
        low = self.normalise_email(email)
        if "@" not in low:
            raise AuthError("Salesforce did not return a usable email address for this user.")
        self.check_email_allowed(low, tenant_id)
        await shared_accounts.before_sign_in(low)

        async with AsyncSessionLocal() as session:
            await self._ensure_tenant(session, tenant_id)
            identity = (await session.execute(
                select(UserIdentity).where(
                    UserIdentity.provider == "salesforce",
                    UserIdentity.provider_user_id == salesforce_user_id,
                )
            )).scalars().first()

            # A sandbox keeps the user ids of the org it was copied from, so the id counts only with its org.
            known_here = bool(identity) and (identity.provider_org_id or "")[:15] == organization_id[:15]
            user = await session.get(User, identity.user_id) if known_here else None
            if user and user.tenant_id != tenant_id:
                raise AuthError("This Salesforce account is not registered on the console.")
            created = False

            if not user:
                user = (await session.execute(select(User).where(func.lower(User.email) == low))).scalars().first()
                if user and user.tenant_id != tenant_id:
                    raise AuthError("This Salesforce account is not registered on the console.")

            if not user:
                open_signup = settings.auth_allow_self_signup and tenant_id == DEFAULT_TENANT
                if not open_signup and await self._has_any_user(session, tenant_id):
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

            if identity and not known_here:
                if identity.user_id != user.id:
                    raise AuthError("This Salesforce account is already linked to another person.")
                identity.provider_org_id = organization_id
            if not identity:
                session.add(UserIdentity(
                    user_id=user.id,
                    provider="salesforce",
                    provider_user_id=salesforce_user_id,
                    provider_email=low,
                    provider_org_id=organization_id,
                    details=details or {},
                ))

            user.last_login_at = _now()
            await role_sync_service.sync_user(user)
            if created:
                await self._share_new(session, user)
            await session.commit()
            await session.refresh(user)
            logger.info(f"[Users] Salesforce sign-in for {low} (created={created}, role={user.role})")
            return user, created

    @staticmethod
    async def _has_any_user(session, tenant_id: str) -> bool:
        stmt = select(func.count()).select_from(User).where(User.tenant_id == tenant_id)
        return int((await session.execute(stmt)).scalar() or 0) > 0


user_service = UserService()
