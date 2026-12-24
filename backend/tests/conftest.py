"""
Tests run against their own throwaway Postgres database, never the application's.

It is created on the local Postgres from docker compose (or the server in TEST_DATABASE_URL, a
postgresql:// address) and dropped at the end. DATABASE_URL is deliberately ignored: it may point
at the database the whole team shares.
"""
import os
import sys

import pytest
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url

backend_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

load_dotenv(os.path.join(backend_path, "..", ".env"))
load_dotenv(os.path.join(backend_path, ".env"))

_server = make_url(os.environ["TEST_DATABASE_URL"]) if os.getenv("TEST_DATABASE_URL") else URL.create(
    "postgresql",
    username=os.getenv("POSTGRES_USER", "cms_user"),
    password=os.getenv("POSTGRES_PASSWORD"),
    host=os.getenv("POSTGRES_HOST", "127.0.0.1"),  # "localhost" can try IPv6 first, slowly
    port=int(os.getenv("POSTGRES_PORT", "5434")),
    database=os.getenv("POSTGRES_DB", "cms_db"),
)
# One per process, so several test runs can go at once.
TEST_DB = f"cms_pytest_{os.getpid()}"


def _admin(sql: str) -> None:
    engine = create_engine(_server.set(drivername="postgresql+psycopg2"), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            conn.execute(text(sql))
    finally:
        engine.dispose()


def _url(driver: str) -> str:
    return _server.set(drivername=driver, database=TEST_DB).render_as_string(hide_password=False)


# Before anything imports app.db.session, which reads these once.
os.environ["DATABASE_URL"] = _url("postgresql+asyncpg")
os.environ["SYNC_DATABASE_URL"] = _url("postgresql+psycopg2")

# Production code sets the tenant at each entry point. Tests that call services directly act as
# the default tenant unless they choose another one.
from app.core.tenant_context import DEFAULT_TENANT_ID, bind_tenant  # noqa: E402

bind_tenant(DEFAULT_TENANT_ID)


def pytest_sessionstart(session):
    try:
        _admin(f'CREATE DATABASE "{TEST_DB}"')
    except Exception as e:
        pytest.exit(f"The tests need Postgres. Start it with: docker compose up -d cms-db\n{e}", returncode=3)
    from app.db.session import Base, SyncSessionLocal, sync_engine
    from app.models.db_models import Tenant
    Base.metadata.create_all(sync_engine)
    with SyncSessionLocal() as db:
        db.add(Tenant(id=DEFAULT_TENANT_ID, name="Default", slug="default", is_active=True))
        db.commit()


def pytest_sessionfinish(session, exitstatus):
    from app.db.session import sync_engine
    sync_engine.dispose()
    _admin(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
