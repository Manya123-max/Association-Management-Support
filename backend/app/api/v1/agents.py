from fastapi import APIRouter, HTTPException, Body, Depends
from typing import Dict, Any, List
from app.core.blocking import run_blocking
from app.core.auth import get_current_user, require_role
from app.services.agents import (
    agent_orchestrator,
    nexus_ai_engine,
    sfdc_sync_agent,
    log_sanitizer_agent,
    infra_cert_agent
)
from app.services.jira_service import jira_service
from app.services import agent_run_store as run_store

router = APIRouter(prefix="/agents", tags=["Multi-Agent Orchestration Engine"], dependencies=[Depends(get_current_user)])

@router.get("", response_model=List[Dict[str, Any]])
async def get_all_agents():
    """Returns telemetry status for all subagents matching frontend specifications."""
    return await run_blocking(agent_orchestrator.get_agent_status_summary)

@router.get("/runs", response_model=Dict[str, Any])
async def get_agent_runs():
    """Returns live agent run history from the in-memory run store (newest first)."""
    runs = await run_blocking(run_store.get_all_runs)
    total = len(runs)
    completed = sum(1 for r in runs if r.get("status") == "completed")
    running = sum(1 for r in runs if r.get("status") == "running")
    failed = sum(1 for r in runs if r.get("status") in ["error", "failed"])
    fallbacks = sum(1 for r in runs if r.get("status") == "fallback_to_human")
    awaiting = sum(1 for r in runs if r.get("status") in ["awaiting_approval", "PENDING_APPROVAL"])
    return {
        "total": total,
        "completed": completed,
        "running": running,
        "failed": failed,
        "fallbacks": fallbacks,
        "awaiting_approval": awaiting,
        "runs": runs
    }

@router.get("/performance", response_model=Dict[str, Any])
async def get_autonomous_performance():
    """Returns live AI Autonomous Performance telemetry, success rate, fallback breakdown, and human guidance."""
    return await run_blocking(run_store.get_performance_statistics)

@router.get("/runs/ticket/{ticket_id}", response_model=Dict[str, Any])
async def get_agent_run_by_ticket(ticket_id: str):
    """Returns the most recent live agent run for a specific Jira ticket."""
    clean_id = ticket_id.upper()
    run = await run_blocking(run_store.get_run_by_ticket, clean_id)
    if run:
        return {"found": True, **run}

    from app.services.approval_store import approval_store
    pending = await run_blocking(approval_store.get_pending_plan, clean_id)
    if pending:
        return {
            "found": True,
            "run_id": f"plan_{clean_id}",
            "ticket_id": clean_id,
            "summary": pending.get("raw_ticket", {}).get("summary") or f"Ticket {clean_id}",
            "status": "awaiting_approval",
            "proposed_plan": pending.get("proposed_plan", []),
            "classification": pending.get("classification", {}),
            "tool_used": "Awaiting Human Approval"
        }

    return {
        "found": False,
        "ticket_id": clean_id,
        "message": f"No agent run recorded for ticket {clean_id} yet"
    }

@router.get("/runs/{run_id}", response_model=Dict[str, Any])
async def get_agent_run(run_id: str):
    """Returns a single agent run by run_id."""
    run = await run_blocking(run_store.get_run, run_id.upper())
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return run

@router.post("/orchestrate/{issue_key}", response_model=Dict[str, Any])
async def orchestrate_ticket_remediation(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """Executes Multi-Agent Orchestration."""
    try:
        return await agent_orchestrator.process_ticket(issue_key.upper())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Orchestration Failed for {issue_key}: {str(e)}")

@router.post("/queue/process", response_model=Dict[str, Any])
async def process_autonomous_queue(current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))):
    """Manually triggers an immediate run of the autonomous ticket queue."""
    from app.services.autonomous_scheduler import autonomous_scheduler
    return await autonomous_scheduler.process_queue_once()

@router.get("/queue/status", response_model=Dict[str, Any])
async def get_queue_status():
    """Returns current autonomous queue and background scheduler health & statistics."""
    from app.services.autonomous_scheduler import autonomous_scheduler
    return autonomous_scheduler.get_status()

@router.post("/scheduler/toggle", response_model=Dict[str, Any])
async def toggle_scheduler(
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["admin"]))
):
    """Enables or pauses the recurring background queue worker loop."""
    from app.services.autonomous_scheduler import autonomous_scheduler
    enable = payload.get("enable")
    new_state = autonomous_scheduler.toggle(enable)
    return {"enabled": new_state, "message": f"Autonomous Scheduler {'enabled' if new_state else 'paused'}"}

@router.post("/log-sanitizer/sanitize", response_model=Dict[str, Any])
async def sanitize_log_payload(
    payload: Dict[str, Any] = Body(...),
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """Scrubs PII and sensitive tokens from log text."""
    from app.services.agents.log_sanitizer_agent import log_sanitizer_agent
    raw_text = payload.get("text", "") or payload.get("log", "")
    return await log_sanitizer_agent.sanitize_logs(raw_text)
