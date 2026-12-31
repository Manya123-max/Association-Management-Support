import os
import json
import logging
import sys
from typing import Any
from pathlib import Path
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.db.session import SyncSessionLocal
from app.models.db_models import Project, Ticket, AgentRun, RunStep



logger = logging.getLogger("migrate_agent_runs")
logger.setLevel(logging.INFO)

def parse_iso_ts(ts_val: Any) -> datetime:
    """Parse numeric float timestamp or ISO string timestamp into UTC datetime."""
    if isinstance(ts_val, (int, float)):
        return datetime.fromtimestamp(ts_val, tz=timezone.utc)
    if isinstance(ts_val, str):
        try:
            return datetime.fromisoformat(ts_val.replace("Z", "+00:00"))
        except Exception:
            pass
    return datetime.now(timezone.utc)

def run_migration():
    """Migrates agent_runs.json into PostgreSQL agent_runs and run_steps tables idempotently."""
    base_dir = Path(__file__).resolve().parent.parent.parent
    json_path = base_dir / "data" / "agent_runs.json"
    dep_path = base_dir / "data" / "agent_runs.json.deprecated"

    if not json_path.exists():
        if dep_path.exists():
            logger.info(f"agent_runs.json already migrated and archived at {dep_path}.")
            return {"status": "already_migrated", "migrated_runs": 0}
        logger.warning(f"No agent_runs.json file found at {json_path}.")
        return {"status": "no_file", "migrated_runs": 0}

    with open(json_path, "r", encoding="utf-8") as f:
        runs_data = json.load(f)

    logger.info(f"Loaded {len(runs_data)} agent run objects from agent_runs.json.")

    migrated_count = 0
    steps_count = 0

    with SyncSessionLocal() as session:
        for run_obj in runs_data:
            run_id = str(run_obj.get("run_id") or run_obj.get("id"))
            ticket_id = str(run_obj.get("ticket_id") or "KAN-104")
            proj_key = (run_obj.get("project_id") or ticket_id.split("-")[0] or "KAN").replace("Project_", "").upper()
            summary = run_obj.get("summary")
            priority = run_obj.get("priority", "Medium")
            status = run_obj.get("status", "completed")
            tool_used = run_obj.get("tool_used")
            sf_id = run_obj.get("salesforce_id")
            sf_url = run_obj.get("salesforce_url")
            err = run_obj.get("error")
            started_at = parse_iso_ts(run_obj.get("started_at"))
            finished_at = parse_iso_ts(run_obj.get("finished_at")) if run_obj.get("finished_at") else None
            duration_ms = run_obj.get("duration_ms")

            # 1. Ensure placeholder Project exists
            proj_stmt = select(Project).where(Project.jira_project_key == proj_key)
            proj_res = session.execute(proj_stmt).scalar_one_or_none()
            if not proj_res:
                proj_res = Project(
                    id=f"proj_{proj_key}",
                    jira_project_key=proj_key,
                    jira_project_id=f"auto_{proj_key}",
                    name=f"Project {proj_key}",
                    enabled=True
                )
                session.add(proj_res)
                session.flush()

            # 2. Ensure placeholder Ticket exists
            t_stmt = select(Ticket).where(Ticket.id == ticket_id)
            t_res = session.execute(t_stmt).scalar_one_or_none()
            if not t_res:
                t_res = Ticket(
                    id=ticket_id,
                    jira_issue_id=f"auto_{ticket_id}",
                    jira_project_key=proj_key,
                    summary=summary or f"Migrated Ticket {ticket_id}",
                    status="In Progress",
                    priority=priority,
                    jira_created_at=started_at,
                    jira_updated_at=finished_at or started_at
                )
                session.add(t_res)
                session.flush()

            # 3. Upsert AgentRun
            run_insert = pg_insert(AgentRun).values(
                run_id=run_id,
                ticket_id=ticket_id,
                project_key=proj_key,
                summary=summary,
                priority=priority,
                status=status,
                tool_used=tool_used,
                salesforce_id=sf_id,
                salesforce_url=sf_url,
                error_message=err,
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=duration_ms
            ).on_conflict_do_nothing(index_elements=["run_id"])

            res_exec = session.execute(run_insert)
            if res_exec.rowcount > 0:
                migrated_count += 1

            # 4. Insert RunSteps
            steps_data = run_obj.get("steps", [])
            for step in steps_data:
                step_code = step.get("code") or "STEP"
                step_name = step.get("step") or step_code
                step_status = step.get("status") or "completed"
                step_detail = step.get("detail")
                step_ts = parse_iso_ts(step.get("timestamp"))

                step_rec = RunStep(
                    run_id=run_id,
                    step_code=step_code,
                    step_name=step_name,
                    status=step_status,
                    detail=step_detail,
                    executed_at=step_ts
                )
                session.add(step_rec)
                steps_count += 1

        session.commit()

    # Rename agent_runs.json to agent_runs.json.deprecated
    if json_path.exists():
        if dep_path.exists():
            os.remove(dep_path)
        os.rename(json_path, dep_path)
        logger.info(f"Renamed {json_path} -> {dep_path}")

    return {
        "status": "success",
        "migrated_runs": migrated_count,
        "migrated_steps": steps_count,
        "archived_path": str(dep_path)
    }

if __name__ == "__main__":
    from app.core.tenant_context import DEFAULT_TENANT, use_process_default

    use_process_default(DEFAULT_TENANT)
    res = run_migration()
    print("Migration Result:", res)
