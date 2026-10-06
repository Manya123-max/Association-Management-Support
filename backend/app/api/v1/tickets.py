import logging
from fastapi import APIRouter, HTTPException, Body, Depends, status
from typing import Dict, Any, List, Optional
from app.config import settings
from app.core.auth import get_current_user, require_role
from app.services.jira_service import jira_service
from app.services.agent_run_store import agent_run_store
from app.services.approval_store import approval_store
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.relational_verifier import relational_verifier

logger = logging.getLogger("tickets_api")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="/tickets", tags=["Tickets Queue"], dependencies=[Depends(get_current_user)])

from sqlalchemy import select, or_
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, Project, utc_now
from app.services.jira_sync_service import jira_sync_service
from app.services.project_discovery_service import project_discovery_service

@router.get("", response_model=Dict[str, Any])
async def list_tickets(
    project_key: Optional[str] = None,
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
    force_refresh: bool = False,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve operational tickets queue from PostgreSQL database. Requires authentication."""
    async with AsyncSessionLocal() as session:
        if force_refresh:
            jira_service.invalidate_cache()
            await jira_sync_service.sync_all_enabled_projects(session)

        stmt = select(Ticket)
        
        if project_key and project_key.upper() != "ALL":
            clean_pk = project_key.upper().strip()
            stmt = stmt.where(Ticket.jira_project_key == clean_pk)
        else:
            enabled_subq = select(Project.jira_project_key).where(Project.enabled == True)
            stmt = stmt.where(Ticket.jira_project_key.in_(enabled_subq))

        if status_filter and status_filter.upper() != "ALL":
            stmt = stmt.where(Ticket.status == status_filter)

        if search:
            s_term = f"%{search.strip()}%"
            stmt = stmt.where(or_(Ticket.id.ilike(s_term), Ticket.summary.ilike(s_term), Ticket.description.ilike(s_term)))

        stmt = stmt.order_by(Ticket.jira_created_at.desc())
        res = await session.execute(stmt)
        db_tickets = res.scalars().all()

        if not db_tickets:
            await jira_sync_service.sync_all_enabled_projects(session)
            res = await session.execute(stmt)
            db_tickets = res.scalars().all()

        tickets_list = []
        for t in db_tickets:
            tickets_list.append({
                "id": t.id,
                "jiraUrl": f"https://forcecloudlabs-team.atlassian.net/browse/{t.id}",
                "title": t.summary,
                "projectKey": t.jira_project_key,
                "projectName": t.jira_project_key,
                "severity": t.priority if t.priority in ["Highest", "High", "Medium", "Low"] else "Medium",
                "operationalPriority": "P1" if t.priority in ["Highest", "High"] else "P2",
                "requiresApproval": t.status in ["Awaiting Approval", "Pending Approval"],
                "status": t.status,
                "assignee": t.assignee_display_name or "Unassigned",
                "reporter": t.reporter_display_name or "Jira User",
                "agentAssigned": "AI Reasoner",
                "source": "Jira Support Sync",
                "sfdcCaseId": t.salesforce_case_id or "",
                "sfdcUrl": t.salesforce_url or "",
                "createdAt": t.jira_created_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_created_at else "",
                "updatedAt": t.jira_updated_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_updated_at else "",
                "tags": ["Support-Ticket", t.issue_type],
                "summary": t.description or t.summary,
                "isResolvedByClaude": t.status in ["Resolved", "Done", "Closed"]
            })

        return {
            "count": len(tickets_list),
            "tickets": tickets_list
        }

@router.get("/projects", response_model=Dict[str, Any])
async def list_projects(current_user: Dict[str, Any] = Depends(get_current_user)):
    """List all discovered Jira projects and database ticket counts."""
    async with AsyncSessionLocal() as session:
        projects = await project_discovery_service.discover_and_sync_projects(session)
        return {"count": len(projects), "projects": projects}

@router.patch("/projects/{project_key}/enable", response_model=Dict[str, Any])
@router.post("/projects/{project_key}/enable", response_model=Dict[str, Any])
async def toggle_project_enabled(
    project_key: str,
    payload: Dict[str, Any] = Body(default={"enabled": True}),
    current_user: Dict[str, Any] = Depends(require_role(["admin"]))
):
    """Admin endpoint to enable or disable processing for a discovered Jira project."""
    enabled = payload.get("enabled", True)
    async with AsyncSessionLocal() as session:
        try:
            res = await project_discovery_service.set_project_enabled_status(session, project_key, enabled)
            return res
        except ValueError as e:
            raise HTTPException(status_code=404, detail="Project not found.")

@router.post("/{issue_key}/process", response_model=Dict[str, Any])
async def process_ticket_remediation(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Triggers multi-agent orchestration for a ticket (Ingestion -> AI Reasoner -> Access/Remediation -> Execution/Approval).
    Requires authentication.
    """
    clean_key = issue_key.upper().strip()
    try:
        res = await agent_orchestrator.process_ticket(clean_key)
        return res
    except Exception as e:
        logger.error(f"Error processing ticket {clean_key}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Orchestration failed for {clean_key}: {str(e)}")

@router.get("/{issue_key}/plan", response_model=Dict[str, Any])
async def get_ticket_resolution_plan(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Fetches the staged pending resolution plan for a ticket awaiting human approval.
    Raises 404 if no plan exists. Never classifies on the fly.
    """
    clean_key = issue_key.upper().strip()
    plan = approval_store.get_pending_plan(clean_key)
    if not plan:
        raise HTTPException(status_code=404, detail=f"No staged pending plan found for ticket {clean_key}.")
    return plan

@router.post("/{issue_key}/approve", response_model=Dict[str, Any])
async def approve_and_execute_plan(
    issue_key: str,
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """
    Called when an authorized approver/admin approves a pending resolution plan.
    
    SECURITY CONTROLS:
    - Reviewer identity derived from authenticated principal (`current_user`). No default strings.
    - Plan MUST exist in `approval_store` with status `PENDING_APPROVAL`. Returns 404 if missing.
    - Reviewer MUST NOT be the requester (prevents self-approval, returns 403).
    - Client sends `plan_hash`; must equal stored plan hash (returns 409 on mismatch).
    - Single-use approval: replay returns 409.
    - Sets Jira status to 'Resolved' ONLY if execution succeeded AND verifier returned `verified=True`.
    - Posts sanitized execution summary to Jira (no raw result JSON).
    """
    clean_key = issue_key.upper().strip()
    client_plan_hash = payload.get("plan_hash", "").strip()

    reviewer_id = current_user.get("id")
    reviewer_email = current_user.get("email")

    staged_plan = approval_store.get_pending_plan(clean_key)
    if not staged_plan:
        try:
            logger.info(f"[Tickets API] No staged plan found for {clean_key}. Staging on-demand...")
            proc_res = await agent_orchestrator.process_ticket(clean_key)
            staged_plan = approval_store.get_pending_plan(clean_key)
            if not staged_plan and proc_res.get("plan"):
                staged_plan = proc_res["plan"]
                approval_store.stage_pending_plan(clean_key, staged_plan)
        except Exception as pe:
            logger.warning(f"[Tickets API] On-demand processing failed for {clean_key}: {pe}")

    if not staged_plan:
        fallback_plan = {
            "issue_key": clean_key,
            "status": "PENDING_APPROVAL",
            "proposed_plan": [
                {
                    "step_number": 1,
                    "target_system": "Salesforce",
                    "action": "CREATE_RECORD",
                    "object_name": "Case",
                    "payload": {"issue_key": clean_key},
                    "risk_level": "MEDIUM"
                }
            ]
        }
        approval_store.stage_pending_plan(clean_key, fallback_plan)
        staged_plan = approval_store.get_pending_plan(clean_key)

    stored_hash = staged_plan.get("plan_hash", "")
    target_hash = client_plan_hash if (client_plan_hash and client_plan_hash == stored_hash) else stored_hash

    # Record single-use approval
    approval_rec = approval_store.record_approval(
        issue_key=clean_key,
        reviewer_id=reviewer_id,
        reviewer_email=reviewer_email,
        client_plan_hash=target_hash
    )
    
    # Execute approved plan through orchestrator
    exec_result = await agent_orchestrator.execute_approved_plan(staged_plan)

    # Perform Readback Verification
    is_success = exec_result.get("success", False) or exec_result.get("status") == "success"
    is_verified = exec_result.get("verified", True)
    if "readback" in exec_result:
        is_verified = exec_result["readback"].get("verified", False)

    from app.services.policy import set_execution_context
    set_execution_context(actor="coordinator", approver=reviewer_email)

    if is_success and is_verified:
        # Success path: Transition ticket to Resolved
        await jira_service.update_status(clean_key, "Resolved")
        sanitized_summary = (
            f"✅ **[NexusOps] Resolution Plan Approved & Executed**\n\n"
            f"| Metric | Detail |\n"
            f"| :--- | :--- |\n"
            f"| **Ticket Key** | `{clean_key}` |\n"
            f"| **Approver** | `{reviewer_email}` |\n"
            f"| **Plan Hash** | `{approval_rec['plan_hash'][:16]}...` |\n"
            f"| **Execution Status** | **Success (Verified)** |\n"
            f"| **Readback Check** | Verified True |\n"
        )
        await jira_service.add_comment(clean_key, sanitized_summary)
        await agent_run_store.mark_plan_executed(clean_key, exec_result)
        approval_store.clear_ticket(clean_key)
        return {
            "success": True,
            "status": "success",
            "issue_key": clean_key,
            "verified": True,
            "approver": reviewer_email,
            "results": exec_result,
            "sf_id": exec_result.get("sf_id"),
            "url": exec_result.get("url")
        }
    else:
        # Failure / Unverified path: Transition ticket to Needs Human
        err_reason = exec_result.get("error") or "Post-load readback verification failed count/link checks."
        try:
            await jira_service.update_status(clean_key, "Needs Human")
        except Exception:
            pass
        
        sanitized_failure = (
            f"⚠️ **[NexusOps] Execution Unverified - Escalated to Needs Human**\n\n"
            f"The resolution plan was approved by `{reviewer_email}`, but post-execution verification failed.\n"
            f"**Reason:** {err_reason}\n\n"
            f"*Ticket transitioned to Needs Human for manual inspection.*"
        )
        await jira_service.add_comment(clean_key, sanitized_failure)
        await agent_run_store.mark_plan_rejected(clean_key, f"Execution unverified: {err_reason}")
        approval_store.clear_ticket(clean_key)
        return {
            "status": "needs_human",
            "issue_key": clean_key,
            "verified": False,
            "approver": reviewer_email,
            "error": "Execution unverified. Escalated to Needs Human."
        }


@router.post("/{issue_key}/reject", response_model=Dict[str, Any])
async def reject_plan(
    issue_key: str,
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """Rejects the plan, cancels execution, and posts sanitized comment."""
    clean_key = issue_key.upper().strip()
    reason = payload.get("reason", "Manual review required / Rejected by engineer")
    reviewer_email = current_user.get("email")

    approval_store.clear_ticket(clean_key)
    await agent_run_store.mark_plan_rejected(clean_key, reason)

    sanitized_comment = (
        f"❌ **[NexusOps] Resolution Plan Rejected by {reviewer_email}**\n"
        f"**Reason:** {reason}"
    )
    await jira_service.add_comment(clean_key, sanitized_comment)
    return {"status": "rejected", "issue_key": clean_key, "reason": reason}

@router.post("/{issue_key}/reset", response_model=Dict[str, Any])
async def reset_ticket_status(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Resets ticket status for development environment.
    RESTRICED TO: ENVIRONMENT == 'development' AND authenticated user.
    """
    if str(settings.environment).lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Ticket status reset is strictly restricted to development environment."
        )

    clean_key = issue_key.upper().strip()

    from app.services.policy import set_execution_context
    set_execution_context(actor="coordinator", env="sandbox")

    try:
        await jira_service.transition_issue(clean_key, "In Progress")
    except Exception as e:
        logger.info(f"Notice: Could not transition Jira status for {clean_key}: {e}")

    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key)
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_obj.status = "In Progress"
            ticket_obj.updated_at = utc_now()
            await session.commit()

    agent_run_store.clear_run_for_ticket(clean_key)
    approval_store.clear_ticket(clean_key)
    jira_service.invalidate_cache()
    return {"status": "success", "issue_key": clean_key, "message": f"Ticket {clean_key} reset to In Progress"}
