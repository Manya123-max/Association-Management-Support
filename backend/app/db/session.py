import os
import sys
from typing import Any, AsyncGenerator, Dict
from dotenv import load_dotenv

# Ensure environment variables from workspace .env are loaded outside test runs
_IS_TEST_ENV = "pytest" in sys.modules or os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes")
if not _IS_TEST_ENV:
    load_dotenv(os.path.join(os.path.dirname(__file__), "../../../.env"))
    load_dotenv(os.path.join(os.path.dirname(__file__), "../../.env"))
    load_dotenv(".env")

from sqlalchemy import create_engine, event
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session, sessionmaker, declarative_base

POSTGRES_USER = os.getenv("POSTGRES_USER", "cms_user")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
POSTGRES_PORT = os.getenv("POSTGRES_PORT", "5434")
POSTGRES_DB = os.getenv("POSTGRES_DB", "cms_db")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    f"postgresql+asyncpg://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}"
)

SYNC_DATABASE_URL = os.getenv(
    "SYNC_DATABASE_URL",
    DATABASE_URL.replace("postgresql+asyncpg://", "postgresql+psycopg2://") if "postgresql+asyncpg://" in DATABASE_URL else f"postgresql+psycopg2://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}"
)

# A hosted Postgres (Neon, Supabase, RDS) requires TLS. psycopg2 reads ?sslmode=
# straight from the URL, but asyncpg rejects it and wants the setting as a connect
# argument, so the parameter is lifted out of the async URL here.
_ASYNC_URL = DATABASE_URL
_async_connect_args: dict = {}
_sslmode = None
if "sslmode=" in _ASYNC_URL:
    _parts = urlsplit(_ASYNC_URL)
    _kept = []
    for _key, _value in parse_qsl(_parts.query, keep_blank_values=True):
        if _key == "sslmode":
            _sslmode = _value
        else:
            _kept.append((_key, _value))
    _ASYNC_URL = urlunsplit(_parts._replace(query=urlencode(_kept)))

if _sslmode in {"require", "verify-ca", "verify-full"} or os.getenv(
    "DATABASE_SSL", ""
).strip().lower() in {"1", "true", "require"}:
    _async_connect_args["ssl"] = True

# PgBouncer in transaction mode hands the same backend connection to different
# clients, so asyncpg's per-connection prepared statements collide and raise
# 'prepared statement "__asyncpg_stmt_1__" already exists'. Neon's -pooler host and
# Supabase's pgbouncer host both do this. Turning the statement cache off avoids it
# at a small cost in planning time; it is not needed on a direct connection.
_POOLER_MARKERS = ("-pooler.", "pgbouncer")
if any(m in _ASYNC_URL for m in _POOLER_MARKERS) or os.getenv(
    "DATABASE_PGBOUNCER", ""
).strip().lower() in {"1", "true"}:
    _async_connect_args["statement_cache_size"] = 0

engine_kwargs: Dict[str, Any] = {"echo": False, "future": True}
if not DATABASE_URL.startswith("sqlite"):
    if _IS_TEST_ENV:
        from sqlalchemy.pool import NullPool
        engine_kwargs["poolclass"] = NullPool
    else:
        # Several people sharing one hosted Postgres can exhaust a free-tier connection
        # cap, so the pool is tunable per machine. pool_pre_ping discards connections the
        # remote end has already dropped, which a local socket never needed.
        engine_kwargs.update({
            "pool_size": int(os.getenv("DB_POOL_SIZE", "10")),
            "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "20")),
            "pool_pre_ping": True,
        })
if _async_connect_args:
    engine_kwargs["connect_args"] = _async_connect_args

async_engine = create_async_engine(
    _ASYNC_URL,
    **engine_kwargs
)

sync_engine = create_engine(
    SYNC_DATABASE_URL,
    echo=False,
    future=True
)

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)

SyncSessionLocal = sessionmaker(
    bind=sync_engine,
    autocommit=False,
    autoflush=False
)

Base = declarative_base()


@event.listens_for(Session, "after_begin")
def _use_company_tables(session: Session, _transaction: Any, connection: Any) -> None:
    """Every transaction works on the current company's tables, and none starts without a company."""
    from app.core.tenant_context import DEFAULT_TENANT, SYSTEM, current_scope

    scope = current_scope()
    if scope in (DEFAULT_TENANT, SYSTEM) or connection.dialect.name != "postgresql":
        return
    from app.db.company_schema import set_search_path

    set_search_path(connection, scope)


@event.listens_for(Session, "before_flush")
def _refuse_other_companies_rows(session: Session, _context: Any, _instances: Any) -> None:
    from app.core.tenant_context import DEFAULT_TENANT, SYSTEM, current_scope

    scope = current_scope()
    if scope in (DEFAULT_TENANT, SYSTEM):
        return
    for row in list(session.new) + list(session.dirty):
        owner = getattr(row, "tenant_id", None)
        if owner is not None and owner != scope:
            raise PermissionError(f"Refused to save a {type(row).__name__} of another company.")

async def get_async_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency for yielding async DB session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
