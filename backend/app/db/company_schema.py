"""
Database storage for each company.

The first company's tables are in the `public` schema. Every other company has its own schema with a
full set of the same tables, so ids such as KAN-104 can exist in both and a query can only reach the
current company's rows. The tables listed in SHARED_TABLES exist once and name their company in a column.

Future migrations run once for `public` and once per company (see app/db/migrate.py). A migration that
changes a shared table must skip that part when `is_company_migration()` is true.
"""
import logging
import threading
from typing import List, Set

from sqlalchemy import Table, text
from sqlalchemy.engine import Connection

from app.core.tenant_context import DEFAULT_TENANT, check_tenant_id

logger = logging.getLogger("nexusops.company_schema")

SHARED_TABLES = {
    "tenants",
    "users",
    "user_identities",
    "platform_connections",
    "platform_oauth_grants",
    "github_installations",
    "email_outbox",
}

_verified: Set[str] = set()
_lock = threading.Lock()


class CompanyStorageError(RuntimeError):
    """A company's tables are missing or out of date, so its data must not be read or written."""


def schema_for(tenant_id: str) -> str:
    check_tenant_id(tenant_id)
    if tenant_id == DEFAULT_TENANT:
        return "public"
    return "co_" + tenant_id[len("tenant_"):]


def company_tables() -> List[Table]:
    import app.models.db_models  # noqa: F401  Registers every table
    from app.db.session import Base

    return [t for t in Base.metadata.sorted_tables if t.name not in SHARED_TABLES]


def set_search_path(connection: Connection, tenant_id: str) -> None:
    """Points this transaction at one company's tables. Postgres undoes it when the transaction ends."""
    schema = schema_for(tenant_id)
    if schema not in _verified:
        _verify(connection, schema)
    connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}", public')


def _verify(connection: Connection, schema: str) -> None:
    """
    Checks that the company has every table and column.

    A missing table would otherwise be found in `public`, which holds the first company's data.
    """
    rows = connection.execute(
        text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = :s"), {"s": schema}
    )
    present = {(r[0], r[1]) for r in rows}
    missing = sorted(
        f"{table.name}.{column.name}"
        for table in company_tables()
        for column in table.columns
        if (table.name, column.name) not in present
    )
    if missing:
        raise CompanyStorageError(f"Storage for {schema} is missing or needs migrating: {', '.join(missing[:5])}")
    with _lock:
        _verified.add(schema)


def create_company_schema(connection: Connection, tenant_id: str) -> None:
    """Creates a company's empty tables inside the caller's transaction."""
    schema = schema_for(tenant_id)
    if schema == "public":
        raise ValueError("The first company already has its tables.")
    connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    connection.exec_driver_sql(f'SET LOCAL search_path TO "{schema}", public')
    for table in company_tables():
        # Not checkfirst: that would see the first company's table through the search path.
        table.create(connection, checkfirst=False)
    connection.exec_driver_sql(
        f'CREATE TABLE "{schema}".alembic_version AS SELECT version_num FROM public.alembic_version'
    )
    connection.exec_driver_sql("SET LOCAL search_path TO DEFAULT")


def drop_company_schema(connection: Connection, tenant_id: str) -> None:
    schema = schema_for(tenant_id)
    if schema == "public":
        raise ValueError("The first company's tables cannot be dropped.")
    connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    with _lock:
        _verified.discard(schema)


def is_company_migration() -> bool:
    """True while a migration is running for one company rather than for the shared schema."""
    from alembic import context

    return bool(context.config.attributes.get("company_schema"))
