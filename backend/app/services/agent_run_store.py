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
import threading
import tempfile
from typing import Dict, Any, List, Optional
from app.core.company_files import company_path
from app.core.tenant_context import PerTenant

logger = logging.getLogger(__name__)

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
DEFAULT_DATA_FILE = os.path.join(DATA_DIR, "agent_runs.json")
DATA_FILE = DEFAULT_DATA_FILE
OLD_DATA_FILE = os.path.join(os.path.dirname(__file__), "agent_runs.json")
MAX_RUNS = 200

# In-memory list — newest runs first
_lock = threading.RLock()


class _RunState:
    def __init__(self) -> None:
        self.runs: List[Dict[str, Any]] = []
        self.pending_plans: Dict[str, Dict[str, Any]] = {}
        self.loaded = False


_states = PerTenant(_RunState)


def _state() -> _RunState:
    """The current company's runs, read from storage the first time they are needed."""
    state = _states._pt_current()
    if not state.loaded:
        state.loaded = True
        _load_from_disk()
    return state


def __getattr__(name: str) -> Any:
    if name in ("_runs", "_pending_plans"):
        return getattr(_state(), name[1:])
    raise AttributeError(name)

TEST_TICKET_PREFIXES = ("TEST-", "DEMO-", "MOCK-", "PARENT-")


def is_test_or_obsolete_ticket(ticket_id: Optional[str]) -> bool:
    """Returns True if the ticket is a synthetic test mock or dummy artifact."""
    if not ticket_id:
        return False
    t = str(ticket_id).strip().upper()
    return any(t.startswith(p) for p in TEST_TICKET_PREFIXES)


def _rebuild_pending_plans_from_runs() -> None:
    _state().pending_plans = {}
    for r in _state().runs:
        if r.get("status") in ["awaiting_approval", "PENDING_APPROVAL"] and r.get("ticket_id"):
            _state().pending_plans[r["ticket_id"].upper()] = r.get("pending_plan") or {
                "issue_key": r["ticket_id"].upper(),
                "plan_id": r.get("plan_id") or r.get("run_id"),
                "status": "PENDING_APPROVAL",
                "proposed_plan": r.get("proposed_plan", []),
                "classification": r.get("classification", {}),
                "raw_ticket": r.get("raw_ticket") or {"key": r["ticket_id"].upper(), "summary": r.get("summary")},
            }


def _load_from_disk():
    with _lock:
        if DATA_FILE == DEFAULT_DATA_FILE:
            try:
                from sqlalchemy import select, desc
                from app.db.session import SyncSessionLocal
                from app.models.db_models import AgentRunStateRecord

                with SyncSessionLocal() as session:
                    rows = session.execute(
                        select(AgentRunStateRecord).order_by(desc(AgentRunStateRecord.started_at_ts)).limit(MAX_RUNS)
                    ).scalars().all()
                    if not rows and (os.path.exists(company_path(DEFAULT_DATA_FILE)) or os.path.exists(company_path(OLD_DATA_FILE))):
                        legacy = company_path(DEFAULT_DATA_FILE) if os.path.exists(company_path(DEFAULT_DATA_FILE)) else company_path(OLD_DATA_FILE)
                        from app.db.json_state_migration import migrate_json_state_to_db
                        migrate_json_state_to_db(agent_runs_path=legacy)
                        rows = session.execute(
                            select(AgentRunStateRecord).order_by(desc(AgentRunStateRecord.started_at_ts)).limit(MAX_RUNS)
                        ).scalars().all()
                    cleaned_runs = []
                    seen_tickets = set()
                    for rec in rows:
                        r = rec.payload or {}
                        tid = (r.get("ticket_id") or "").strip().upper()
                        if is_test_or_obsolete_ticket(tid):
                            continue
                        if tid:
                            if tid in seen_tickets:
                                continue
                            seen_tickets.add(tid)
                        cleaned_runs.append(r)
                    _state().runs = cleaned_runs
                    _rebuild_pending_plans_from_runs()
                    return
            except Exception as e:
                logger.debug(f"PostgreSQL agent run load fallback: {e}")

        os.makedirs(DATA_DIR, exist_ok=True)
        target_file = company_path(DATA_FILE) if os.path.exists(company_path(DATA_FILE)) else company_path(OLD_DATA_FILE)
        if os.path.exists(target_file):
            try:
                with open(target_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, list):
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

                        _state().runs = cleaned_runs
                        logger.info(f"Loaded {len(_state().runs)} authoritative agent runs from {target_file}")
                        _rebuild_pending_plans_from_runs()
            except Exception as e:
                logger.warning(f"Could not load agent runs from disk ({e}). Starting with empty in-memory runs.")
                _state().runs = []


def _save_to_disk():
    with _lock:
        if DATA_FILE == DEFAULT_DATA_FILE:
            try:
                from sqlalchemy import delete
                from app.db.session import SyncSessionLocal
                from app.models.db_models import AgentRunStateRecord, utc_now

                with SyncSessionLocal() as session:
                    keep_ids = []
                    for r in _state().runs[:MAX_RUNS]:
                        rid = str(r.get("run_id") or uuid.uuid4().hex[:8].upper())
                        keep_ids.append(rid)
                        rec = session.get(AgentRunStateRecord, rid)
                        if rec:
                            rec.ticket_id = (str(r.get("ticket_id")).upper() if r.get("ticket_id") else None)
                            rec.status = str(r.get("status") or "running")
                            rec.started_at_ts = float(r.get("started_at") or time.time())
                            rec.payload = r
                            rec.updated_at = utc_now()
                        else:
                            session.add(AgentRunStateRecord(
                                run_id=rid,
                                ticket_id=(str(r.get("ticket_id")).upper() if r.get("ticket_id") else None),
                                status=str(r.get("status") or "running"),
                                started_at_ts=float(r.get("started_at") or time.time()),
                                payload=r,
                                updated_at=utc_now(),
                            ))
                    if keep_ids:
                        session.execute(delete(AgentRunStateRecord).where(AgentRunStateRecord.run_id.notin_(keep_ids)))
                    else:
                        session.execute(delete(AgentRunStateRecord))
                    session.commit()
                return
            except Exception as e:
                logger.debug(f"PostgreSQL agent run save fallback: {e}")

        os.makedirs(DATA_DIR, exist_ok=True)
        tmp_file = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=DATA_DIR,
                prefix="agent_runs_",
                suffix=".tmp",
                delete=False
            ) as f:
                tmp_file = f.name
                json.dump(_state().runs, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_file, company_path(DATA_FILE))
        except Exception as e:
            logger.warning(f"Could not persist agent runs to disk: {e}")
            if tmp_file and os.path.exists(tmp_file):
                try:
                    os.remove(tmp_file)
                except Exception as _exc:
                    logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/agent_run_store.py', 180, _exc)




def start_run(ticket_id: str, summary: str, priority: str) -> str:
    """Create a new run record and return its run_id, superseding older runs for this ticket."""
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

    with _lock:
        # Deduplicate: remove any previous run for this ticket so only one current authoritative run exists
        if clean_ticket:
            _state().runs = [r for r in _state().runs if (r.get("ticket_id") or "").strip().upper() != clean_ticket]

        _state().runs.insert(0, new_run)
        while len(_state().runs) > MAX_RUNS:
            _state().runs.pop()
        _save_to_disk()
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
    with _lock:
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
            if prompt_version:
                run["prompt_version"] = prompt_version
            if tokens:
                run["token_usage"] = tokens
            if latency_ms is not None:
                run["steps"][step_index]["latency_ms"] = latency_ms
            _save_to_disk()


def complete_run(
    run_id: str,
    tool_used: str,
    salesforce_id: Optional[str],
    salesforce_url: Optional[str],
    prompt_version: Optional[str] = None,
    tokens: Optional[Dict[str, int]] = None
):
    """Mark a run as completed successfully with optional tracing telemetry."""
    with _lock:
        run = _find(run_id)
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
            _save_to_disk()


def approval_run(run_id: str, effort: str, risk: str):
    """Mark a run as paused awaiting human approval."""
    with _lock:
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

def update_run_for_approval(ticket_id: str, status: str = "running", detail: str = "Manager approval granted, executing Salesforce operation...") -> Optional[str]:
    """Find the awaiting_approval run for this ticket and update it to running."""
    now = time.time()
    with _lock:
        for r in _state().runs:
            if r.get("ticket_id", "").upper() == ticket_id.upper():
                r["status"] = status
                if len(r.get("steps", [])) >= 3:
                    r["steps"][1]["status"] = "completed"
                    r["steps"][1]["detail"] = "Manager approval granted"
                    r["steps"][1]["timestamp"] = now
                    r["steps"][2]["status"] = "running"
                    r["steps"][2]["detail"] = detail
                    r["steps"][2]["timestamp"] = now
                _save_to_disk()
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
    with _lock:
        for r in _state().runs:
            if r.get("ticket_id", "").upper() == ticket_id.upper():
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
                return r
    return None


def fail_run(run_id: str, error: str):
    """Mark a run as failed."""
    with _lock:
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


def get_all_runs(deduplicate_by_ticket: bool = True) -> List[Dict[str, Any]]:
    with _lock:
        _load_from_disk()
        if not deduplicate_by_ticket:
            return [r for r in _state().runs if not is_test_or_obsolete_ticket(r.get("ticket_id"))]

        seen_tickets = set()
        deduped = []
        for r in _state().runs:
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
    with _lock:
        run = _find(run_id)
        if not run:
            _load_from_disk()
            run = _find(run_id)
        return run


def get_run_by_ticket(ticket_id: str) -> Optional[Dict[str, Any]]:
    clean_ticket = (ticket_id or "").upper().strip()
    with _lock:
        _load_from_disk()
        for r in _state().runs:
            if (r.get("ticket_id") or "").upper().strip() == clean_ticket:
                return r
        return None


def register_reconstructed_run(run_data: Dict[str, Any]):
    """Insert a reconstructed run into the store and save."""
    with _lock:
        # Check if already present
        for r in _state().runs:
            if r.get("ticket_id", "").upper() == run_data.get("ticket_id", "").upper():
                return
        _state().runs.insert(0, run_data)
        _save_to_disk()


def fallback_run(
    run_id: str,
    error_category: str,
    reason: str,
    remediation_steps: List[str],
    direct_url: Optional[str] = None
):
    """Mark a run as fallback to human intervention with diagnostic guidance."""
    with _lock:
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


def clear_run_for_ticket(ticket_id: str):
    """Resets historical run data and pending plans for a reset Jira ticket."""
    clean_ticket = (ticket_id or "").strip().upper()
    if not clean_ticket:
        return
    with _lock:
        _load_from_disk()
        _state().pending_plans.pop(clean_ticket, None)
        _state().pending_plans.pop(f"plan_{clean_ticket}", None)
        _state().runs = [r for r in _state().runs if (r.get("ticket_id") or "").strip().upper() != clean_ticket]
        _save_to_disk()
    logger.info(f"[AgentRunStore] Completely cleared runs and plans for ticket {clean_ticket}")

def clear_all_runs():
    """Resets all agent run history from memory and disk."""
    with _lock:
        _state().runs = []
        _state().pending_plans = {}
        _save_to_disk()

def get_performance_statistics() -> Dict[str, Any]:
    """Calculate live AI Autonomous Performance metrics including success, fallbacks, and root-causes."""
    with _lock:
        runs_snapshot = list(_state().runs)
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


def _find(run_id: str) -> Optional[Dict[str, Any]]:
    for r in _state().runs:
        if r.get("run_id") == run_id or r.get("plan_id") == run_id:
            return r
    return None


async def save_pending_plan(plan_id: str, plan_data: Optional[Dict[str, Any]]) -> str:
    """Saves a complex ticket resolution plan awaiting human approval."""
    with _lock:
        if not plan_data:
            clean_key = plan_id.replace("plan_", "").upper().strip()
            _state().pending_plans.pop(clean_key, None)
            _state().pending_plans.pop(plan_id, None)
            for r in _state().runs:
                if (r.get("ticket_id") or "").strip().upper() == clean_key:
                    r["pending_plan"] = None
            _save_to_disk()
            return ""

        issue_key = plan_data.get("issue_key", "").upper()
        now = time.time()

        # Cache in pending plans lookup
        _state().pending_plans[issue_key] = plan_data

        # Check if a run already exists for this ticket
        existing = None
        for r in _state().runs:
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
            _state().runs = [r for r in _state().runs if r is existing or (r.get("ticket_id") or "").strip().upper() != issue_key]
        else:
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
            # Remove any prior duplicate runs for this issue_key
            _state().runs = [r for r in _state().runs if (r.get("ticket_id") or "").strip().upper() != issue_key]
            _state().runs.insert(0, new_run)
            while len(_state().runs) > MAX_RUNS:
                _state().runs.pop()

        _save_to_disk()
    logger.info(f"Saved pending plan {plan_id} for ticket {issue_key} with status awaiting_approval in _state().runs")
    return plan_id


async def set_plan_approved(issue_key: str, approver: str = "", plan_hash: str = ""):
    """Marks a pending plan as APPROVED in agent run store."""
    set_plan_approved_sync(issue_key, approver, plan_hash)


def set_plan_approved_sync(issue_key: str, approver: str = "", plan_hash: str = ""):
    """Synchronously marks a pending plan as APPROVED in agent run store."""
    clean_key = issue_key.upper().strip()
    with _lock:
        if clean_key in _state().pending_plans:
            _state().pending_plans[clean_key]["status"] = "APPROVED"
            if approver:
                _state().pending_plans[clean_key]["approver_email"] = approver
            if plan_hash:
                _state().pending_plans[clean_key]["plan_hash"] = plan_hash

        for r in _state().runs:
            if (r.get("ticket_id") or "").strip().upper() == clean_key:
                r["status"] = "APPROVED"
                r["tool_used"] = f"Approved by {approver or 'Manager'}"
                if "pending_plan" in r and isinstance(r["pending_plan"], dict):
                    r["pending_plan"]["status"] = "APPROVED"
                    if approver:
                        r["pending_plan"]["approver_email"] = approver
                    if plan_hash:
                        r["pending_plan"]["plan_hash"] = plan_hash
        _save_to_disk()
    logger.info(f"[AgentRunStore] Marked plan for {clean_key} as APPROVED by {approver}")


async def get_pending_plan(issue_key: str) -> Optional[Dict[str, Any]]:
    """Retrieves the pending resolution plan for a given issue key."""
    clean_key = issue_key.upper().strip()
    with _lock:
        _load_from_disk()
        if clean_key in _state().pending_plans:
            return _state().pending_plans[clean_key]

        # Look up in persisted runs
        for r in _state().runs:
            if r.get("ticket_id", "").upper() == clean_key:
                if r.get("pending_plan"):
                    return r["pending_plan"]
                if r.get("status") in ["PENDING_APPROVAL", "awaiting_approval", "APPROVED", "APPROVED_EXECUTING"] or "proposed_plan" in r:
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
    clean_key = issue_key.upper()
    now = time.time()

    with _lock:
        if clean_key in _state().pending_plans:
            _state().pending_plans[clean_key]["status"] = "RESOLVED"
            _state().pending_plans[clean_key]["requires_approval"] = False
            _state().pending_plans[clean_key]["execution_results"] = execution_results

        sf_id = (
            execution_results.get("sf_id") or
            execution_results.get("salesforce_id") or
            execution_results.get("id")
        )
        sf_url = execution_results.get("url") or execution_results.get("salesforce_url")

        for r in _state().runs:
            if r.get("ticket_id", "").upper() == clean_key:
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
                _save_to_disk()
                break


async def mark_plan_rejected(issue_key: str, reason: str):
    """Marks the plan as rejected by a human engineer."""
    clean_key = issue_key.upper()
    now = time.time()

    with _lock:
        if clean_key in _state().pending_plans:
            _state().pending_plans[clean_key]["status"] = "REJECTED"
            _state().pending_plans[clean_key]["requires_approval"] = False
            _state().pending_plans[clean_key]["rejection_reason"] = reason

        for r in _state().runs:
            if r.get("ticket_id", "").upper() == clean_key:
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
                _save_to_disk()
                break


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


def get_pending_plan_sync(issue_key: str) -> Optional[Dict[str, Any]]:
    clean_key = issue_key.upper().strip()
    with _lock:
        _load_from_disk()
        return _state().pending_plans.get(clean_key)

agent_run_store = AgentRunStoreFacade()

