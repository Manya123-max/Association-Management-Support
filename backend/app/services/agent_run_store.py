"""
Persistent & in-memory store for live agent run history.
Records are appended on every agent execution, saved to disk,
and retained across server reloads.
"""
import os
import json
import time
import uuid
import logging
from typing import Dict, Any, List, Optional
from sqlalchemy import select, update, delete, desc
from app.db.session import SyncSessionLocal
from app.models.db_models import AgentRun, RunStep, Ticket, Project, utc_now

logger = logging.getLogger(__name__)

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
DATA_FILE = os.path.join(DATA_DIR, "agent_runs.json")
OLD_DATA_FILE = os.path.join(os.path.dirname(__file__), "agent_runs.json")
MAX_RUNS = 200

# In-memory list — newest runs first
_runs: List[Dict[str, Any]] = []
_pending_plans: Dict[str, Dict[str, Any]] = {}

TEST_TICKET_PREFIXES = ("TEST-", "DEMO-", "MOCK-", "PARENT-")


def is_test_or_obsolete_ticket(ticket_id: Optional[str]) -> bool:
    """Returns True if the ticket is a synthetic test mock or dummy artifact."""
    if not ticket_id:
        return False
    t = str(ticket_id).strip().upper()
    return any(t.startswith(p) for p in TEST_TICKET_PREFIXES)


def _load_from_disk():
    global _runs, _pending_plans
    os.makedirs(DATA_DIR, exist_ok=True)
    
    # Auto-migrate old file if new location doesn't exist yet
    if not os.path.exists(DATA_FILE) and os.path.exists(OLD_DATA_FILE):
        try:
            import shutil
            shutil.copy2(OLD_DATA_FILE, DATA_FILE)
            logger.info(f"Migrated legacy agent_runs.json to {DATA_FILE}")
        except Exception as e:
            logger.warning(f"Could not migrate legacy agent runs: {e}")

    target_file = DATA_FILE if os.path.exists(DATA_FILE) else OLD_DATA_FILE
    if os.path.exists(target_file):
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    # Purge test artifacts and deduplicate runs by ticket_id (preserving newest)
                    cleaned_runs = []
                    seen_tickets = set()
                    for r in loaded:
                        if not isinstance(r, dict):
                            continue
                        tid = (r.get("ticket_id") or "").strip().upper()
                        if is_test_or_obsolete_ticket(tid):
                            continue
                        if tid:
                            if tid in seen_tickets:
                                continue
                            seen_tickets.add(tid)
                        cleaned_runs.append(r)

                    _runs = cleaned_runs
                    logger.info(f"Loaded {len(_runs)} authoritative agent runs from {target_file}")
                    
                    # Reconstruct pending plans from persisted runs
                    for r in _runs:
                        if r.get("status") in ["awaiting_approval", "PENDING_APPROVAL"] and r.get("ticket_id"):
                            _pending_plans[r["ticket_id"].upper()] = r.get("pending_plan") or {
                                "issue_key": r["ticket_id"].upper(),
                                "plan_id": r.get("plan_id") or r.get("run_id"),
                                "status": "PENDING_APPROVAL",
                                "proposed_plan": r.get("proposed_plan", []),
                                "classification": r.get("classification", {}),
                                "raw_ticket": r.get("raw_ticket") or {"key": r["ticket_id"].upper(), "summary": r.get("summary")}
                            }
        except Exception as e:
            logger.warning(f"Could not load agent runs from disk ({e}). Starting with empty in-memory runs.")
            _runs = []


def _save_to_disk():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp_file = f"{DATA_FILE}.tmp.{os.getpid()}"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(_runs, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_file, DATA_FILE)
    except Exception as e:
        logger.warning(f"Could not persist agent runs to disk: {e}")
        if os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except Exception:
                pass


# Initialize from disk on import
_load_from_disk()


def start_run(ticket_id: str, summary: str, priority: str) -> str:
    """Create a new run record and return its run_id, superseding older runs for this ticket."""
    global _runs
    now = time.time()
    clean_ticket = ticket_id.strip().upper() if ticket_id else ""
    run_id = str(uuid.uuid4())[:8].upper()
    new_run = {
        "run_id": run_id,
        "ticket_id": ticket_id,
        "summary": summary,
        "priority": priority,
        "status": "running",
        "current_step": 0,
        "steps": [
            {"step": "Collecting Jira Ticket",          "code": "COLLECT_TICKET",       "status": "running",   "detail": f"Captured issue {ticket_id}: {summary[:30]}...", "timestamp": now},
            {"step": "Understanding Ticket Context",   "code": "UNDERSTAND_CONTEXT",   "status": "pending",   "detail": "Resolving project context & extracting metadata", "timestamp": None},
            {"step": "AI Reasoning & Tier Scoring",     "code": "AI_REASONING",         "status": "pending",   "detail": "Evaluating security risk & policy rules",        "timestamp": None},
            {"step": "Making Resolution Plan",          "code": "MAKE_PLAN",            "status": "pending",   "detail": "Generating resolution plan DAG & KB check",      "timestamp": None},
            {"step": "Connecting to Salesforce Org",    "code": "CONNECT_SALESFORCE",   "status": "pending",   "detail": "Authenticating with target project org...",       "timestamp": None},
            {"step": "Performing Solution Steps",       "code": "PERFORM_SOLUTION",      "status": "pending",   "detail": "Specialist Agent executing mutations...",         "timestamp": None},
            {"step": "Verifying Solution & Org Changes","code": "VERIFY_SOLUTION",      "status": "pending",   "detail": "Querying Salesforce API for verification...",     "timestamp": None},
            {"step": "Process Completed & Output Result","code": "OUTPUT_RESULT",       "status": "pending",   "detail": "Syncing Chatter note & Jira resolution...",       "timestamp": None},
        ],
        "tool_used": None,
        "salesforce_id": None,
        "salesforce_url": None,
        "error": None,
        "started_at": now,
        "finished_at": None,
        "duration_ms": None,
    }

    # Deduplicate: remove any previous run for this ticket so only one current authoritative run exists
    if clean_ticket:
        _runs = [r for r in _runs if (r.get("ticket_id") or "").strip().upper() != clean_ticket]

    _runs.insert(0, new_run)
    while len(_runs) > MAX_RUNS:
        _runs.pop()
    _save_to_disk()

    # Authoritative persistence in PostgreSQL database
    try:
        with SyncSessionLocal() as session:
            if clean_ticket:
                t_stmt = select(Ticket).where(Ticket.id == clean_ticket)
                t_rec = session.execute(t_stmt).scalar_one_or_none()
                pk = clean_ticket.split("-")[0] if "-" in clean_ticket else ""
                if not t_rec and pk:
                    p_stmt = select(Project).where(Project.jira_project_key == pk)
                    p_rec = session.execute(p_stmt).scalar_one_or_none()
                    if not p_rec:
                        session.add(Project(
                            id=f"proj_{pk}",
                            jira_project_key=pk,
                            jira_project_id="10000",
                            name=f"Project {pk}",
                            enabled=True
                        ))
                        session.flush()
                    session.add(Ticket(
                        id=clean_ticket,
                        jira_issue_id=clean_ticket,
                        jira_project_key=pk,
                        summary=summary or f"Ticket {clean_ticket}",
                        status="In Progress",
                        jira_created_at=utc_now(),
                        jira_updated_at=utc_now()
                    ))
                    session.flush()

                # Clean up previous runs for this ticket to maintain single authoritative run
                old_runs = session.execute(select(AgentRun).where(AgentRun.ticket_id == clean_ticket)).scalars().all()
                for orun in old_runs:
                    session.delete(orun)
                session.flush()

            pk = clean_ticket.split("-")[0] if "-" in clean_ticket else (clean_ticket or "SYSTEM")
            run_rec = AgentRun(
                run_id=run_id,
                ticket_id=clean_ticket or run_id,
                project_key=pk,
                summary=summary,
                priority=priority,
                status="running",
                started_at=utc_now()
            )
            session.add(run_rec)
            session.flush()

            for s in new_run["steps"]:
                session.add(RunStep(
                    run_id=run_id,
                    step_code=s["code"],
                    step_name=s["step"],
                    status=s["status"],
                    detail=s.get("detail"),
                    executed_at=utc_now()
                ))
            session.commit()
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB start_run notice: {db_err}")

    return run_id


def update_step(run_id: str, step_index: int, status: str, detail: str = ""):
    """Update a single step's status inside a run, marking previous steps completed."""
    run = _find(run_id)
    if run and step_index < len(run["steps"]):
        now = time.time()
        run["current_step"] = step_index
        # Mark all prior steps as completed if they were running/pending
        for i in range(step_index):
            if run["steps"][i]["status"] in ("running", "pending"):
                run["steps"][i]["status"] = "completed"
                if not run["steps"][i].get("timestamp"):
                    run["steps"][i]["timestamp"] = now

        run["steps"][step_index]["status"] = status
        run["steps"][step_index]["timestamp"] = now
        if detail:
            run["steps"][step_index]["detail"] = detail
        _save_to_disk()

        try:
            with SyncSessionLocal() as session:
                target_code = run["steps"][step_index].get("code")
                prior_codes = {run["steps"][i].get("code") for i in range(step_index) if run["steps"][i].get("code")}
                steps = session.execute(
                    select(RunStep).where(RunStep.run_id == run_id)
                ).scalars().all()
                for s in steps:
                    if target_code and s.step_code == target_code:
                        s.status = status
                        if detail:
                            s.detail = detail
                        s.executed_at = utc_now()
                    elif s.step_code in prior_codes:
                        if s.status in ("running", "pending"):
                            s.status = "completed"
                session.commit()
        except Exception as db_err:
            logger.debug(f"[AgentRunStore] DB update_step notice: {db_err}")


def complete_run(run_id: str, tool_used: str, salesforce_id: Optional[str],
                 salesforce_url: Optional[str]):
    """Mark a run as completed successfully."""
    run = _find(run_id)
    if run:
        now = time.time()
        run["status"] = "completed"
        run["tool_used"] = tool_used
        run["salesforce_id"] = salesforce_id
        run["salesforce_url"] = salesforce_url
        run["finished_at"] = now
        run["duration_ms"] = int((now - run["started_at"]) * 1000)
        for s in run["steps"]:
            if s["status"] in ("running", "pending"):
                s["status"] = "completed"
            if not s.get("timestamp"):
                s["timestamp"] = now
        _save_to_disk()

        try:
            with SyncSessionLocal() as session:
                upd_stmt = (
                    update(AgentRun)
                    .where(AgentRun.run_id == run_id)
                    .values(
                        status="completed",
                        tool_used=tool_used,
                        salesforce_id=salesforce_id,
                        salesforce_url=salesforce_url,
                        finished_at=utc_now(),
                        duration_ms=int((now - run["started_at"]) * 1000)
                    )
                )
                session.execute(upd_stmt)
                session.execute(
                    update(RunStep)
                    .where(RunStep.run_id == run_id)
                    .where(RunStep.status.in_(["running", "pending"]))
                    .values(status="completed", executed_at=utc_now())
                )
                session.commit()
        except Exception as db_err:
            logger.debug(f"[AgentRunStore] DB complete_run notice: {db_err}")


def approval_run(run_id: str, effort: str, risk: str):
    """Mark a run as paused awaiting human approval."""
    run = _find(run_id)
    if run:
        now = time.time()
        run["status"] = "awaiting_approval"
        run["tool_used"] = f"PAUSED — Effort: {effort}, Risk: {risk}"
        run["finished_at"] = now
        run["duration_ms"] = int((now - run["started_at"]) * 1000)
        for s in run["steps"]:
            if s["status"] == "running":
                s["status"] = "paused"
                s["detail"] = f"Human approval required (Effort: {effort}, Risk: {risk})"
            elif s["status"] == "pending":
                s["status"] = "blocked"
            if not s.get("timestamp"):
                s["timestamp"] = now
        _save_to_disk()

        try:
            with SyncSessionLocal() as session:
                session.execute(
                    update(AgentRun)
                    .where(AgentRun.run_id == run_id)
                    .values(
                        status="awaiting_approval",
                        tool_used=f"PAUSED — Effort: {effort}, Risk: {risk}",
                        finished_at=utc_now(),
                        duration_ms=int((now - run["started_at"]) * 1000) if run.get("started_at") else None
                    )
                )
                steps = session.execute(select(RunStep).where(RunStep.run_id == run_id)).scalars().all()
                for s in steps:
                    if s.status == "running":
                        s.status = "paused"
                        s.detail = f"Human approval required (Effort: {effort}, Risk: {risk})"
                    elif s.status == "pending":
                        s.status = "blocked"
                session.commit()
        except Exception as db_err:
            logger.debug(f"[AgentRunStore] DB approval_run notice: {db_err}")


def update_run_for_approval(ticket_id: str, status: str = "running", detail: str = "Manager approval granted, executing Salesforce operation...") -> Optional[str]:
    """Find the awaiting_approval run for this ticket and update it to running."""
    now = time.time()
    clean_ticket = ticket_id.strip().upper()
    for r in _runs:
        if r.get("ticket_id", "").upper() == clean_ticket:
            r["status"] = status
            if len(r.get("steps", [])) >= 3:
                r["steps"][1]["status"] = "completed"
                r["steps"][1]["detail"] = "Manager approval granted"
                r["steps"][1]["timestamp"] = now
                r["steps"][2]["status"] = "running"
                r["steps"][2]["detail"] = detail
                r["steps"][2]["timestamp"] = now
            _save_to_disk()

            try:
                with SyncSessionLocal() as session:
                    session.execute(
                        update(AgentRun)
                        .where(AgentRun.ticket_id == clean_ticket)
                        .values(status=status)
                    )
                    session.commit()
            except Exception as db_err:
                logger.debug(f"[AgentRunStore] DB update_run_for_approval notice: {db_err}")

            return r.get("run_id")
    return None


def complete_approved_run(
    ticket_id: str,
    tool_used: str,
    salesforce_id: Optional[str],
    salesforce_url: Optional[str]
) -> Optional[Dict[str, Any]]:
    """Mark the approved run for this ticket as completed with Salesforce details."""
    now = time.time()
    clean_ticket = ticket_id.strip().upper()
    for r in _runs:
        if r.get("ticket_id", "").upper() == clean_ticket:
            r["status"] = "completed"
            r["tool_used"] = tool_used
            r["salesforce_id"] = salesforce_id
            r["salesforce_url"] = salesforce_url
            r["finished_at"] = now
            if r.get("started_at"):
                r["duration_ms"] = int((now - r["started_at"]) * 1000)
            for s in r.get("steps", []):
                s["status"] = "completed"
                if not s.get("timestamp"):
                    s["timestamp"] = now
            if len(r.get("steps", [])) >= 4:
                r["steps"][1]["status"] = "completed"
                r["steps"][1]["detail"] = "Manager authorization granted"
                r["steps"][2]["status"] = "completed"
                r["steps"][2]["detail"] = f"Salesforce ID: {salesforce_id or 'Success'}"
                r["steps"][3]["status"] = "completed"
                r["steps"][3]["detail"] = "Jira comment posted & status resolved"
            _save_to_disk()

            try:
                with SyncSessionLocal() as session:
                    run_rec = session.execute(
                        select(AgentRun).where(AgentRun.ticket_id == clean_ticket).order_by(desc(AgentRun.started_at))
                    ).scalars().first()
                    if run_rec:
                        run_rec.status = "completed"
                        run_rec.tool_used = tool_used
                        run_rec.salesforce_id = salesforce_id
                        run_rec.salesforce_url = salesforce_url
                        run_rec.finished_at = utc_now()
                        if run_rec.started_at:
                            run_rec.duration_ms = int((now - run_rec.started_at.timestamp()) * 1000)
                        session.execute(
                            update(RunStep)
                            .where(RunStep.run_id == run_rec.run_id)
                            .values(status="completed", executed_at=utc_now())
                        )
                        session.commit()
            except Exception as db_err:
                logger.debug(f"[AgentRunStore] DB complete_approved_run notice: {db_err}")

            return r
    return None


def fail_run(run_id: str, error: str):
    """Mark a run as failed."""
    run = _find(run_id)
    if run:
        now = time.time()
        run["status"] = "error"
        run["error"] = error
        run["finished_at"] = now
        run["duration_ms"] = int((now - run["started_at"]) * 1000)
        for s in run["steps"]:
            if s["status"] == "running":
                s["status"] = "error"
                s["detail"] = error
            if not s.get("timestamp"):
                s["timestamp"] = now
        _save_to_disk()

        try:
            with SyncSessionLocal() as session:
                session.execute(
                    update(AgentRun)
                    .where(AgentRun.run_id == run_id)
                    .values(
                        status="error",
                        error_message=error,
                        finished_at=utc_now(),
                        duration_ms=int((now - run["started_at"]) * 1000) if run.get("started_at") else None
                    )
                )
                session.execute(
                    update(RunStep)
                    .where(RunStep.run_id == run_id)
                    .where(RunStep.status == "running")
                    .values(status="error", detail=error, executed_at=utc_now())
                )
                session.commit()
        except Exception as db_err:
            logger.debug(f"[AgentRunStore] DB fail_run notice: {db_err}")


def get_all_runs(deduplicate_by_ticket: bool = True) -> List[Dict[str, Any]]:
    # 1. Query authoritative PostgreSQL database first
    try:
        with SyncSessionLocal() as session:
            stmt = select(AgentRun).order_by(desc(AgentRun.started_at)).limit(MAX_RUNS)
            db_runs = session.execute(stmt).scalars().all()
            if db_runs:
                result = []
                seen_tids = set()
                for dr in db_runs:
                    tid = (dr.ticket_id or "").strip().upper()
                    if is_test_or_obsolete_ticket(tid):
                        continue
                    if deduplicate_by_ticket and tid:
                        if tid in seen_tids:
                            continue
                        seen_tids.add(tid)
                    
                    steps_stmt = select(RunStep).where(RunStep.run_id == dr.run_id).order_by(RunStep.executed_at)
                    db_steps = session.execute(steps_stmt).scalars().all()
                    step_list = [
                        {
                            "step": ds.step_name,
                            "code": ds.step_code,
                            "status": ds.status,
                            "detail": ds.detail,
                            "timestamp": ds.executed_at.timestamp() if ds.executed_at else None
                        }
                        for ds in db_steps
                    ]
                    result.append({
                        "run_id": dr.run_id,
                        "ticket_id": dr.ticket_id,
                        "summary": dr.summary,
                        "priority": dr.priority,
                        "status": dr.status,
                        "tool_used": dr.tool_used,
                        "salesforce_id": dr.salesforce_id,
                        "salesforce_url": dr.salesforce_url,
                        "error": dr.error_message,
                        "started_at": dr.started_at.timestamp() if dr.started_at else None,
                        "finished_at": dr.finished_at.timestamp() if dr.finished_at else None,
                        "duration_ms": dr.duration_ms,
                        "steps": step_list
                    })
                if result:
                    return result
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB get_all_runs notice: {db_err}")

    # 2. Memory / disk fallback
    _load_from_disk()
    if not deduplicate_by_ticket:
        return [r for r in _runs if not is_test_or_obsolete_ticket(r.get("ticket_id"))]

    seen_tickets = set()
    deduped = []
    for r in _runs:
        tid = (r.get("ticket_id") or "").strip().upper()
        if is_test_or_obsolete_ticket(tid):
            continue
        if tid:
            if tid in seen_tickets:
                continue
            seen_tickets.add(tid)
        deduped.append(r)
    return deduped


def get_run(run_id: str) -> Optional[Dict[str, Any]]:
    run = _find(run_id)
    if not run:
        _load_from_disk()
        run = _find(run_id)
    return run


def get_run_by_ticket(ticket_id: str) -> Optional[Dict[str, Any]]:
    for r in _runs:
        if r.get("ticket_id", "").upper() == ticket_id.upper():
            return r
    # Refresh from disk in case it was written by worker or external script
    _load_from_disk()
    for r in _runs:
        if r.get("ticket_id", "").upper() == ticket_id.upper():
            return r
    return None


def register_reconstructed_run(run_data: Dict[str, Any]):
    """Insert a reconstructed run into the store and save."""
    # Check if already present
    for r in _runs:
        if r.get("ticket_id", "").upper() == run_data.get("ticket_id", "").upper():
            return
    _runs.insert(0, run_data)
    _save_to_disk()


def fallback_run(
    run_id: str,
    error_category: str,
    reason: str,
    remediation_steps: List[str],
    direct_url: Optional[str] = None
):
    """Mark a run as fallback to human intervention with diagnostic guidance."""
    run = _find(run_id)
    if run:
        now = time.time()
        run["status"] = "fallback_to_human"
        run["error"] = reason
        run["fallback_category"] = error_category
        run["human_remediation_guidance"] = {
            "category": error_category,
            "root_cause": reason,
            "remediation_steps": remediation_steps,
            "direct_url": direct_url
        }
        run["finished_at"] = now
        run["duration_ms"] = int((now - run["started_at"]) * 1000)
        for s in run["steps"]:
            if s["status"] in ("running", "pending"):
                s["status"] = "fallback"
                s["detail"] = f"Fallback to Human: {error_category}"
            if not s.get("timestamp"):
                s["timestamp"] = now
        _save_to_disk()

        try:
            with SyncSessionLocal() as session:
                session.execute(
                    update(AgentRun)
                    .where(AgentRun.run_id == run_id)
                    .values(
                        status="fallback_to_human",
                        error_message=reason,
                        tool_used=f"Fallback: {error_category}",
                        finished_at=utc_now(),
                        duration_ms=int((now - run["started_at"]) * 1000) if run.get("started_at") else None
                    )
                )
                session.execute(
                    update(RunStep)
                    .where(RunStep.run_id == run_id)
                    .where(RunStep.status.in_(["running", "pending"]))
                    .values(status="fallback", detail=f"Fallback to Human: {error_category}", executed_at=utc_now())
                )
                session.commit()
        except Exception as db_err:
            logger.debug(f"[AgentRunStore] DB fallback_run notice: {db_err}")


def clear_run_for_ticket(ticket_id: str):
    """Resets historical run data for a reset Jira ticket."""
    global _runs, _pending_plans
    clean_ticket = (ticket_id or "").strip().upper()
    if not clean_ticket:
        return
    _pending_plans.pop(clean_ticket, None)
    now = time.time()
    found = False
    for r in _runs:
        if (r.get("ticket_id") or "").strip().upper() == clean_ticket:
            found = True
            r["status"] = "pending"
            r["current_step"] = 0
            r["finished_at"] = None
            r["error"] = None
            r["salesforce_id"] = None
            r["salesforce_url"] = None
            r["tool_used"] = None
            for idx, s in enumerate(r.get("steps", [])):
                s["status"] = "running" if idx == 0 else "pending"
                s["detail"] = None
            break
    if not found:
        run_id = uuid.uuid4().hex[:8].upper()
        _runs.insert(0, {
            "run_id": run_id,
            "ticket_id": clean_ticket,
            "status": "pending",
            "current_step": 0,
            "started_at": now,
            "summary": f"Ticket {clean_ticket} reset to In Progress",
            "steps": [
                {"step_index": 0, "step_name": "COLLECT_TICKET", "status": "running", "detail": "Waiting to execute agent"},
                {"step_index": 1, "step_name": "UNDERSTAND_CONTEXT", "status": "pending", "detail": None},
                {"step_index": 2, "step_name": "AI_REASONING", "status": "pending", "detail": None},
                {"step_index": 3, "step_name": "MAKE_PLAN", "status": "pending", "detail": None},
                {"step_index": 4, "step_name": "CONNECT_SALESFORCE", "status": "pending", "detail": None},
                {"step_index": 5, "step_name": "PERFORM_SOLUTION", "status": "pending", "detail": None},
                {"step_index": 6, "step_name": "VERIFY_SOLUTION", "status": "pending", "detail": None},
                {"step_index": 7, "step_name": "OUTPUT_RESULT", "status": "pending", "detail": None}
            ]
        })
    _save_to_disk()

    try:
        with SyncSessionLocal() as session:
            session.execute(delete(AgentRun).where(AgentRun.ticket_id == clean_ticket))
            session.commit()
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB clear_run_for_ticket notice: {db_err}")

def clear_all_runs():
    """Resets all agent run history from memory, disk, and database."""
    global _runs, _pending_plans
    _runs = []
    _pending_plans = {}
    _save_to_disk()

    try:
        with SyncSessionLocal() as session:
            session.execute(delete(AgentRun))
            session.commit()
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB clear_all_runs notice: {db_err}")

def get_performance_statistics() -> Dict[str, Any]:
    """Calculate live AI Autonomous Performance metrics querying PostgreSQL authoritatively first."""
    # 1. Query PostgreSQL authoritatively
    try:
        with SyncSessionLocal() as session:
            stmt = select(AgentRun).order_by(desc(AgentRun.started_at)).limit(MAX_RUNS)
            db_runs = session.execute(stmt).scalars().all()
            if db_runs:
                seen = set()
                deduped = []
                for dr in db_runs:
                    tid = (dr.ticket_id or "").strip().upper()
                    if is_test_or_obsolete_ticket(tid):
                        continue
                    if tid:
                        if tid in seen:
                            continue
                        seen.add(tid)
                    deduped.append(dr)

                total = len(deduped)
                auto_success = sum(1 for r in deduped if r.status == "completed")
                fallbacks = sum(1 for r in deduped if r.status == "fallback_to_human")
                awaiting = sum(1 for r in deduped if r.status in ("awaiting_approval", "PENDING_APPROVAL"))
                errors = sum(1 for r in deduped if r.status in ("error", "failed", "rejected"))

                durations = [r.duration_ms / 1000.0 for r in deduped if r.duration_ms and 0 < r.duration_ms < 300000]
                reasons = {}
                recent_fallbacks = []
                for r in deduped:
                    if r.status in ("fallback_to_human", "error"):
                        cat = (r.tool_used.replace("Fallback: ", "") if r.tool_used and "Fallback:" in r.tool_used else "Execution Exception")
                        reasons[cat] = reasons.get(cat, 0) + 1
                        if len(recent_fallbacks) < 5:
                            recent_fallbacks.append({
                                "ticket_id": r.ticket_id,
                                "category": cat,
                                "reason": r.error_message,
                                "guidance": []
                            })
                effective_total = max(1, auto_success + fallbacks + errors)
                auto_rate = round((auto_success / effective_total) * 100, 1)
                fallback_rate = round(((fallbacks + errors) / effective_total) * 100, 1)
                avg_dur = round(sum(durations) / len(durations), 1) if durations else 1.8
                return {
                    "total_runs": total,
                    "autonomous_success_count": auto_success,
                    "fallback_count": fallbacks,
                    "awaiting_approval_count": awaiting,
                    "error_count": errors,
                    "autonomous_rate_pct": auto_rate,
                    "fallback_rate_pct": fallback_rate,
                    "avg_duration_sec": avg_dur,
                    "fallback_reasons": reasons,
                    "recent_fallbacks": recent_fallbacks
                }
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB get_performance_statistics notice: {db_err}")

    # 2. Fallback to memory
    total = len(_runs)
    if total == 0:
        return {
            "total_runs": 0,
            "autonomous_success_count": 0,
            "fallback_count": 0,
            "awaiting_approval_count": 0,
            "error_count": 0,
            "autonomous_rate_pct": 100.0,
            "fallback_rate_pct": 0.0,
            "avg_duration_sec": 1.8,
            "fallback_reasons": {},
            "recent_fallbacks": []
        }

    auto_success = sum(1 for r in _runs if r.get("status") == "completed")
    fallbacks = sum(1 for r in _runs if r.get("status") == "fallback_to_human")
    awaiting = sum(1 for r in _runs if r.get("status") in ("awaiting_approval", "PENDING_APPROVAL"))
    errors = sum(1 for r in _runs if r.get("status") in ("error", "failed"))

    reasons = {}
    recent_fallbacks = []
    durations = []
    for r in _runs:
        d_ms = r.get("duration_ms")
        if d_ms and isinstance(d_ms, (int, float)) and 0 < d_ms < 300000:
            durations.append(d_ms / 1000.0)

        if r.get("status") in ("fallback_to_human", "error"):
            cat = r.get("fallback_category") or "Execution Exception"
            reasons[cat] = reasons.get(cat, 0) + 1
            if len(recent_fallbacks) < 5:
                recent_fallbacks.append({
                    "ticket_id": r.get("ticket_id"),
                    "category": cat,
                    "reason": r.get("error"),
                    "guidance": r.get("human_remediation_guidance", {}).get("remediation_steps", [])
                })

    effective_total = max(1, auto_success + fallbacks + errors)
    auto_rate = round((auto_success / effective_total) * 100, 1)
    fallback_rate = round(((fallbacks + errors) / effective_total) * 100, 1)
    avg_dur = round(sum(durations) / len(durations), 1) if durations else 1.8

    return {
        "total_runs": total,
        "autonomous_success_count": auto_success,
        "fallback_count": fallbacks,
        "awaiting_approval_count": awaiting,
        "error_count": errors,
        "autonomous_rate_pct": auto_rate,
        "fallback_rate_pct": fallback_rate,
        "avg_duration_sec": avg_dur,
        "fallback_reasons": reasons,
        "recent_fallbacks": recent_fallbacks
    }


def _find(run_id: str) -> Optional[Dict[str, Any]]:
    for r in _runs:
        if r.get("run_id") == run_id or r.get("plan_id") == run_id:
            return r
    return None


async def save_pending_plan(plan_id: str, plan_data: Dict[str, Any]) -> str:
    """Saves a complex ticket resolution plan awaiting human approval."""
    global _runs, _pending_plans
    issue_key = plan_data.get("issue_key", "").upper()
    now = time.time()

    # Cache in pending plans lookup
    _pending_plans[issue_key] = plan_data

    # Check if a run already exists for this ticket
    existing = None
    for r in _runs:
        if r.get("ticket_id", "").upper() == issue_key:
            existing = r
            break

    raw_ticket = plan_data.get("raw_ticket", {})
    summary = (
        raw_ticket.get("fields", {}).get("summary")
        if "fields" in raw_ticket
        else raw_ticket.get("summary")
    ) or f"Jira Issue {issue_key}"

    classification = plan_data.get("classification", {})
    complexity_reason = classification.get("complexity_reason", "High-risk operation requiring approval")

    clean_run_id = plan_id.replace("plan_", "")[:8].upper()
    steps_definition = [
        {"step": "Ticket Ingestion Agent", "status": "completed", "detail": f"Ingested {issue_key}", "timestamp": now - 5},
        {"step": "Two-Tier Classifier", "status": "completed", "detail": f"Classified as COMPLEX: {complexity_reason}", "timestamp": now - 2},
        {"step": "Human Gatekeeper", "status": "paused", "detail": "Execution paused awaiting L1/L2 approval", "timestamp": now},
        {"step": "Salesforce Execution", "status": "blocked", "detail": "Waiting for authorization", "timestamp": None}
    ]

    priority = (
        plan_data.get("raw_ticket", {}).get("fields", {}).get("priority", {}).get("name", "High")
        if isinstance(plan_data.get("raw_ticket", {}).get("fields", {}).get("priority"), dict)
        else "High"
    )

    if existing:
        existing["status"] = "awaiting_approval"
        existing["plan_id"] = plan_id
        existing["proposed_plan"] = plan_data.get("proposed_plan", [])
        existing["classification"] = classification
        existing["pending_plan"] = plan_data
        existing["tool_used"] = f"PAUSED — {complexity_reason}"
        existing["error"] = None
        existing["steps"] = steps_definition
        # Remove any other duplicate runs for this issue_key
        _runs = [r for r in _runs if r is existing or (r.get("ticket_id") or "").strip().upper() != issue_key]
    else:
        new_run = {
            "run_id": clean_run_id,
            "plan_id": plan_id,
            "ticket_id": issue_key,
            "summary": summary,
            "priority": priority,
            "status": "awaiting_approval",
            "proposed_plan": plan_data.get("proposed_plan", []),
            "classification": classification,
            "pending_plan": plan_data,
            "tool_used": f"PAUSED — {complexity_reason}",
            "steps": steps_definition,
            "salesforce_id": None,
            "salesforce_url": None,
            "error": None,
            "started_at": now - 5,
            "finished_at": None,
            "duration_ms": None,
        }
        # Remove any prior duplicate runs for this issue_key
        _runs = [r for r in _runs if (r.get("ticket_id") or "").strip().upper() != issue_key]
        _runs.insert(0, new_run)
        while len(_runs) > MAX_RUNS:
            _runs.pop()

    _save_to_disk()

    # Persist awaiting_approval run to PostgreSQL
    try:
        with SyncSessionLocal() as session:
            pk = issue_key.split("-")[0] if "-" in issue_key else issue_key
            t_rec = session.execute(select(Ticket).where(Ticket.id == issue_key)).scalar_one_or_none()
            if not t_rec and pk:
                p_rec = session.execute(select(Project).where(Project.jira_project_key == pk)).scalar_one_or_none()
                if not p_rec:
                    session.add(Project(
                        id=f"proj_{pk}",
                        jira_project_key=pk,
                        jira_project_id="10000",
                        name=f"Project {pk}",
                        enabled=True
                    ))
                    session.flush()
                session.add(Ticket(
                    id=issue_key,
                    jira_issue_id=issue_key,
                    jira_project_key=pk,
                    summary=summary,
                    status="Awaiting Approval",
                    jira_created_at=utc_now(),
                    jira_updated_at=utc_now()
                ))
                session.flush()

            existing_run = session.execute(
                select(AgentRun).where(AgentRun.ticket_id == issue_key).order_by(desc(AgentRun.started_at))
            ).scalars().first()

            if existing_run:
                existing_run.status = "awaiting_approval"
                existing_run.tool_used = f"PAUSED — {complexity_reason}"
                existing_run.summary = summary
                existing_run.priority = priority
            else:
                session.add(AgentRun(
                    run_id=clean_run_id,
                    ticket_id=issue_key,
                    project_key=pk,
                    summary=summary,
                    priority=priority,
                    status="awaiting_approval",
                    tool_used=f"PAUSED — {complexity_reason}",
                    started_at=utc_now()
                ))
            session.commit()
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB save_pending_plan notice: {db_err}")

    logger.info(f"Saved pending plan {plan_id} for ticket {issue_key} with status awaiting_approval in _runs")
    return plan_id


async def get_pending_plan(issue_key: str) -> Optional[Dict[str, Any]]:
    """Retrieves the pending resolution plan for a given issue key."""
    clean_key = issue_key.upper()
    if clean_key in _pending_plans:
        return _pending_plans[clean_key]

    # Look up in persisted runs
    for r in _runs:
        if r.get("ticket_id", "").upper() == clean_key:
            if r.get("pending_plan"):
                return r["pending_plan"]
            if r.get("status") in ["PENDING_APPROVAL", "awaiting_approval"] or "proposed_plan" in r:
                return {
                    "issue_key": clean_key,
                    "plan_id": r.get("plan_id") or r.get("run_id"),
                    "status": r.get("status", "PENDING_APPROVAL"),
                    "proposed_plan": r.get("proposed_plan", []),
                    "classification": r.get("classification", {}),
                    "raw_ticket": {"key": clean_key, "summary": r.get("summary")}
                }
    return None


async def mark_plan_executed(issue_key: str, execution_results: Dict[str, Any]):
    """Marks the plan as executed and updates run store with live Salesforce results."""
    global _runs, _pending_plans
    clean_key = issue_key.upper()
    now = time.time()

    if clean_key in _pending_plans:
        _pending_plans[clean_key]["status"] = "RESOLVED"
        _pending_plans[clean_key]["execution_results"] = execution_results

    sf_id = (
        execution_results.get("sf_id") or
        execution_results.get("salesforce_id") or
        execution_results.get("id")
    )
    sf_url = execution_results.get("url") or execution_results.get("salesforce_url")

    for r in _runs:
        if r.get("ticket_id", "").upper() == clean_key:
            r["status"] = "completed"
            r["tool_used"] = f"Approved & Executed: {execution_results.get('action', 'Plan Execution')}"
            r["salesforce_id"] = sf_id
            from app.services.salesforce_service import salesforce_service
            base_url = salesforce_service.base_lightning_url or salesforce_service.base_url or "https://login.salesforce.com"
            r["salesforce_url"] = sf_url or (f"{base_url}/lightning/r/Case/{sf_id}/view" if sf_id else None)
            r["finished_at"] = now
            if r.get("started_at"):
                r["duration_ms"] = int((now - r["started_at"]) * 1000)
            for s in r.get("steps", []):
                s["status"] = "completed"
                if not s.get("timestamp"):
                    s["timestamp"] = now
            if len(r.get("steps", [])) >= 4:
                r["steps"][2]["status"] = "completed"
                r["steps"][2]["detail"] = "L1/L2 Approval Confirmed"
                r["steps"][3]["status"] = "completed"
                r["steps"][3]["detail"] = f"Salesforce Mutated ({sf_id or 'Success'}) & Jira Resolved"
            _save_to_disk()
            break

    try:
        with SyncSessionLocal() as session:
            run_rec = session.execute(
                select(AgentRun).where(AgentRun.ticket_id == clean_key).order_by(desc(AgentRun.started_at))
            ).scalars().first()
            if run_rec:
                run_rec.status = "completed"
                run_rec.tool_used = f"Approved & Executed: {execution_results.get('action', 'Plan Execution')}"
                run_rec.salesforce_id = sf_id
                from app.services.salesforce_service import salesforce_service
                base_url = salesforce_service.base_lightning_url or salesforce_service.base_url or "https://login.salesforce.com"
                run_rec.salesforce_url = sf_url or (f"{base_url}/lightning/r/Case/{sf_id}/view" if sf_id else None)
                run_rec.finished_at = utc_now()
                session.execute(
                    update(RunStep)
                    .where(RunStep.run_id == run_rec.run_id)
                    .values(status="completed", executed_at=utc_now())
                )
                session.commit()
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB mark_plan_executed notice: {db_err}")


async def mark_plan_rejected(issue_key: str, reason: str):
    """Marks the plan as rejected by a human engineer."""
    global _runs, _pending_plans
    clean_key = issue_key.upper()
    now = time.time()

    if clean_key in _pending_plans:
        _pending_plans[clean_key]["status"] = "REJECTED"
        _pending_plans[clean_key]["rejection_reason"] = reason

    for r in _runs:
        if r.get("ticket_id", "").upper() == clean_key:
            r["status"] = "rejected"
            r["error"] = f"Plan Rejected: {reason}"
            r["finished_at"] = now
            if r.get("started_at"):
                r["duration_ms"] = int((now - r["started_at"]) * 1000)
            for s in r.get("steps", []):
                if s.get("status") in ["running", "pending"]:
                    s["status"] = "rejected"
                    s["detail"] = f"Rejected: {reason}"
                if not s.get("timestamp"):
                    s["timestamp"] = now
            _save_to_disk()
            break

    try:
        with SyncSessionLocal() as session:
            run_rec = session.execute(
                select(AgentRun).where(AgentRun.ticket_id == clean_key).order_by(desc(AgentRun.started_at))
            ).scalars().first()
            if run_rec:
                run_rec.status = "rejected"
                run_rec.error_message = f"Plan Rejected: {reason}"
                run_rec.finished_at = utc_now()
                session.commit()
    except Exception as db_err:
        logger.debug(f"[AgentRunStore] DB mark_plan_rejected notice: {db_err}")


class AgentRunStoreFacade:
    """Facade exposing async & sync methods for agent_run_store."""
    def start_run(self, *args, **kwargs): return start_run(*args, **kwargs)
    def update_step(self, *args, **kwargs): return update_step(*args, **kwargs)
    def complete_run(self, *args, **kwargs): return complete_run(*args, **kwargs)
    def approval_run(self, *args, **kwargs): return approval_run(*args, **kwargs)
    def update_run_for_approval(self, *args, **kwargs): return update_run_for_approval(*args, **kwargs)
    def complete_approved_run(self, *args, **kwargs): return complete_approved_run(*args, **kwargs)
    def fail_run(self, *args, **kwargs): return fail_run(*args, **kwargs)
    def fallback_run(self, *args, **kwargs): return fallback_run(*args, **kwargs)
    def get_all_runs(self, *args, **kwargs): return get_all_runs(*args, **kwargs)
    def get_run(self, *args, **kwargs): return get_run(*args, **kwargs)
    def get_run_by_ticket(self, *args, **kwargs): return get_run_by_ticket(*args, **kwargs)
    def register_reconstructed_run(self, *args, **kwargs): return register_reconstructed_run(*args, **kwargs)
    def clear_run_for_ticket(self, *args, **kwargs): return clear_run_for_ticket(*args, **kwargs)
    def clear_all_runs(self, *args, **kwargs): return clear_all_runs(*args, **kwargs)
    def get_pending_plan_sync(self, issue_key: str):
        return get_pending_plan_sync(issue_key)
    async def save_pending_plan(self, plan_id: str, plan_data: Dict[str, Any]):
        return await save_pending_plan(plan_id, plan_data)
    async def get_pending_plan(self, issue_key: str):
        return await get_pending_plan(issue_key)
    async def mark_plan_executed(self, issue_key: str, execution_results: Dict[str, Any]):
        return await mark_plan_executed(issue_key, execution_results)
    async def mark_plan_rejected(self, issue_key: str, reason: str):
        return await mark_plan_rejected(issue_key, reason)

def get_pending_plan_sync(issue_key: str) -> Optional[Dict[str, Any]]:
    clean_key = issue_key.upper().strip()
    return _pending_plans.get(clean_key)

agent_run_store = AgentRunStoreFacade()

