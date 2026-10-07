from fastapi import APIRouter, HTTPException, Body
from typing import Dict, Any, List
from app.services.agents import (
    agent_orchestrator,
    nexus_ai_engine,
    sfdc_sync_agent,
    log_sanitizer_agent,
    infra_cert_agent
)
from app.services.jira_service import jira_service
from app.services import agent_run_store as run_store

router = APIRouter(prefix="/agents", tags=["Multi-Agent Orchestration Engine"])

@router.get("", response_model=List[Dict[str, Any]])
async def get_all_agents():
    """Returns telemetry status for all 4 subagents matching frontend specifications."""
    return agent_orchestrator.get_agent_status_summary()

@router.get("/runs", response_model=Dict[str, Any])
async def get_agent_runs():
    """Returns live agent run history from the in-memory run store (newest first)."""
    runs = run_store.get_all_runs()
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
    return run_store.get_performance_statistics()


@router.get("/runs/ticket/{ticket_id}", response_model=Dict[str, Any])
async def get_agent_run_by_ticket(ticket_id: str):
    """Returns the most recent live agent run for a specific Jira ticket, reconstructing from Jira comments if needed."""
    clean_id = ticket_id.upper()
    run = run_store.get_run_by_ticket(clean_id)
    if run:
        return {"found": True, **run}

    from app.services.approval_store import approval_store
    pending = approval_store.get_pending_plan(clean_id)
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

    # Fallback: check if the ticket has an agent resolution comment in Jira
    try:
        jira_issue = await jira_service.get_issue(clean_id)
        fields = jira_issue.get("fields", {})
        status_info = fields.get("status", {})
        status_name = status_info.get("name", "") if isinstance(status_info, dict) else str(status_info)
        
        if status_name.lower() not in ["resolved", "closed", "done"]:
            return {
                "found": False,
                "ticket_id": clean_id,
                "message": f"Ticket {clean_id} is currently {status_name}"
            }

        summary = fields.get("summary", f"Jira Issue {clean_id}")
        priority = fields.get("priority", {}).get("name", "High") if fields.get("priority") else "High"
        comments = fields.get("comment", {}).get("comments", [])

        for c in comments:
            body = c.get("body", "")
            body_text = ""
            if isinstance(body, str):
                body_text = body
            elif isinstance(body, dict):
                import json
                body_text = json.dumps(body)

            if "AI Agent" in body_text or "Salesforce ID" in body_text or "Executed tool" in body_text:
                import re, uuid, time
                tool_match = re.search(r"`([a-zA-Z0-9_]+)`", body_text)
                tool_used = tool_match.group(1) if tool_match else "resolve_missing_field_and_create_record"

                sf_id_match = re.search(r"(?:00Q|500|001|003)[A-Za-z0-9]{12,15}", body_text)
                sf_id = sf_id_match.group(0) if sf_id_match else None

                from app.services.salesforce_service import salesforce_service
                base_url = salesforce_service.base_lightning_url or salesforce_service.base_url or "https://login.salesforce.com"
                sf_url = url_match.group(0) if url_match else (
                    f"{base_url}/lightning/r/Lead/{sf_id}/view" if sf_id else None
                )

                now = time.time()
                reconstructed = {
                    "run_id": str(uuid.uuid4())[:8].upper(),
                    "ticket_id": clean_id,
                    "summary": summary,
                    "priority": priority,
                    "status": "completed",
                    "steps": [
                        {"step": "Ticket Ingestion Agent",   "status": "completed", "detail": f"Fetched Jira issue {clean_id}: {summary[:50]}", "timestamp": now - 25},
                        {"step": "Claude AI Reasoner",        "status": "completed", "detail": f"Claude selected: {tool_used}", "timestamp": now - 20},
                        {"step": "Salesforce Specialist",     "status": "completed", "detail": f"Salesforce ID: {sf_id}", "timestamp": now - 8},
                        {"step": "Jira Comment & Sync Agent", "status": "completed", "detail": "Jira comment posted", "timestamp": now - 2},
                    ],
                    "tool_used": tool_used,
                    "salesforce_id": sf_id,
                    "salesforce_url": sf_url,
                    "error": None,
                    "started_at": now - 25,
                    "finished_at": now - 2,
                    "duration_ms": 23000,
                }
                run_store.register_reconstructed_run(reconstructed)
                return {"found": True, **reconstructed}
    except Exception as e:
        pass

    return {
        "found": False,
        "ticket_id": clean_id,
        "message": f"No agent run recorded for ticket {clean_id} yet"
    }

@router.get("/runs/{run_id}", response_model=Dict[str, Any])
async def get_agent_run(run_id: str):
    """Returns a single agent run by run_id."""
    run = run_store.get_run(run_id.upper())
    if not run:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return run

@router.post("/orchestrate/{issue_key}", response_model=Dict[str, Any])
async def orchestrate_ticket_remediation(issue_key: str):
    """
    Executes Two-Tier Multi-Agent Orchestration (Simple autonomous vs. Complex human-in-the-loop gate).
    """
    try:
        return await agent_orchestrator.process_ticket(issue_key.upper())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Orchestration Failed for {issue_key}: {str(e)}")


@router.post("/queue/process", response_model=Dict[str, Any])
async def process_autonomous_queue():
    """
    Manually triggers an immediate run of the autonomous ticket queue:
    Low/Medium effort tickets are solved autonomously; High-effort tickets pause for Human Approval.
    """
    from app.services.autonomous_scheduler import autonomous_scheduler
    return await autonomous_scheduler.process_queue_once()


@router.get("/queue/status", response_model=Dict[str, Any])
async def get_queue_status():
    """Returns current autonomous queue and background scheduler health & statistics."""
    from app.services.autonomous_scheduler import autonomous_scheduler
    return autonomous_scheduler.get_status()


@router.post("/scheduler/toggle", response_model=Dict[str, Any])
async def toggle_scheduler(payload: Dict[str, Any] = Body(default={})):
    """Enables or pauses the recurring background queue worker loop."""
    from app.services.autonomous_scheduler import autonomous_scheduler
    enable = payload.get("enable")
    new_state = autonomous_scheduler.toggle(enable)
    return {"enabled": new_state, "message": f"Autonomous Scheduler {'enabled' if new_state else 'paused'}"}


@router.post("/data-load/{issue_key}", response_model=Dict[str, Any])
async def load_data_from_jira_ticket(issue_key: str, payload: Dict[str, Any] = Body(default={})):
    """
    Triggers Agent 05 (Salesforce Data Loader Agent).
    Reads a .xlsx/.csv attachment from the Jira ticket, uses Claude to dynamically map headers,
    and bulk-inserts records into the target Salesforce object.
    """
    from app.services.agents.data_loader_agent import data_loader_agent
    override_object = payload.get("target_object")
    return await data_loader_agent.load_from_jira_ticket(issue_key=issue_key.upper(), override_object=override_object)


@router.post("/identity/execute", response_model=Dict[str, Any])
async def execute_identity_task(payload: Dict[str, Any] = Body(...)):
    """
    Triggers Agent 06 (Identity & Access Governance Agent).
    Executes user provisioning (CREATE_USER), password resets, account unlocks, and permission set assignments (ASSIGN_PERM_SET).
    """
    from app.services.agents.identity_access_agent import identity_access_agent
    action = payload.get("action", "CREATE_USER")
    project_id = payload.get("project_id", "Project_Alpha")
    return await identity_access_agent.execute_identity_task(task_action=action, payload=payload, project_id=project_id)


@router.post("/schema/execute", response_model=Dict[str, Any])
async def execute_schema_task(payload: Dict[str, Any] = Body(...)):
    """
    Triggers Agent 07 (App Feature & Schema DDL Agent).
    Executes Tooling API & Metadata API operations for Custom Fields, Custom Objects, Relationships, and Picklists.
    """
    from app.services.agents.schema_admin_agent import schema_admin_agent
    action = payload.get("action", "TOOLING_DDL_FIELD")
    object_name = payload.get("object_name", "Case")
    project_id = payload.get("project_id", "Project_Alpha")
    return await schema_admin_agent.execute_schema_task(task_action=action, object_name=object_name, payload=payload, project_id=project_id)


@router.post("/data-ops/execute", response_model=Dict[str, Any])
async def execute_data_ops_task(payload: Dict[str, Any] = Body(...)):
    """
    Triggers Data Operations Agent.
    Executes single/bulk record creation, modification, and foreign key relationship linking across target data models.
    """
    from app.services.agents.data_ops_agent import data_ops_agent
    action = payload.get("action", "CREATE_RECORD")
    object_name = payload.get("object_name", "Case")
    project_id = payload.get("project_id", "Project_Alpha")
    return await data_ops_agent.execute_data_task(task_action=action, object_name=object_name, payload=payload, project_id=project_id)


@router.post("/log-sanitizer/sanitize", response_model=Dict[str, Any])
async def sanitize_log_payload(payload: Dict[str, Any] = Body(...)):
    """
    Triggers Agent 03 (Log Sanitizer & Auto-Fixer Agent).
    Scrubs PII, credit cards, passwords, and sensitive API tokens from log text before AI prompt ingestion.
    """
    from app.services.agents.log_sanitizer_agent import log_sanitizer_agent
    raw_text = payload.get("text", "") or payload.get("log", "")
    return await log_sanitizer_agent.sanitize_logs(raw_text)


@router.post("/infra-cert/renew", response_model=Dict[str, Any])
async def renew_infrastructure_cert(payload: Dict[str, Any] = Body(default={})):
    """
    Triggers Agent 04 (CertManager & Infrastructure Agent).
    Automates SSL/TLS certificate renewals, DNS ACME challenges, and Kubernetes secret rotations using cryptographic APIs.
    """
    from app.services.agents.infra_cert_agent import infra_cert_agent
    domain = payload.get("domain", "api.forcecloudlabs.com")
    return await infra_cert_agent.inspect_and_renew_cert(domain)


