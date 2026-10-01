from fastapi import APIRouter, HTTPException, Body
from typing import Dict, Any, List, Optional
from app.services.jira_service import jira_service
from app.services.agent_run_store import agent_run_store
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.agents.ticket_classifier import ticket_classifier

router = APIRouter(prefix="/tickets", tags=["Tickets Queue"])

from sqlalchemy import select, or_
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, Project
from app.services.jira_sync_service import jira_sync_service
from app.services.project_discovery_service import project_discovery_service

@router.get("", response_model=Dict[str, Any])
async def list_tickets(project_key: Optional[str] = None, status: Optional[str] = None, search: Optional[str] = None, force_refresh: bool = False):
    """Retrieve operational tickets queue from PostgreSQL database (filtered by project_key, status, search)."""
    async with AsyncSessionLocal() as session:
        if force_refresh:
            jira_service.invalidate_cache()
            await jira_sync_service.sync_all_enabled_projects(session)

        stmt = select(Ticket)
        
        # Filter by project_key
        if project_key and project_key.upper() != "ALL":
            clean_pk = project_key.upper().strip()
            stmt = stmt.where(Ticket.jira_project_key == clean_pk)
        else:
            # By default only include tickets from enabled projects
            enabled_subq = select(Project.jira_project_key).where(Project.enabled == True)
            stmt = stmt.where(Ticket.jira_project_key.in_(enabled_subq))

        # Filter by status
        if status and status.upper() != "ALL":
            stmt = stmt.where(Ticket.status == status)

        # Filter by search
        if search:
            s_term = f"%{search.strip()}%"
            stmt = stmt.where(or_(Ticket.id.ilike(s_term), Ticket.summary.ilike(s_term), Ticket.description.ilike(s_term)))

        stmt = stmt.order_by(Ticket.jira_created_at.desc())
        res = await session.execute(stmt)
        db_tickets = res.scalars().all()

        # If DB is empty, run sync for enabled projects automatically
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

@router.post("/projects/{project_key}/backfill", response_model=Dict[str, Any])
async def backfill_project_tickets(project_key: str):
    """Trigger manual ticket backfill for an enabled Jira project."""
    async with AsyncSessionLocal() as session:
        try:
            result = await jira_sync_service.backfill_project(session, project_key)
            return result
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))

@router.post("/refresh-cache", response_model=Dict[str, Any])
async def refresh_tickets_cache():
    """Flushes backend ticket caches and triggers incremental sync across all enabled projects."""
    jira_service.invalidate_cache()
    async with AsyncSessionLocal() as session:
        sync_results = await jira_sync_service.sync_all_enabled_projects(session)
    return {"status": "success", "message": "Ticket cache invalidated and incremental sync completed.", "sync_results": sync_results}



@router.get("/projects", response_model=Dict[str, Any])
async def list_projects():
    """List all discovered Jira projects, their enabled status, and database ticket counts."""
    async with AsyncSessionLocal() as session:
        projects = await project_discovery_service.discover_and_sync_projects(session)
        return {
            "count": len(projects),
            "projects": projects
        }

@router.patch("/projects/{project_key}/enable", response_model=Dict[str, Any])
@router.post("/projects/{project_key}/enable", response_model=Dict[str, Any])
async def toggle_project_enabled(project_key: str, payload: Dict[str, Any] = Body(default={"enabled": True})):
    """Admin endpoint to enable or disable processing for a discovered Jira project."""
    enabled = payload.get("enabled", True)
    async with AsyncSessionLocal() as session:
        try:
            res = await project_discovery_service.set_project_enabled_status(session, project_key, enabled)
            return res
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))



@router.get("/{issue_key}/plan", response_model=Dict[str, Any])
async def get_ticket_resolution_plan(issue_key: str):
    """
    Fetches the pending resolution plan for a ticket awaiting human approval.
    If no plan is yet staged, classifies the ticket on the fly to return proposed steps.
    """
    clean_key = issue_key.upper()
    plan = await agent_run_store.get_pending_plan(clean_key)
    if plan:
        return plan

    try:
        ticket = await jira_service.get_issue(clean_key)
        classification = await ticket_classifier.classify(ticket)
        classification_dict = classification.model_dump() if hasattr(classification, "model_dump") else classification.dict()
        proposed_steps_dict = [
            step.model_dump() if hasattr(step, "model_dump") else step.dict()
            for step in (classification.proposed_plan or [])
        ]
        return {
            "issue_key": clean_key,
            "status": "PENDING_APPROVAL" if classification.is_complex else "AUTO_READY",
            "classification": classification_dict,
            "proposed_plan": proposed_steps_dict,
            "raw_ticket": ticket
        }
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Could not retrieve plan for {clean_key}: {str(e)}")

@router.post("/{issue_key}/process", response_model=Dict[str, Any])
async def process_ticket_orchestration(issue_key: str):
    """
    Triggers Two-Tier Architecture classification and execution:
    - Simple tickets execute autonomously and resolve in Jira.
    - Complex tickets are gated in PENDING_APPROVAL awaiting human sign-off.
    """
    try:
        return await agent_orchestrator.process_ticket(issue_key.upper())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to process ticket {issue_key}: {str(e)}")

@router.post("/{issue_key}/approve", response_model=Dict[str, Any])
async def approve_and_execute_plan(issue_key: str, payload: Dict[str, Any] = Body(default={})):
    """
    Called when an engineer clicks 'Approve & Execute Resolution' in the workspace.
    Executes the validated steps against Salesforce, verifies outputs, and resolves Jira.
    """
    clean_key = issue_key.upper()
    reviewer = payload.get("reviewer", "L2_Engineer")

    plan = await agent_run_store.get_pending_plan(clean_key)
    if not plan or plan.get("status") != "PENDING_APPROVAL":
        # Check if we can dynamically synthesize the pending plan for approval
        try:
            ticket = await jira_service.get_issue(clean_key)
            classification = await ticket_classifier.classify(ticket)
            classification_dict = classification.model_dump() if hasattr(classification, "model_dump") else classification.dict()
            proposed_steps_dict = [
                step.model_dump() if hasattr(step, "model_dump") else step.dict()
                for step in (classification.proposed_plan or [])
            ]
            plan = {
                "issue_key": clean_key,
                "status": "PENDING_APPROVAL",
                "classification": classification_dict,
                "proposed_plan": proposed_steps_dict,
                "raw_ticket": ticket
            }
        except Exception:
            raise HTTPException(status_code=400, detail=f"No pending plan found for ticket {clean_key}.")

    # Execute approved plan steps
    execution_results = await agent_orchestrator.execute_approved_plan(plan)

    # Mark resolved in Jira
    await jira_service.update_status(clean_key, "Resolved")
    await jira_service.add_comment(
        clean_key,
        f"✅ **Resolution Plan Approved & Executed by {reviewer}**\n\n"
        f"**Salesforce Results:**\n```json\n{execution_results}\n```"
    )
    await agent_run_store.mark_plan_executed(clean_key, execution_results)
    return {"status": "success", "issue_key": clean_key, "results": execution_results}

@router.post("/{issue_key}/reject", response_model=Dict[str, Any])
async def reject_plan(issue_key: str, payload: Dict[str, Any] = Body(default={})):
    """Rejects the plan, cancels execution, and leaves ticket open for manual handling."""
    clean_key = issue_key.upper()
    reason = payload.get("reason", "Manual review required / Rejected by engineer")
    reviewer = payload.get("reviewer", "L2_Engineer")

    await agent_run_store.mark_plan_rejected(clean_key, reason)
    await jira_service.add_comment(
        clean_key,
        f"❌ **Resolution Plan Rejected by {reviewer}**\n**Reason:** {reason}"
    )
    return {"status": "rejected", "issue_key": clean_key, "reason": reason}

@router.post("/{issue_key}/reset", response_model=Dict[str, Any])
async def reset_ticket_status(issue_key: str):
    """Resets ticket status to 'In Progress' in Jira and purges stored agent run history for live demos."""
    from app.services.notification_service import notification_service
    clean_key = issue_key.upper()
    try:
        await jira_service.transition_issue(clean_key, "In Progress")
    except Exception as e:
        print(f"Notice: Could not transition Jira status for {clean_key}: {e}")
    agent_run_store.clear_run_for_ticket(clean_key)
    notification_service.clear_ticket_notifications(clean_key)
    jira_service.invalidate_cache()
    return {"status": "success", "issue_key": clean_key, "message": f"Ticket {clean_key} reset to In Progress"}
