"""
One-time move of plans, runs and notifications from the old JSON files into Postgres.

Runs at startup in the default tenant, which is the only one those files ever served. A file is
imported only into an empty table: if the shared database already has data, a leftover file on
one machine is older than it. Either way the file is kept, renamed to <name>.migrated.
"""
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.session import SyncSessionLocal
from app.models.db_models import AgentRunLog, ConsoleNotification, PlanApproval, StagedPlan

logger = logging.getLogger("json_state_import")
logger.setLevel(logging.INFO)

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_LOCK_ID = 7_241_002  # any fixed number; keeps two starting servers from importing at once


def _approvals(session: Session, data: Dict[str, Any]) -> int:
    for state, plans in (("pending", data.get("pending_plans")), ("resolved", data.get("resolved_plans"))):
        for ticket, plan in (plans or {}).items():
            session.add(StagedPlan(ticket_id=ticket.upper(), state=state, plan=plan))

    used = {tuple(h) for h in data.get("used_hashes") or [] if isinstance(h, list) and len(h) == 2}
    records = {tuple(k.split(":", 1)): v for k, v in (data.get("approvals") or {}).items() if ":" in k}
    for key in used | records.keys():
        session.add(PlanApproval(
            ticket_id=key[0].upper(), plan_hash=key[1], record=records.get(key), consumed=key in used
        ))
    return len(session.new)


def _runs(session: Session, data: Any) -> int:
    seen = set()
    for position, run in enumerate(data):  # newest first
        ticket = (run.get("ticket_id") or "").strip().upper()
        if not run.get("run_id") or run["run_id"] in seen or (ticket and ticket in seen):
            continue
        seen.update({run["run_id"], ticket})
        started = float(run.get("started_at") or time.time() - position)
        session.add(AgentRunLog(
            run_id=run["run_id"], ticket_id=ticket, plan_id=run.get("plan_id"), run=run,
            created_at=datetime.fromtimestamp(started, timezone.utc),
        ))
    return len(session.new)


def _notifications(session: Session, data: Any) -> int:
    seen = set()
    for n in data:
        # The old ids were only unique to the second, so two people's notices could share one.
        base = n.get("id") or "notif"
        notif_id, copy = base, 2
        while notif_id in seen:
            notif_id, copy = f"{base}-{copy}", copy + 1
        seen.add(notif_id)
        session.add(ConsoleNotification(
            id=notif_id, ticket_id=n.get("ticketId") or n.get("ticket_id") or "",
            notif_type=n.get("type") or "", recipient_email=n.get("recipientEmail") or None,
            unread=bool(n.get("unread")), timestamp=float(n.get("timestamp") or 0),
            data={**n, "id": notif_id},
        ))
    return len(session.new)


def _import(name: str, load: Callable[[Session, Any], int], *models) -> None:
    path = DATA_DIR / name
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        with SyncSessionLocal() as session:
            session.execute(text(f"SELECT pg_advisory_xact_lock({_LOCK_ID})"))
            if any(session.execute(select(model).limit(1)).first() for model in models):
                logger.info(f"[Import] The database already has this data; {name} was not imported.")
            else:
                count = load(session, data)
                session.commit()
                logger.info(f"[Import] Moved {count} record(s) from {name} into the database.")
        path.replace(path.with_name(f"{name}.migrated"))
    except Exception as e:
        logger.error(f"[Import] Could not import {name}; the file is left as it was: {e}", exc_info=True)


def import_json_state() -> None:
    _import("approval_store.json", _approvals, StagedPlan, PlanApproval)
    _import("agent_runs.json", _runs, AgentRunLog)
    _import("notifications.json", _notifications, ConsoleNotification)
