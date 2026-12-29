"""
Deploy-time database migration runner (Alembic only).
Handles fresh databases, existing Alembic-managed databases, and legacy
create_all-initialized databases without running DDL at FastAPI app startup.
"""
import logging
import os
import time
from pathlib import Path
from typing import Optional

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.db.session import Base, SYNC_DATABASE_URL
import app.models.db_models  # noqa: F401  Ensure ORM metadata is registered

logger = logging.getLogger("nexusops.migrate")

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _make_alembic_config(database_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["database_url"] = database_url
    return cfg


def _has_alembic_revision(conn, inspector) -> bool:
    if not inspector.has_table("alembic_version"):
        return False
    row = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).first()
    return bool(row and row[0])


def _migrate_companies(engine, target_url: str) -> None:
    """Brings every company's own tables to the same revision as the shared schema."""
    from app.db.company_schema import schema_for
    from app.core.tenant_context import DEFAULT_TENANT

    with engine.connect() as conn:
        head = conn.execute(text("SELECT version_num FROM public.alembic_version")).scalar()
        schemas = [
            schema_for(row[0])
            for row in conn.execute(text("SELECT id FROM public.tenants WHERE id <> :d"), {"d": DEFAULT_TENANT})
        ]
        present = {r[0] for r in conn.execute(text("SELECT schema_name FROM information_schema.schemata"))}
        behind = [
            s for s in schemas
            if s in present and conn.execute(text(f'SELECT version_num FROM "{s}".alembic_version')).scalar() != head
        ]
    for schema in behind:
        cfg = _make_alembic_config(target_url)
        cfg.attributes["company_schema"] = schema
        command.upgrade(cfg, "head")
        logger.info(f"[Migrate] {schema} is up to date.")


def run_migrations(database_url: Optional[str] = None, wait_attempts: int = 5) -> None:
    """Wait for Postgres and apply all Alembic migrations safely."""
    target_url = database_url or os.environ.get("SYNC_DATABASE_URL") or SYNC_DATABASE_URL
    engine = create_engine(target_url, pool_pre_ping=True)

    last_error: Optional[Exception] = None
    try:
        for attempt in range(wait_attempts):
            try:
                with engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                logger.info(f"[Migrate] Database not ready yet (attempt {attempt + 1}/{wait_attempts}): {exc}")
                time.sleep(2)
        if last_error is not None:
            raise last_error

        cfg = _make_alembic_config(target_url)

        with engine.connect() as conn:
            inspector = inspect(conn)
            has_revision = _has_alembic_revision(conn, inspector)
            has_tenants = inspector.has_table("tenants")

        if not has_revision and has_tenants:
            # Legacy DB created before Alembic tracking was enforced:
            # ensure any newer ORM tables exist, stamp the pre-catch-up head,
            # then upgrade cleanly through the catch-up migration.
            logger.info("[Migrate] Detected legacy unstamped database; reconciling base tables before Alembic upgrade.")
            Base.metadata.create_all(bind=engine, checkfirst=True)
            command.stamp(cfg, "r4e5f6a7b8c9")

        command.upgrade(cfg, "head")
        logger.info("[Migrate] Alembic migrations applied to head.")
        _migrate_companies(engine, target_url)
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    run_migrations()
