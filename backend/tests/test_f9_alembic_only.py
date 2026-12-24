"""
Failing-first tests for F9: Alembic-only schema management, clean `alembic check`,
safe upgrade on fresh and legacy databases, and deploy migration step.
"""
import subprocess
import uuid
from pathlib import Path
from sqlalchemy import create_engine, inspect, text


BACKEND_DIR = Path(__file__).resolve().parent.parent


def test_f9_main_has_no_create_all_or_startup_alter_tables():
    main_src = (BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8")
    assert "create_all" not in main_src, "F9: main.py must not call Base.metadata.create_all"
    assert "ALTER TABLE" not in main_src, "F9: main.py must not run startup ALTER TABLE statements"
    assert "__table__.create" not in main_src, "F9: main.py must not call __table__.create"


def test_f9_alembic_check_clean_and_fresh_upgrade_safe():
    from app.db.session import SYNC_DATABASE_URL
    from app.db.migrate import run_migrations

    # 1. Existing database upgrades to head and `alembic check` is clean
    run_migrations()
    chk = subprocess.run(
        ["alembic", "check"],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
    )
    assert chk.returncode == 0, f"F9: alembic check failed:\n{chk.stdout}\n{chk.stderr}"

    # 2. Fresh database upgrades cleanly via run_migrations() and `alembic check` is clean
    base_url, _, db_name = SYNC_DATABASE_URL.rpartition("/")
    fresh_db = f"audit_f9_fresh_{uuid.uuid4().hex[:6]}"
    legacy_db = f"audit_f9_legacy_{uuid.uuid4().hex[:6]}"
    admin_engine = create_engine(f"{base_url}/{db_name}", isolation_level="AUTOCOMMIT")

    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{fresh_db}"'))
            conn.execute(text(f'CREATE DATABASE "{legacy_db}"'))

        fresh_url = f"{base_url}/{fresh_db}"
        run_migrations(database_url=fresh_url)
        with create_engine(fresh_url).connect() as conn:
            assert inspect(conn).has_table("alembic_version")
            assert inspect(conn).has_table("tenants")
            assert inspect(conn).has_table("tickets")

        # 3. Legacy database created via create_all (without alembic_version) upgrades safely
        legacy_url = f"{base_url}/{legacy_db}"
        from app.db.session import Base
        import app.models.db_models  # noqa: F401
        legacy_engine = create_engine(legacy_url)
        Base.metadata.create_all(bind=legacy_engine)
        legacy_engine.dispose()

        run_migrations(database_url=legacy_url)
        with create_engine(legacy_url).connect() as conn:
            assert inspect(conn).has_table("alembic_version")
            cols = {c["name"] for c in inspect(conn).get_columns("tickets")}
            assert "is_deleted" in cols
    finally:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname IN (:f, :l) AND pid <> pg_backend_pid()"
                ),
                {"f": fresh_db, "l": legacy_db},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{fresh_db}"'))
            conn.execute(text(f'DROP DATABASE IF EXISTS "{legacy_db}"'))
        admin_engine.dispose()
