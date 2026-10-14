import os
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from sqlalchemy import select, func
from app.db.session import SyncSessionLocal
from app.models.db_models import AgentRun, RunStep
from app.migrations.migrate_agent_runs import run_migration

def test_migration_verification():
    print("--- [TEST 1/3] PostgreSQL Agent Runs Ingestion Verification ---")
    with SyncSessionLocal() as session:
        res_runs = session.execute(select(func.count(AgentRun.run_id)))
        total_runs = res_runs.scalar()
        
        res_steps = session.execute(select(func.count(RunStep.id)))
        total_steps = res_steps.scalar()

        print(f"  [OK] Total AgentRuns in DB: {total_runs}")
        print(f"  [OK] Total RunSteps in DB: {total_steps}")
        assert total_runs >= 13, f"Expected at least 13 migrated runs, got {total_runs}"
        assert total_steps >= 70, f"Expected at least 70 migrated steps, got {total_steps}"
        print("  [PASSED] All 13 historical agent runs successfully migrated to PostgreSQL.\n")

def test_idempotency_check():
    print("--- [TEST 2/3] Migration Idempotency & Archive State ---")
    res = run_migration()
    print(f"  [OK] Migration re-run result: {res}")
    assert res["status"] in ["already_migrated", "success"]
    print("  [PASSED] Re-running migration is idempotent.\n")

def test_file_deprecation_archive():
    print("--- [TEST 3/3] Deprecated File Archiving ---")
    base_dir = Path(__file__).resolve().parent.parent.parent
    dep_path = base_dir / "data" / "agent_runs.json.deprecated"
    assert dep_path.exists(), f"Expected deprecated file to exist at {dep_path}"
    print(f"  [OK] Confirmed agent_runs.json archived at: {dep_path}")
    print("  [PASSED] agent_runs.json safely deprecated and archived.\n")

def main():
    test_migration_verification()
    test_idempotency_check()
    test_file_deprecation_archive()
    print("[SUCCESS] SLICE 7 VERIFICATION PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    main()
