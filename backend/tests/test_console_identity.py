"""
Console sign-in: local accounts, Salesforce sign-in, and the rule that a role is only ever
inherited by an address the person has proven they own.
"""
import asyncio
import uuid

import pytest

from app.config import settings
from app.db.session import AsyncSessionLocal, Base, async_engine
from app.models.db_models import Tenant, User, UserIdentity
from app.services.identity import role_sync_service as rs
from app.services.identity.password import WeakPasswordError, hash_password, validate_password, verify_password
from app.services.identity.salesforce_oauth_service import OAuthError, _same_org, salesforce_oauth_service
from app.services.identity.user_service import AuthError, RegistrationError, user_service


def run(coro):
    async def _wrapped():
        try:
            return await coro
        finally:
            await async_engine.dispose()
    return asyncio.run(_wrapped())


async def _ensure_tables():
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[User.__table__, UserIdentity.__table__])


def _email():
    return f"test-{uuid.uuid4().hex[:10]}@example.com"


async def _cleanup(email):
    async with AsyncSessionLocal() as s:
        from sqlalchemy import func, select
        u = (await s.execute(select(User).where(func.lower(User.email) == email.lower()))).scalars().first()
        if u:
            await s.delete(u)
            await s.commit()


@pytest.fixture(autouse=True)
def _no_role_sync(monkeypatch):
    """These tests are about identity, not about what the connected org says."""
    async def _derive(email, tenant_id="tenant_default"):
        return "operator", [{"source": "test"}]
    monkeypatch.setattr(rs.role_sync_service, "derive_role", _derive)
    run(_ensure_tables())


# ---------------------------------------------------------------- passwords

def test_password_round_trip():
    h = hash_password("CorrectHorse42Battery")
    assert verify_password("CorrectHorse42Battery", h)
    assert not verify_password("CorrectHorse42Batter", h)


@pytest.mark.parametrize("bad", ["short1", "nodigitsatallhere", "123456789012"])
def test_weak_passwords_are_refused(bad):
    with pytest.raises(WeakPasswordError):
        validate_password(bad, "someone@example.com")


def test_password_may_not_contain_the_email_name():
    with pytest.raises(WeakPasswordError):
        validate_password("rahulsharma99x", "rahulsharma@example.com")


# ---------------------------------------------------------------- accounts

def test_create_and_sign_in():
    email = _email()
    try:
        run(user_service.create_user(email, password="CorrectHorse42Battery", email_verified=True))
        user = run(user_service.authenticate(email, "CorrectHorse42Battery"))
        assert user.email == email and user.is_active
    finally:
        run(_cleanup(email))


def test_duplicate_account_is_refused():
    email = _email()
    try:
        run(user_service.create_user(email, password="CorrectHorse42Battery"))
        with pytest.raises(RegistrationError, match="already exists"):
            run(user_service.create_user(email, password="CorrectHorse42Battery"))
    finally:
        run(_cleanup(email))


def test_wrong_password_and_unknown_account_give_the_same_message():
    email = _email()
    try:
        run(user_service.create_user(email, password="CorrectHorse42Battery"))
        with pytest.raises(AuthError) as wrong:
            run(user_service.authenticate(email, "NotThePassword123"))
        with pytest.raises(AuthError) as unknown:
            run(user_service.authenticate(_email(), "NotThePassword123"))
        assert str(wrong.value) == str(unknown.value) == "Invalid email or password."
    finally:
        run(_cleanup(email))


def test_deactivated_account_cannot_sign_in():
    email = _email()
    try:
        created = run(user_service.create_user(email, password="CorrectHorse42Battery"))
        run(user_service.set_active(created["id"], False, tenant_id="tenant_default"))
        with pytest.raises(AuthError):
            run(user_service.authenticate(email, "CorrectHorse42Battery"))
    finally:
        run(_cleanup(email))


def test_changing_the_password_ends_existing_sessions():
    from app.core.auth import create_access_token, decode_jwt_token
    email = _email()
    try:
        created = run(user_service.create_user(email, password="CorrectHorse42Battery"))
        user = run(user_service.authenticate(email, "CorrectHorse42Battery"))
        token = create_access_token(user)
        assert decode_jwt_token(token)["sv"] == user.session_version

        run(user_service.set_password(created["id"], "AnotherPassphrase77"))
        after = run(user_service.get_by_id(created["id"]))
        # The token still verifies cryptographically, but no longer matches the account.
        assert decode_jwt_token(token)["sv"] != after.session_version
    finally:
        run(_cleanup(email))


def test_email_domain_allowlist(monkeypatch):
    monkeypatch.setattr(settings, "auth_allowed_email_domains", "example.com")
    with pytest.raises(RegistrationError, match="not allowed"):
        run(user_service.create_user("someone@elsewhere.org", password="CorrectHorse42Battery"))


def test_an_unverified_address_never_inherits_a_role(monkeypatch):
    """The guard that stops someone claiming an administrator's email and taking their access."""
    async def _derive(email, tenant_id="tenant_default"):
        return "admin", [{"source": "salesforce_administrator"}]
    monkeypatch.setattr(rs.role_sync_service, "derive_role", _derive)

    email = _email()
    try:
        unverified = run(user_service.create_user(email, password="CorrectHorse42Battery", email_verified=False))
        assert unverified["role"] == "viewer"
        verified = run(user_service.create_user(_email(), password="CorrectHorse42Battery", email_verified=True))
        assert verified["role"] == "admin"
        run(_cleanup(verified["email"]))
    finally:
        run(_cleanup(email))


# ---------------------------------------------------------------- Salesforce sign-in

def test_org_comparison_handles_15_and_18_character_ids():
    assert _same_org("00DNS00000fT6gj", "00DNS00000fT6gj2AC")
    assert not _same_org("00DNS00000fT6gj2AC", "00DXX00000aB1cd2EF")
    assert not _same_org(None, "00DNS00000fT6gj2AC")


def test_salesforce_sign_in_creates_a_verified_account(monkeypatch):
    # Whether a first-time Salesforce user may create their own account depends on the invite
    # policy, which has its own test below. This one is about the account that results, so it
    # must not depend on how many accounts happen to exist already.
    monkeypatch.setattr(settings, "auth_allow_self_signup", True)
    email = _email()
    try:
        user, created = run(user_service.upsert_from_salesforce(
            salesforce_user_id=f"005TEST{uuid.uuid4().hex[:8]}",
            organization_id="00DNS00000fT6gj2AC",
            email=email,
            full_name="Test Person",
        ))
        assert created and user.is_email_verified
    finally:
        run(_cleanup(email))


def test_unknown_salesforce_user_is_refused_when_signup_is_closed(monkeypatch):
    """With accounts invite-only, an unrecognised Salesforce user may not create their own."""
    monkeypatch.setattr(settings, "auth_allow_self_signup", False)
    existing = _email()
    try:
        run(user_service.create_user(existing, password="CorrectHorse42Battery"))
        with pytest.raises(AuthError, match="not registered"):
            run(user_service.upsert_from_salesforce(
                salesforce_user_id=f"005TEST{uuid.uuid4().hex[:8]}",
                organization_id="00DNS00000fT6gj2AC",
                email=_email(),
                full_name="Stranger",
            ))
    finally:
        run(_cleanup(existing))


def test_oauth_start_requires_configuration(monkeypatch):
    monkeypatch.setattr(settings, "sf_oauth_enabled", False)
    assert salesforce_oauth_service.is_configured() is False
    with pytest.raises(OAuthError, match="not configured"):
        salesforce_oauth_service.build_authorize_url()


def test_oauth_state_is_single_use(monkeypatch):
    monkeypatch.setattr(settings, "sf_oauth_enabled", True)
    monkeypatch.setattr(settings, "sf_oauth_client_id", "test-client")
    monkeypatch.setattr(settings, "sf_oauth_redirect_uri", "https://console.example.com/api/v1/auth/salesforce/callback")
    url = salesforce_oauth_service.build_authorize_url("/approvals")
    assert "code_challenge_method=S256" in url and "state=" in url
    state = url.split("state=")[1].split("&")[0]
    assert salesforce_oauth_service._take(state)["next"] == "/approvals"
    with pytest.raises(OAuthError, match="expired or was already used"):
        salesforce_oauth_service._take(state)


def test_an_account_created_by_an_administrator_can_hold_a_real_role(monkeypatch):
    """
    Inviting someone is the vouching step. If the invited account were left unverified it would
    be stuck as a viewer and could never approve, which is the whole point of inviting them.
    """
    async def _derive(email, tenant_id="tenant_default"):
        return "admin", [{"source": "salesforce_administrator"}]
    monkeypatch.setattr(rs.role_sync_service, "derive_role", _derive)

    email = _email()
    try:
        invited = run(user_service.create_user(
            email, password="CorrectHorse42Battery", email_verified=True, invited_by="usr_admin"
        ))
        assert invited["email_verified"] is True
        assert invited["role"] == "admin"
    finally:
        run(_cleanup(email))
