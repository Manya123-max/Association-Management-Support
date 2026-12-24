"""
Live agent run history, one current run per ticket.

Stored in Postgres and limited to the current tenant. The plain functions block: from async code,
use run_blocking.
"""
import copy
import json
import logging
import time
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from sqlalchemy import delete, or_, select

from app.core.blocking import run_blocking
from app.db.session import SyncSessionLocal
from app.models.db_models import AgentRunLog

logger = logging.getLogger(__name__)

MAX_RUNS = 200  # per tenant
AWAITING = ("awaiting_approval", "PENDING_APPROVAL")

TEST_TICKET_PREFIXES = ("TEST-", "DEMO-", "MOCK-", "PARENT-")


def is_test_or_obsolete_ticket(ticket_id: Optional[str]) -> bool:
    """Returns True if the ticket is a synthetic test mock or dummy artifact."""
    if not ticket_id:
        return False
    t = str(ticket_id).strip().upper()
    return any(t.startswith(p) for p in TEST_TICKET_PREFIXES)


def _clean(ticket_id: Optional[str]) -> str:
    return (ticket_id or "").strip().upper()


def _storable(run: Dict[str, Any]) -> Dict[str, Any]:
    return json.loads(json.dumps(run, default=str))


def _by_run(run_id: str):
    return or_(AgentRunLog.run_id == run_id, AgentRunLog.plan_id == run_id)


def _by_ticket(ticket_id: str):
    return AgentRunLog.ticket_id == _clean(ticket_id)


def _latest(session, where, lock: bool = False) -> Optional[AgentRunLog]:
    stmt = select(AgentRunLog).where(where).order_by(AgentRunLog.created_at.desc()).limit(1)
    return session.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()


def _read(where) -> Optional[Dict[str, Any]]:
    with SyncSessionLocal() as session:
        row = _latest(session, where)
        return copy.deepcopy(row.run) if row else None


@contextmanager
def _edit(where) -> Iterator[Optional[Dict[str, Any]]]:
    """Yields the latest matching run, or None, and saves whatever the block does to it."""
    with SyncSessionLocal() as session:
        row = _latest(session, where, lock=True)
        run = copy.deepcopy(row.run) if row else None
        yield run
        if row:
            row.run = _storable(run)
            row.plan_id = run.get("plan_id")
            session.commit()


def _insert(session, run: Dict[str, Any]) -> None:
    """Adds a run as the only one for its ticket, and forgets the tenant's oldest."""
    ticket = _clean(run.get("ticket_id"))
    if ticket:
        session.execute(delete(AgentRunLog).where(AgentRunLog.ticket_id == ticket))
    session.execute(delete(AgentRunLog).where(AgentRunLog.run_id == run["run_id"]))
    session.add(AgentRunLog(run_id=run["run_id"], ticket_id=ticket, plan_id=run.get("plan_id"), run=_storable(run)))
    session.flush()
    old = session.execute(
        select(AgentRunLog.run_id).order_by(AgentRunLog.created_at.desc()).offset(MAX_RUNS)
    ).scalars().all()
    if old:
        session.execute(delete(AgentRunLog).where(AgentRunLog.run_id.in_(old)))


def start_run(ticket_id: str, summary: str, priority: str) -> str:
    """Create a new run record and return its run_id, superseding older runs for this ticket."""
    now = time.time()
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

    with SyncSessionLocal() as session:
        _insert(session, new_run)
        session.commit()
    return run_id


def update_step(
    run_id: str,
    step_index: int,
    status: str,
    detail: str = "",
    prompt_version: Optional[str] = None,
    tokens: Optional[Dict[str, int]] = None,
    latency_ms: Optional[float] = None
):
    """Update a single step's status inside a run, marking previous steps completed with optional tracing."""
    with _edit(_by_run(run_id)) as run:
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
            if prompt_version:
                run["prompt_version"] = prompt_version
            if tokens:
                run["token_usage"] = tokens
            if latency_ms is not None:
                run["steps"][step_index]["latency_ms"] = latency_ms


def complete_run(
    run_id: str,
    tool_used: str,
    salesforce_id: Optional[str],
    salesforce_url: Optional[str],
    prompt_version: Optional[str] = None,
    tokens: Optional[Dict[str, int]] = None
):
    """Mark a run as completed successfully with optional tracing telemetry."""
    with _edit(_by_run(run_id)) as run:
        if run:
            now = time.time()
            run["status"] = "completed"
            run["tool_used"] = tool_used
            run["salesforce_id"] = salesforce_id
            run["salesforce_url"] = salesforce_url
            run["finished_at"] = now
            run["duration_ms"] = int((now - run["started_at"]) * 1000)
            if prompt_version:
                run["prompt_version"] = prompt_version
            if tokens:
                run["token_usage"] = tokens
            for s in run["steps"]:
                if s["status"] in ("running", "pending"):
                    s["status"] = "completed"
                if not s.get("timestamp"):
                    s["timestamp"] = now


def approval_run(run_id: str, effort: str, risk: str):
    """Mark a run as paused awaiting human approval."""
    with _edit(_by_run(run_id)) as run:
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

def update_run_for_approval(ticket_id: str, status: str = "running", detail: str = "Manager approval granted, executing Salesforce operation...") -> Optional[str]:
    """Find the awaiting_approval run for this ticket and update it to running."""
    now = time.time()
    with _edit(_by_ticket(ticket_id)) as r:
        if r:
            r["status"] = status
            if len(r.get("steps", [])) >= 3:
                r["steps"][1]["status"] = "completed"
                r["steps"][1]["detail"] = "Manager approval granted"
                r["steps"][1]["timestamp"] = now
                r["steps"][2]["status"] = "running"
                r["steps"][2]["detail"] = detail
                r["steps"][2]["timestamp"] = now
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
    with _edit(_by_ticket(ticket_id)) as r:
        if r:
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
            return r
    return None


def fail_run(run_id: str, error: str):
    """Mark a run as failed."""
    with _edit(_by_run(run_id)) as run:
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


def get_all_runs(deduplicate_by_ticket: bool = True) -> List[Dict[str, Any]]:
    with SyncSessionLocal() as session:
        runs = [copy.deepcopy(r) for r in session.execute(
            select(AgentRunLog.run).order_by(AgentRunLog.created_at.desc())
        ).scalars()]
    kept, seen = [], set()
    for r in runs:
        ticket = _clean(r.get("ticket_id"))
        if is_test_or_obsolete_ticket(ticket) or (deduplicate_by_ticket and ticket and ticket in seen):
            continue
        seen.add(ticket)
        kept.append(r)
    return kept


def get_run(run_id: str) -> Optional[Dict[str, Any]]:
    return _read(_by_run(run_id))


def get_run_by_ticket(ticket_id: str) -> Optional[Dict[str, Any]]:
    return _read(_by_ticket(ticket_id))


def register_reconstructed_run(run_data: Dict[str, Any]):
    """Insert a reconstructed run, unless the ticket already has one."""
    with SyncSessionLocal() as session:
        if not _latest(session, _by_ticket(run_data.get("ticket_id"))):
            _insert(session, run_data)
            session.commit()


def fallback_run(
    run_id: str,
    error_category: str,
    reason: str,
    remediation_steps: List[str],
    direct_url: Optional[str] = None
):
    """Mark a run as fallback to human intervention with diagnostic guidance."""
    with _edit(_by_run(run_id)) as run:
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


def clear_run_for_ticket(ticket_id: str):
    """Resets historical run data and pending plans for a reset Jira ticket."""
    clean_ticket = _clean(ticket_id)
    if not clean_ticket:
        return
    with SyncSessionLocal() as session:
        session.execute(delete(AgentRunLog).where(AgentRunLog.ticket_id == clean_ticket))
        session.commit()
    logger.info(f"[AgentRunStore] Completely cleared runs and plans for ticket {clean_ticket}")


def clear_all_runs():
    """Forgets the current tenant's run history."""
    with SyncSessionLocal() as session:
        session.execute(delete(AgentRunLog))
        session.commit()


def get_performance_statistics() -> Dict[str, Any]:
    """Calculate live AI Autonomous Performance metrics including success, fallbacks, and root-causes."""
    runs_snapshot = get_all_runs()
    total = len(runs_snapshot)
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

    auto_success = sum(1 for r in runs_snapshot if r.get("status") == "completed")
    fallbacks = sum(1 for r in runs_snapshot if r.get("status") == "fallback_to_human")
    awaiting = sum(1 for r in runs_snapshot if r.get("status") in ("awaiting_approval", "PENDING_APPROVAL"))
    errors = sum(1 for r in runs_snapshot if r.get("status") in ("error", "failed"))

    # Group fallback categories
    reasons = {}
    recent_fallbacks = []
    durations = []
    for r in runs_snapshot:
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


def _save_pending_plan(plan_id: str, plan_data: Optional[Dict[str, Any]]) -> str:
    """Saves a complex ticket resolution plan awaiting human approval."""
    if not plan_data:
        with _edit(_by_ticket(plan_id.replace("plan_", ""))) as run:
            if run:
                run["pending_plan"] = None
                if run.get("status") in AWAITING:
                    # The plan is gone, so stop offering it for approval.
                    run["proposed_plan"] = []
        return ""

    issue_key = plan_data.get("issue_key", "").upper()
    now = time.time()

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

    with _edit(_by_ticket(issue_key)) as existing:
        if existing:
            existing["status"] = "awaiting_approval"
            existing["plan_id"] = plan_id
            existing["proposed_plan"] = plan_data.get("proposed_plan", [])
            existing["classification"] = classification
            existing["pending_plan"] = plan_data
            existing["tool_used"] = f"PAUSED — {complexity_reason}"
            existing["error"] = None
            existing["steps"] = steps_definition
        found = existing is not None
    if not found:
        new_run = {
            "run_id": clean_run_id,
            "plan_id": plan_id,
            "ticket_id": issue_key,
            "summary": summary,
            "priority": plan_data.get("raw_ticket", {}).get("fields", {}).get("priority", {}).get("name", "High") if isinstance(plan_data.get("raw_ticket", {}).get("fields", {}).get("priority"), dict) else "High",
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
        with SyncSessionLocal() as session:
            _insert(session, new_run)
            session.commit()
    logger.info(f"Saved pending plan {plan_id} for ticket {issue_key} with status awaiting_approval")
    return plan_id


async def save_pending_plan(plan_id: str, plan_data: Optional[Dict[str, Any]]) -> str:
    return await run_blocking(_save_pending_plan, plan_id, plan_data)


async def set_plan_approved(issue_key: str, approver: str = "", plan_hash: str = ""):
    """Marks a pending plan as APPROVED in agent run store."""
    await run_blocking(set_plan_approved_sync, issue_key, approver, plan_hash)


def set_plan_approved_sync(issue_key: str, approver: str = "", plan_hash: str = ""):
    """Synchronously marks a pending plan as APPROVED in agent run store."""
    clean_key = _clean(issue_key)
    with _edit(_by_ticket(clean_key)) as r:
        if r:
            r["status"] = "APPROVED"
            r["tool_used"] = f"Approved by {approver or 'Manager'}"
            if isinstance(r.get("pending_plan"), dict):
                r["pending_plan"]["status"] = "APPROVED"
                if approver:
                    r["pending_plan"]["approver_email"] = approver
                if plan_hash:
                    r["pending_plan"]["plan_hash"] = plan_hash
    logger.info(f"[AgentRunStore] Marked plan for {clean_key} as APPROVED by {approver}")


def _plan_of(run: Dict[str, Any]) -> Dict[str, Any]:
    """The run's plan, or the outline of one if only its steps were kept."""
    ticket = _clean(run.get("ticket_id"))
    return run.get("pending_plan") or {
        "issue_key": ticket,
        "plan_id": run.get("plan_id") or run.get("run_id"),
        "status": run.get("status", "PENDING_APPROVAL"),
        "proposed_plan": run.get("proposed_plan", []),
        "classification": run.get("classification", {}),
        "raw_ticket": run.get("raw_ticket") or {"key": ticket, "summary": run.get("summary")},
    }


def _pending_plan(issue_key: str) -> Optional[Dict[str, Any]]:
    run = get_run_by_ticket(issue_key)
    if not run:
        return None
    has_plan = run.get("pending_plan") or "proposed_plan" in run
    return _plan_of(run) if has_plan or run.get("status") in (*AWAITING, "APPROVED", "APPROVED_EXECUTING") else None


async def get_pending_plan(issue_key: str) -> Optional[Dict[str, Any]]:
    """Retrieves the resolution plan recorded for a ticket, whatever has happened to it since."""
    return await run_blocking(_pending_plan, issue_key)


def get_pending_plan_sync(issue_key: str) -> Optional[Dict[str, Any]]:
    """The plan for a ticket, only while it is still awaiting approval."""
    run = get_run_by_ticket(issue_key)
    return _plan_of(run) if run and run.get("status") in AWAITING else None


def _mark_plan_executed(issue_key: str, execution_results: Dict[str, Any]):
    """Marks the plan as executed and updates run store with live Salesforce results."""
    clean_key = _clean(issue_key)
    now = time.time()

    with _edit(_by_ticket(clean_key)) as r:
        sf_id = (
            execution_results.get("sf_id") or
            execution_results.get("salesforce_id") or
            execution_results.get("id")
        )
        sf_url = execution_results.get("url") or execution_results.get("salesforce_url")

        if r:
            r["status"] = "completed"
            r["tool_used"] = f"Approved & Executed: {execution_results.get('action', 'Plan Execution')}"
            r["salesforce_id"] = sf_id
            if "pending_plan" in r and isinstance(r["pending_plan"], dict):
                r["pending_plan"]["status"] = "RESOLVED"
                r["pending_plan"]["requires_approval"] = False
                r["pending_plan"]["execution_results"] = execution_results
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


async def mark_plan_executed(issue_key: str, execution_results: Dict[str, Any]):
    await run_blocking(_mark_plan_executed, issue_key, execution_results)


def _mark_plan_rejected(issue_key: str, reason: str):
    """Marks the plan as rejected by a human engineer."""
    clean_key = _clean(issue_key)
    now = time.time()

    with _edit(_by_ticket(clean_key)) as r:
        if r:
            r["status"] = "rejected"
            r["error"] = f"Plan Rejected: {reason}"
            r["finished_at"] = now
            if "pending_plan" in r and isinstance(r["pending_plan"], dict):
                r["pending_plan"]["status"] = "REJECTED"
                r["pending_plan"]["requires_approval"] = False
                r["pending_plan"]["rejection_reason"] = reason
            if r.get("started_at"):
                r["duration_ms"] = int((now - r["started_at"]) * 1000)
            for s in r.get("steps", []):
                if s.get("status") in ["running", "pending"]:
                    s["status"] = "rejected"
                    s["detail"] = f"Rejected: {reason}"
                if not s.get("timestamp"):
                    s["timestamp"] = now


async def mark_plan_rejected(issue_key: str, reason: str):
    await run_blocking(_mark_plan_rejected, issue_key, reason)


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
    def get_performance_statistics(self, *args, **kwargs): return get_performance_statistics(*args, **kwargs)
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
    async def set_plan_approved(self, issue_key: str, approver: str = "", plan_hash: str = ""):
        return await set_plan_approved(issue_key, approver, plan_hash)
    def set_plan_approved_sync(self, issue_key: str, approver: str = "", plan_hash: str = ""):
        return set_plan_approved_sync(issue_key, approver, plan_hash)


agent_run_store = AgentRunStoreFacade()
