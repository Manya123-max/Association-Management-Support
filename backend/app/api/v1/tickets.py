from fastapi import APIRouter, HTTPException, Body
from typing import Dict, Any, List, Optional
from app.services.jira_service import jira_service
from app.services.agent_run_store import agent_run_store
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.agents.ticket_classifier import ticket_classifier

router = APIRouter(prefix="/tickets", tags=["Tickets Queue"])

@router.get("", response_model=Dict[str, Any])
async def list_tickets(project_key: Optional[str] = None, force_refresh: bool = False):
    """Retrieve operational tickets queue (combines Jira issues across all projects or filtered by project_key)."""
    if force_refresh:
        jira_service.invalidate_cache()
    jql = f"project = '{project_key}' ORDER BY created DESC" if project_key and project_key != "ALL" else "project IS NOT NULL ORDER BY created DESC"
    jira_issues = await jira_service.search_issues(jql=jql, force_refresh=force_refresh)
    return {
        "count": len(jira_issues),
        "tickets": jira_issues
    }

@router.post("/refresh-cache", response_model=Dict[str, Any])
async def refresh_tickets_cache():
    """Flushes all backend ticket caches and syncs fresh data from Jira REST API."""
    jira_service.invalidate_cache()
    return {"status": "success", "message": "Ticket cache invalidated successfully."}

@router.get("/projects", response_model=Dict[str, Any])
async def list_projects():
    """List all active Jira projects and backend project namespaces."""
    projects = await jira_service.get_projects()
    return {
        "count": len(projects),
        "projects": projects
    }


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
