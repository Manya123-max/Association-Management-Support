"""
The same sign-in on several installations.

The shared database is played by two extra tables in the test database. "Another PC" is played by changing
those tables directly, or by removing an account here so it exists only there.
"""
import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT, system_scope
from app.db.company_schema import drop_company_schema, schema_for
from app.db.session import SYNC_DATABASE_URL, SyncSessionLocal, sync_engine
from app.main import app
from app.models.db_models import User
from app.services.company_service import company_service
from app.services.identity.password import hash_password
from app.services.identity.share_accounts import share_existing
from app.services.identity.shared_accounts_service import (
    SharedAccountsUnavailable,
    connect_options,
    shared_accounts,
)
from app.services.identity.user_service import AuthError, RegistrationError, user_service

PASSWORD = "Shared-Check-7421"
NEW_PASSWORD = "Changed-Elsewhere-9315"
URL = SYNC_DATABASE_URL.replace("postgresql+psycopg2://", "postgresql://")
DOWN = "postgresql://nobody:x@127.0.0.1:1/none"


def run(coro):
    return asyncio.run(coro)


def sql(statement, **params):
    with sync_engine.begin() as conn:
        result = conn.execute(text(statement), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def local(email):
    with system_scope(), SyncSessionLocal() as s:
        return s.execute(select(User).where(User.email == email)).scalars().first()


def forget_here(email):
    """Leaves the account only in the shared database, as on a PC that has never seen it."""
    sql("DELETE FROM users WHERE email = :e", e=email)


@pytest.fixture
def shared(monkeypatch):
    monkeypatch.setattr(settings, "shared_accounts_database_url", URL)
    for name, value in (("_tables_ready_for", ""), ("_failed_at", float("-inf")), ("_refreshed_at", float("-inf"))):
        monkeypatch.setattr(shared_accounts, name, value)
    sql("DROP TABLE IF EXISTS shared_accounts, shared_companies")
    yield
    sql("DROP TABLE IF EXISTS shared_accounts, shared_companies")
    sql("DELETE FROM users WHERE email LIKE '%@shared.test'")
    for row in sql("SELECT id FROM tenants WHERE id LIKE 'tenant_shared_%'"):
        with sync_engine.begin() as conn:
            drop_company_schema(conn, row["id"])
            conn.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": row["id"]})


@pytest.fixture
def person(shared):
    """An account made here, which shares it."""
    email = f"p-{uuid.uuid4().hex[:6]}@shared.test"
    run(user_service.create_user(email, password=PASSWORD, email_verified=True, role_override="approver"))
    return email


def test_nothing_is_shared_unless_it_is_set_up(monkeypatch):
    def refuse():
        raise AssertionError("connected without being set up")

    monkeypatch.setattr(shared_accounts, "_connection", refuse)
    email = f"off-{uuid.uuid4().hex[:6]}@shared.test"
    run(user_service.create_user(email, password=PASSWORD, email_verified=True))
    assert run(user_service.authenticate(email, PASSWORD)).email == email
    forget_here(email)


def test_an_account_made_elsewhere_signs_in_here_with_the_same_password_and_role(person):
    forget_here(person)
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", json={"email": person, "password": "wrong"}).status_code == 401
        res = client.post("/api/v1/auth/login", json={"email": person.upper(), "password": PASSWORD})
    assert res.status_code == 200, res.text
    assert res.json()["user"]["role"] == "approver"
    assert local(person).tenant_id == DEFAULT_TENANT


def test_changes_made_here_reach_the_shared_accounts(person):
    user = local(person)
    run(user_service.set_password(user.id, NEW_PASSWORD))
    run(user_service.set_role_override(user.id, "viewer", tenant_id=DEFAULT_TENANT))
    run(user_service.set_active(user.id, False, tenant_id=DEFAULT_TENANT))
    row = sql("SELECT * FROM shared_accounts WHERE email = :e", e=person)[0]
    assert row["password_hash"] == local(person).password_hash
    assert (row["role_override"], row["is_active"], row["must_change_password"]) == ("viewer", False, False)


def test_a_password_changed_elsewhere_replaces_the_old_one_and_ends_sessions(person):
    before = local(person).session_version
    sql("UPDATE shared_accounts SET password_hash = :h WHERE email = :e", h=hash_password(NEW_PASSWORD), e=person)
    with pytest.raises(AuthError):
        run(user_service.authenticate(person, PASSWORD))
    assert run(user_service.authenticate(person, NEW_PASSWORD)).session_version == before + 1
    # Signing in again changes nothing further.
    assert run(user_service.authenticate(person, NEW_PASSWORD)).session_version == before + 1


def test_someone_deactivated_elsewhere_loses_a_session_already_open_here(person):
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/login", json={"email": person, "password": PASSWORD}).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200
        sql("UPDATE shared_accounts SET is_active = false WHERE email = :e", e=person)
        shared_accounts._refreshed_at = float("-inf")
        client.get("/api/v1/auth/me")  # starts the refresh
        for _ in range(50):
            if client.get("/api/v1/auth/me").status_code == 403:
                break
            client.portal.call(asyncio.sleep, 0.05)
        else:
            pytest.fail("the session stayed open")


def test_sign_in_still_works_when_the_shared_database_is_down(person, monkeypatch):
    monkeypatch.setattr(settings, "shared_accounts_database_url", DOWN)
    assert run(user_service.authenticate(person, PASSWORD)).email == person


def test_a_change_that_cannot_be_shared_is_not_made_here_either(person, monkeypatch):
    before = local(person)
    monkeypatch.setattr(settings, "shared_accounts_database_url", DOWN)
    for change in (
        lambda: user_service.set_password(before.id, NEW_PASSWORD),
        lambda: user_service.set_active(before.id, False, tenant_id=DEFAULT_TENANT),
        lambda: user_service.create_user("late@shared.test", password=PASSWORD),
    ):
        with pytest.raises(SharedAccountsUnavailable):
            run(change())
    after = local(person)
    assert (after.password_hash, after.is_active) == (before.password_hash, True)
    assert local("late@shared.test") is None


def test_unavailable_is_reported_in_plain_words(person, monkeypatch):
    sql("UPDATE users SET role_override = 'admin' WHERE email = :e", e=person)
    sql("UPDATE shared_accounts SET role_override = 'admin' WHERE email = :e", e=person)
    with TestClient(app) as client:
        client.post("/api/v1/auth/login", json={"email": person, "password": PASSWORD})
        monkeypatch.setattr(settings, "shared_accounts_database_url", DOWN)
        res = client.post("/api/v1/auth/users", json={"email": "x@shared.test", "password": PASSWORD})
    assert res.status_code == 503
    assert "nothing was changed" in res.json()["detail"]


def test_an_address_used_on_another_pc_cannot_be_taken_here(person):
    forget_here(person)
    with pytest.raises(RegistrationError):
        run(user_service.create_user(person, password=NEW_PASSWORD, role_override="admin"))
    assert local(person) is None
    assert run(user_service.authenticate(person, PASSWORD)).role == "approver"


def test_a_company_and_its_administrator_work_on_another_pc_without_their_tickets(shared):
    tag = uuid.uuid4().hex[:6]
    email = f"boss-{tag}@shared.test"
    company = run(company_service.create(f"Shared {tag}", admin_email=email, admin_password=PASSWORD))
    with sync_engine.begin() as conn:
        drop_company_schema(conn, company["id"])
        conn.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": company["id"]})
    assert local(email) is None

    user = run(user_service.authenticate(email, PASSWORD))
    assert (user.tenant_id, user.role, user.must_change_password) == (company["id"], "admin", True)
    assert sql(f'SELECT count(*) AS n FROM "{schema_for(company["id"])}".tickets') == [{"n": 0}]

    run(company_service.set_active(company["id"], False))
    assert sql("SELECT is_active FROM shared_companies WHERE id = :i", i=company["id"]) == [{"is_active": False}]


def test_a_person_is_never_moved_to_another_company(person):
    sql("INSERT INTO shared_companies (id, name, slug) VALUES ('tenant_shared_x', 'Shared X', 'shared-x')")
    sql(
        "UPDATE shared_accounts SET company_id = 'tenant_shared_x', role_override = 'admin', password_hash = :h"
        " WHERE email = :e", e=person, h=hash_password(NEW_PASSWORD))
    user = run(user_service.authenticate(person, PASSWORD))
    assert (user.tenant_id, user.role) == (DEFAULT_TENANT, "approver")


def test_existing_accounts_are_shared_once_and_never_overwritten(shared, monkeypatch):
    email = f"old-{uuid.uuid4().hex[:6]}@shared.test"
    with monkeypatch.context() as m:
        m.setattr(settings, "shared_accounts_database_url", "")
        run(user_service.create_user(email, password=PASSWORD, email_verified=True))

    # Until it is shared, it works only here, and changing it is still allowed.
    run(user_service.set_role_override(local(email).id, "operator", tenant_id=DEFAULT_TENANT))
    assert any(email in line and "would be shared" in line for line in run(share_existing(dry_run=True)))
    assert sql("SELECT 1 FROM shared_accounts WHERE email = :e", e=email) == []

    assert any(email in line and line.endswith(": shared") for line in run(share_existing()))
    sql("UPDATE shared_accounts SET role_override = 'viewer' WHERE email = :e", e=email)
    assert any(email in line and "already shared" in line for line in run(share_existing()))
    assert sql("SELECT role_override FROM shared_accounts WHERE email = :e", e=email) == [{"role_override": "viewer"}]


def test_two_first_sign_ins_at_once_make_one_account(person):
    forget_here(person)

    async def both():
        return await asyncio.gather(*(user_service.authenticate(person, PASSWORD) for _ in range(2)))

    first, second = run(both())
    assert first.id == second.id


@pytest.mark.parametrize("url", ["mysql://u:p@host/db", "not an address", "postgresql://u:p@db.example.com/x?sslmode=disable"])
def test_a_wrong_or_unencrypted_address_is_refused(url):
    with pytest.raises(ValueError) as error:
        connect_options(url)
    assert "u:p" not in str(error.value)


def test_a_hosted_address_is_always_encrypted_and_checked():
    options = connect_options("postgresql+asyncpg://u:p@db.example.com/x?sslmode=require&channel_binding=require")
    assert options["dsn"] == "postgresql://u:p@db.example.com/x"
    assert options["ssl"].check_hostname
    assert connect_options("postgresql://u:p@db.example.com/x")["ssl"]
