from fastapi import APIRouter, HTTPException, Query, Body
from typing import Dict, Any, Optional
from app.services.jira_service import jira_service
from app.services.jira_mcp_service import jira_mcp_registry
from app.models.ticket import (
    JiraIssueCreateRequest,
    JiraCommentRequest,
    JiraTransitionRequest
)

router = APIRouter(prefix="/jira", tags=["Jira REST & MCP Integration"])

from fastapi import Request
from app.db.session import AsyncSessionLocal
from app.services.jira_webhook_service import jira_webhook_service

@router.get("/health", response_model=Dict[str, Any])
async def check_jira_health():
    """Check connection health to Jira Cloud REST API."""
    return await jira_service.test_connection()

@router.post("/webhook", response_model=Dict[str, Any])
async def receive_jira_webhook(request: Request, payload: Dict[str, Any] = Body(...)):
    """
    Idempotent incoming Jira Cloud webhook endpoint.
    Deduplicates events by delivery ID and enforces project-level read-only isolation.
    """
    headers = dict(request.headers)
    async with AsyncSessionLocal() as session:
        return await jira_webhook_service.process_webhook(session, headers, payload)

@router.post("/reconciliation-poll", response_model=Dict[str, Any])
async def trigger_reconciliation_poll():
    """Triggers background reconciliation poll across all enabled projects to catch missed webhooks."""
    async with AsyncSessionLocal() as session:
        return await jira_webhook_service.reconciliation_poll(session)


@router.get("/mcp/tools", response_model=Dict[str, Any])
async def list_mcp_tools():
    """List available MCP (Model Context Protocol) tool definitions for AI Agents."""
    tools = jira_mcp_registry.get_tool_definitions()
    return {
        "mcp_version": "1.0",
        "server_name": "atlassian_jira_mcp_server",
        "total_tools": len(tools),
        "tools": tools
    }

@router.post("/mcp/execute", response_model=Dict[str, Any])
async def execute_mcp_tool(payload: Dict[str, Any] = Body(...)):
    """
    Execute an MCP tool call on behalf of an AI Agent.
    Payload format: { "tool_name": "jira_get_issue", "arguments": { "issue_key": "JIRA-1024" } }
    """
    tool_name = payload.get("tool_name")
    arguments = payload.get("arguments", {})
    if not tool_name:
        raise HTTPException(status_code=400, detail="Missing required 'tool_name' parameter in request body")

    return await jira_mcp_registry.execute_tool(tool_name, arguments)

@router.get("/issues/search", response_model=Dict[str, Any])
async def search_issues(
    jql: Optional[str] = Query(None, description="JQL search string"),
    force: bool = Query(False, description="Force refresh cache from live Jira Cloud")
):
    """Search Jira issues using JQL."""
    if force:
        jira_service.invalidate_cache()
    issues = await jira_service.search_issues(jql, force_refresh=force)
    return {"total": len(issues), "issues": issues}

@router.get("/issues/{issue_key}", response_model=Dict[str, Any])
async def get_issue_details(issue_key: str):
    """Fetch Jira issue details by issue key."""
    try:
        return await jira_service.get_issue(issue_key)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Failed to fetch issue {issue_key}: {str(e)}")

@router.post("/issues", response_model=Dict[str, Any])
async def create_new_issue(request: JiraIssueCreateRequest):
    """Create a new Jira issue via REST API."""
    try:
        return await jira_service.create_issue(request)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create Jira issue: {str(e)}")

@router.post("/issues/{issue_key}/comments", response_model=Dict[str, Any])
async def add_issue_comment(issue_key: str, request: JiraCommentRequest):
    """Add a diagnostic or resolution comment to a Jira issue."""
    try:
        return await jira_service.add_comment(issue_key, request.comment)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to add comment to {issue_key}: {str(e)}")

@router.post("/issues/{issue_key}/transition", response_model=Dict[str, Any])
async def transition_issue_status(issue_key: str, request: JiraTransitionRequest):
    """Transition Jira issue status (e.g. 'In Progress', 'Resolved', 'Done')."""
    if not request.target_status:
        raise HTTPException(status_code=400, detail="Missing 'target_status' parameter")
    try:
        return await jira_service.transition_issue(issue_key, request.target_status)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to transition issue {issue_key}: {str(e)}")

@router.get("/salesforce/health", response_model=Dict[str, Any])
async def check_salesforce_health():
    """Check connection health to Salesforce REST API."""
    from app.services.salesforce_service import salesforce_service
    return salesforce_service.test_connection()

@router.post("/issues/{issue_key}/resolve-with-claude", response_model=Dict[str, Any])
async def resolve_ticket_via_claude(issue_key: str):
    """Legacy endpoint: routes issue processing to unified Agent Orchestrator & Coordinator."""
    from app.services.agents.agent_orchestrator import agent_orchestrator
    try:
        return await agent_orchestrator.process_ticket(issue_key.upper().strip())
    except Exception as e:
        err_msg = str(e)
        if "Policy REQUIRE_APPROVAL" in err_msg or "requires explicit Tier" in err_msg:
            return {
                "status": "awaiting_approval",
                "issue_key": issue_key,
                "requires_approval": True,
                "reason": err_msg,
                "message": f"Operation requires Human Approval. Use POST /api/v1/tickets/{issue_key}/approve to authorize."
            }
        raise HTTPException(status_code=500, detail=f"AI Agent Execution Failed: {str(e)}")

@router.post("/issues/{issue_key}/approve", response_model=Dict[str, Any])
async def approve_ticket_action(issue_key: str):
    """Legacy approval endpoint: delegates approval execution to approval_store & orchestrator."""
    from app.services.approval_store import approval_store
    from app.services.agents.agent_orchestrator import agent_orchestrator
    clean_key = issue_key.upper().strip()
    staged_plan = approval_store.get_pending_plan(clean_key)
    if not staged_plan:
        raise HTTPException(status_code=404, detail=f"No staged pending plan found for {clean_key}")
    try:
        return await agent_orchestrator.execute_approved_plan(staged_plan)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Approval Execution Failed: {str(e)}")


