import logging
from fastapi import APIRouter, HTTPException, Body, Depends, status
from typing import Dict, Any, List, Optional
from app.core.blocking import run_blocking
from app.core.auth import get_current_user, require_role
from app.config import settings
from app.services.jira_mcp_service import jira_mcp_registry
from app.services.salesforce_mcp_service import salesforce_mcp_registry
from app.services.ops_mcp_service import ops_mcp_registry
from app.services.kb.federated_mcp_service import federated_mcp_registry, ephemeral_cache
from app.services.runbook_service import runbook_service
from app.services.policy import policy_engine, PolicyDecision
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("mcp_gateway")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="/mcp", tags=["Model Context Protocol (MCP) Gateway"])

WRITE_TOOLS = {
    "salesforce_create_record", "salesforce_bulk_upsert_records", "salesforce_bulk_delete_records",
    "salesforce_create_custom_object", "salesforce_create_custom_field", "salesforce_resolve_missing_field_and_create_record",
    "ops_load_cycle_plan_excel", "ops_provision_user", "ops_deactivate_user", "ops_assign_permission_set",
    "ops_remove_permission_set", "ops_assign_permission_set_license", "ops_remove_permission_set_license",
    "jira_create_issue", "jira_add_comment", "jira_transition_issue"
}

# Allow-list of tools that are strictly read-only. Anything NOT listed is treated as a write
# (deny-by-default) so newly added mutating tools cannot be called by non-admins by accident.
READ_ONLY_TOOLS = {
    "confluence_get_page", "confluence_search", "jira_get_attachment", "jira_get_issue",
    "jira_list_attachments", "jira_list_projects", "jira_search_issues", "repo_get_file",
    "repo_parse_ast", "repo_search_code", "report_aggregate", "salesforce_get_schema",
    "salesforce_query_records", "salesforce_verify_connection", "sharepoint_get_file_content",
    "sharepoint_search", "soql_query", "sheet_parse_matrix",
}

@router.get("/tools", response_model=Dict[str, Any])
async def list_all_mcp_tools(current_user: Dict[str, Any] = Depends(get_current_user)):
    """
    Returns the unified manifest of MCP tool definitions across Jira, Salesforce, and Ops servers.
    Requires authentication.
    """
    jira_tools = jira_mcp_registry.get_tool_definitions()
    sf_tools = salesforce_mcp_registry.get_tool_definitions()
    ops_tools = ops_mcp_registry.get_tool_definitions()
    federated_tools = federated_mcp_registry.get_tool_definitions()
    
    runbook_service.discover_tools()

    return {
        "mcp_version": "1.0",
        "servers": {
            "jira": {
                "server_name": "atlassian_jira_mcp_server",
                "tool_count": len(jira_tools),
                "tools": jira_tools
            },
            "salesforce": {
                "server_name": "salesforce_mcp_server",
                "tool_count": len(sf_tools),
                "tools": sf_tools
            },
            "ops": {
                "server_name": "ops_mcp_server",
                "tool_count": len(ops_tools),
                "tools": ops_tools
            },
            "federated": {
                "server_name": "federated_zero_copy_kb_server",
                "tool_count": len(federated_tools),
                "tools": federated_tools,
                "zero_copy_guarantee": True
            }
        },
        "total_tools": len(jira_tools) + len(sf_tools) + len(ops_tools) + len(federated_tools)
    }

@router.post("/execute", response_model=Dict[str, Any])
async def execute_mcp_tool(
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Dynamically executes an MCP tool call on behalf of an authenticated principal.
    
    SECURITY CONTROLS:
    - IGNORES client-supplied 'context' completely.
    - Derived Actor: 'admin_http' for admin role, 'http_user' otherwise. 'coordinator' is IMPOSSIBLE via HTTP.
    - Derived Environment: Read strictly from server settings.environment.
    - Write Tool Authorization: Restricts write tools to 'admin' role.
    """
    if not payload:
        raise HTTPException(
            status_code=400,
            detail="Request body cannot be empty. Send a JSON object with 'tool_name' and 'arguments'."
        )

    tool_name = payload.get("tool_name")
    server = payload.get("server")
    arguments = payload.get("arguments", {})

    if not tool_name:
        raise HTTPException(status_code=400, detail="Missing required 'tool_name' parameter")

    # Restrict write tools to admin role over HTTP
    if not isinstance(arguments, dict):
        raise HTTPException(status_code=400, detail="'arguments' must be a JSON object")
    # Tenant always comes from the authenticated identity, never from the request body.
    arguments["tenant_id"] = current_user.get("tenant_id")

    if (tool_name in WRITE_TOOLS or tool_name not in READ_ONLY_TOOLS) and current_user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access Denied: Tool '{tool_name}' involves state mutation and requires 'admin' role over HTTP."
        )

    # DERIVED SECURE CONTEXT (client-supplied context is discarded)
    derived_actor = "admin_http" if current_user.get("role") == "admin" else "http_user"
    derived_env = str(settings.environment).lower()

    derived_context = {
        "actor": derived_actor,
        "env": derived_env,
        "approver": None  # Approvers come strictly from approval_store DB records
    }

    # Centralized Policy Engine Verification
    policy_res = policy_engine.evaluate(tool_name, arguments, derived_context)
    if policy_res["decision"] == PolicyDecision.DENY:
        return {
            "success": False,
            "policy_blocked": True,
            "policy_decision": policy_res["decision"],
            "code": policy_res.get("code"),
            "error": policy_res.get("reason")
        }
    elif policy_res["decision"] == PolicyDecision.REQUIRE_APPROVAL:
        return {
            "success": False,
            "policy_blocked": True,
            "requires_approval": True,
            "policy_decision": policy_res["decision"],
            "tier": policy_res.get("tier", 2),
            "code": policy_res.get("code"),
            "error": policy_res.get("reason")
        }

    # Dispatch tool call
    if not server:
        if tool_name.startswith("jira_"):
            server = "jira"
        elif tool_name.startswith("salesforce_"):
            server = "salesforce"
        elif tool_name.startswith("ops_"):
            server = "ops"
        elif tool_name.startswith(("confluence_", "sharepoint_", "repo_", "sheet_")):
            server = "federated"

    if server == "jira":
        return await jira_mcp_registry.execute_tool(tool_name, arguments)
    elif server == "salesforce":
        return await salesforce_mcp_registry.execute_tool(tool_name, arguments)
    elif server == "ops":
        return await ops_mcp_registry.execute_tool(tool_name, arguments)
    elif server == "federated":
        return await federated_mcp_registry.execute_tool(tool_name, arguments)
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported MCP server or tool prefix for '{tool_name}'")

@router.post("/session/clear", response_model=Dict[str, Any])
async def clear_session_ephemeral_cache(
    session_id: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = Body(default={}),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Zero-Copy Guarantee Enforcer: Purges all ephemeral documents, spreadsheets,
    and repository ASTs cached in RAM for a specific ticket analysis session.
    Accepts session_id in JSON body or as a query parameter ?session_id=...
    """
    target_session_id = session_id or (payload.get("session_id") if isinstance(payload, dict) else None)
    if not target_session_id:
        raise HTTPException(status_code=400, detail="Missing required 'session_id' parameter")

    purged_count = ephemeral_cache.clear_session(target_session_id)
    return {
        "success": True,
        "session_id": target_session_id,
        "purged_documents_count": purged_count,
        "message": f"Zero-Copy Guarantee: Successfully purged {purged_count} in-memory documents for session {target_session_id}."
    }

@router.get("/session/stats", response_model=Dict[str, Any])
async def get_session_cache_stats(current_user: Dict[str, Any] = Depends(get_current_user)):
    """Returns telemetry on in-memory ephemeral document cache ensuring zero-copy compliance."""
    return ephemeral_cache.get_stats()

@router.get("/runbooks", response_model=Dict[str, Any])
async def list_runbook_manifests(current_user: Dict[str, Any] = Depends(get_current_user)):
    """Lists all configured Runbook Manifests."""
    return {
        "runbooks": runbook_service.runbooks,
        "tool_registry": runbook_service.get_registered_tools()
    }

@router.get("/verify-connections", response_model=Dict[str, Any])
async def verify_all_mcp_connections(current_user: Dict[str, Any] = Depends(get_current_user)):
    """Performs connection verification for both Jira Cloud REST API and Salesforce OAuth."""
    jira_health = await jira_service.test_connection()
    sf_health = await run_blocking(salesforce_service.test_connection)
    
    return {
        "mcp_status": "operational",
        "jira": jira_health,
        "salesforce": sf_health,
        "all_connected": jira_health.get("connected", False) and sf_health.get("connected", False)
    }

@router.get("/schema/{object_name}", response_model=Dict[str, Any])
async def get_sobject_mcp_schema(object_name: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    """Fetches SObject field schema metadata."""
    return await run_blocking(salesforce_service.get_object_schema, object_name)
