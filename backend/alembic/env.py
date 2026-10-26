from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db.session import Base, SYNC_DATABASE_URL
import app.models.db_models # Load models

config.set_main_option("sqlalchemy.url", SYNC_DATABASE_URL)
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


import os
import logging
from sqlalchemy import text

logger = logging.getLogger("alembic.env")

# 64-bit integer constant for PostgreSQL advisory locking during migration runs.
# Prevents concurrent migration runners from applying DDL simultaneously.
MIGRATION_ADVISORY_LOCK_ID = int(os.getenv("CMS_MIGRATION_LOCK_ID", "84729103"))


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.
    Uses PostgreSQL session-level advisory locking to prevent concurrent migration runs.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        is_postgres = connection.dialect.name == "postgresql"
        lock_acquired = False

        if is_postgres:
            logger.info("Acquiring PostgreSQL migration advisory lock (%s)...", MIGRATION_ADVISORY_LOCK_ID)
            connection.execute(text(f"SELECT pg_advisory_lock({MIGRATION_ADVISORY_LOCK_ID})"))
            connection.commit()
            lock_acquired = True
            logger.info("Acquired PostgreSQL migration advisory lock (%s).", MIGRATION_ADVISORY_LOCK_ID)

        try:
            context.configure(
                connection=connection, target_metadata=target_metadata
            )

            with context.begin_transaction():
                context.run_migrations()
        finally:
            if is_postgres and lock_acquired:
                try:
                    if connection.in_transaction():
                        connection.rollback()
                    connection.execute(text(f"SELECT pg_advisory_unlock({MIGRATION_ADVISORY_LOCK_ID})"))
                    connection.commit()
                    logger.info("Released PostgreSQL migration advisory lock (%s).", MIGRATION_ADVISORY_LOCK_ID)
                except Exception as unlock_err:
                    logger.warning("Failed to release migration advisory lock explicitly: %s", unlock_err)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
