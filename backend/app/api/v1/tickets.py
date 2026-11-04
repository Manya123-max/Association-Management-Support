import logging
from fastapi import APIRouter, HTTPException, Body, Depends, status
from typing import Dict, Any, List, Optional
from app.config import settings
from app.core.auth import get_current_user, require_role
from app.services.jira_service import jira_service
from app.services.agent_run_store import agent_run_store
from app.services.approval_store import approval_store
from app.services.notification_service import notification_service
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
    Returns plan_exists: False if no plan is currently staged.
    """
    clean_key = issue_key.upper().strip()
    plan = approval_store.get_pending_plan(clean_key)
    if not plan:
        persisted = await agent_run_store.get_pending_plan(clean_key)
        if persisted:
            status_p = str(persisted.get("status", "")).upper()
            if status_p not in ["PENDING_APPROVAL", "AWAITING_APPROVAL"] or persisted.get("requires_approval") is False:
                plan_copy = dict(persisted)
                plan_copy["plan_exists"] = True
                plan_copy["requires_approval"] = False
                return plan_copy
            if persisted.get("operations") or persisted.get("proposed_plan"):
                try:
                    approval_store.stage_pending_plan(clean_key, persisted)
                    plan = approval_store.get_pending_plan(clean_key)
                except Exception as e:
                    logger.warning(f"Could not restore staged plan from agent_run_store for {clean_key}: {e}")

    if not plan:
        return {
            "plan_exists": False,
            "status": "NO_PLAN",
            "issue_key": clean_key,
            "detail": f"No staged pending plan found for ticket {clean_key}."
        }
    if isinstance(plan, dict):
        plan_copy = dict(plan)
        plan_copy["plan_exists"] = True
        return plan_copy
    return {"plan_exists": True, "plan": plan}

@router.get("/{issue_key}/pending-plan", response_model=Dict[str, Any])
async def get_ticket_pending_plan(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Returns { plan_hash, plan_summary, proposed_steps, operations, tier }
    for the pending plan so the frontend can display and submit it correctly.
    """
    clean_key = issue_key.upper().strip()
    plan = approval_store.get_pending_plan(clean_key)
    if not plan:
        persisted = await agent_run_store.get_pending_plan(clean_key)
        if persisted and (persisted.get("operations") or persisted.get("proposed_plan")):
            try:
                approval_store.stage_pending_plan(clean_key, persisted)
                plan = approval_store.get_pending_plan(clean_key)
            except Exception as e:
                logger.warning(f"Could not restore plan from agent_run_store for {clean_key}: {e}")

    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No pending plan found for ticket {clean_key}."
        )

    summary_text = plan.get("summary_notes") or plan.get("security_warning") or f"Resolution Plan for {clean_key}"
    proposed_steps = plan.get("proposed_steps") or plan.get("proposed_plan") or plan.get("operations") or []

    return {
        "issue_key": clean_key,
        "plan_hash": plan.get("plan_hash", ""),
        "plan_summary": summary_text,
        "proposed_steps": proposed_steps,
        "operations": plan.get("operations") or proposed_steps,
        "tier": plan.get("tier", "L2"),
        "status": plan.get("status", "PENDING_APPROVAL")
    }

@router.post("/approve", response_model=Dict[str, Any])
async def approve_and_execute_plan_body(
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """
    Accepts issue_key and plan_hash in request body and executes approval.
    """
    issue_key = payload.get("issue_key") or payload.get("ticket_id") or payload.get("key")
    if not issue_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="issue_key is required in request body"
        )
    return await approve_and_execute_plan(issue_key=str(issue_key), payload=payload, current_user=current_user)

@router.post("/{issue_key}/approve", response_model=Dict[str, Any])
async def approve_and_execute_plan(
    issue_key: str,
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """
    Called when an authorized approver/admin approves a pending resolution plan.
    """
    clean_key = issue_key.upper().strip()
    client_plan_hash = payload.get("plan_hash", "").strip()

    reviewer_id = current_user.get("id")
    reviewer_email = current_user.get("email")

    staged_plan = approval_store.get_pending_plan(clean_key)
    if not staged_plan:
        persisted = await agent_run_store.get_pending_plan(clean_key)
        if persisted and (persisted.get("operations") or persisted.get("proposed_plan")):
            try:
                approval_store.stage_pending_plan(clean_key, persisted)
                staged_plan = approval_store.get_pending_plan(clean_key)
            except Exception as e:
                logger.warning(f"Could not restore plan from agent_run_store for {clean_key}: {e}")

    if not staged_plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No staged pending plan found for ticket {clean_key}."
        )

    if not client_plan_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="plan_hash is required"
        )

    # Record approval (validates hash & self-approval, sets status APPROVED_EXECUTING)
    approval_rec = approval_store.record_approval(
        issue_key=clean_key,
        reviewer_id=reviewer_id,
        reviewer_email=reviewer_email,
        client_plan_hash=client_plan_hash
    )
    agent_run_store.set_plan_approved_sync(clean_key, reviewer_email, client_plan_hash)
    
    from app.services.policy import set_execution_context
    set_execution_context(actor="coordinator", approver=reviewer_email)

    # Execute approved plan through orchestrator
    exec_result = await agent_orchestrator.execute_approved_plan(staged_plan)

    # Perform Readback Verification (must be explicitly True)
    is_success = bool(exec_result.get("success", False))
    is_verified = bool(exec_result.get("verified", False))
    if "readback" in exec_result:
        is_verified = bool(exec_result["readback"].get("verified", False))

    # Update lifecycle state in approval_store
    approval_store.mark_execution_result(clean_key, verified=(is_success and is_verified), exec_result=exec_result)

    if is_success and is_verified:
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
            "error": f"Execution failed / unverified: {err_reason}"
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
            ticket_obj.status_category = "in_progress"
            ticket_obj.salesforce_case_id = None
            ticket_obj.salesforce_url = None
            ticket_obj.jira_updated_at = utc_now()
            ticket_obj.synced_at = utc_now()
            await session.commit()

    agent_run_store.clear_run_for_ticket(clean_key)
    approval_store.clear_ticket(clean_key)
    notification_service.clear_ticket_notifications(clean_key)
    jira_service.invalidate_cache(clean_key)
    jira_service.invalidate_cache()

    try:
        from app.api.v1.events import broadcast_event
        broadcast_event("ticket_updated", {
            "ticket_id": clean_key,
            "issue_key": clean_key,
            "status": "In Progress"
        })
    except Exception as e:
        logger.warning(f"Could not broadcast reset event for {clean_key}: {e}")

    return {"status": "success", "issue_key": clean_key, "message": f"Ticket {clean_key} reset to In Progress"}


@router.get("/playbooks", response_model=Dict[str, Any])
async def list_operational_playbooks(
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Lists all active verified operational playbooks."""
    from app.services.playbook_service import playbook_service
    pbs = playbook_service.list_playbooks()
    return {"status": "success", "total": len(pbs), "playbooks": pbs}


@router.get("/playbooks/{playbook_id}", response_model=Dict[str, Any])
async def get_operational_playbook(
    playbook_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieves a single verified operational playbook definition."""
    from app.services.playbook_service import playbook_service
    pb = playbook_service.get_playbook(playbook_id)
    if not pb:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Playbook {playbook_id} not found."
        )
    return {"status": "success", "playbook": pb.model_dump()}


@router.get("/{issue_key}/guidance", response_model=Dict[str, Any])
async def get_ticket_resolution_guidance(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Deterministically assembles multi-store Resolution Guidance:
    Playbooks, Required Tools, Object Permissions, Approver Roles,
    and Historical Turnaround Statistics.
    """
    clean_key = issue_key.upper().strip()
    from app.services.guidance.resolution_guidance_service import resolution_guidance_service
    
    ticket_data = {}
    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key)
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_data = {
                "summary": ticket_obj.summary,
                "description": ticket_obj.description,
                "task_category": ticket_obj.issue_type or "General Support",
                "priority": ticket_obj.priority
            }

    guidance = await resolution_guidance_service.get_guidance(clean_key, ticket_data)
    return guidance.model_dump()


@router.get("/{issue_key}/manual-guide", response_model=Dict[str, Any])
async def get_ticket_manual_guide(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    On-demand plain-language Solution Guide (Human Manual):
    Step-by-step instructions for an engineer to resolve the ticket manually
    without running the autonomous agent.
    """
    clean_key = issue_key.upper().strip()
    from app.services.plain_guidance_service import plain_guidance_service

    ticket_data = {}
    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key)
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_data = {
                "summary": ticket_obj.summary,
                "description": ticket_obj.description,
                "task_category": ticket_obj.issue_type or "General Support",
                "priority": ticket_obj.priority
            }

    manual_guide = await plain_guidance_service.get_manual_guide(clean_key, ticket_data)
    return manual_guide
