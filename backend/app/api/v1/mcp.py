from fastapi import APIRouter, HTTPException, Body
from typing import Dict, Any, List, Optional
from app.services.jira_mcp_service import jira_mcp_registry
from app.services.salesforce_mcp_service import salesforce_mcp_registry
from app.services.ops_mcp_service import ops_mcp_registry
from app.services.runbook_service import runbook_service
from app.services.policy import policy_engine, PolicyDecision
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service

router = APIRouter(prefix="/mcp", tags=["Model Context Protocol (MCP) Gateway"])

@router.get("/tools", response_model=Dict[str, Any])
async def list_all_mcp_tools():
    """
    Returns the unified manifest of MCP tool definitions across Jira, Salesforce, and Ops servers.
    Enables dynamic tool discovery (tool_registry.json generation) for Claude agent orchestrators.
    """
    jira_tools = jira_mcp_registry.get_tool_definitions()
    sf_tools = salesforce_mcp_registry.get_tool_definitions()
    ops_tools = ops_mcp_registry.get_tool_definitions()
    
    # Refresh discovery cache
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
            }
        },
        "total_tools": len(jira_tools) + len(sf_tools) + len(ops_tools)
    }

@router.post("/execute", response_model=Dict[str, Any])
async def execute_mcp_tool(payload: Dict[str, Any] = Body(...)):
    """
    Dynamically executes an MCP tool call on behalf of an AI Agent after passing Policy Engine verification.
    Payload format:
    {
      "server": "jira" | "salesforce" | "ops",
      "tool_name": "jira_get_issue" | "salesforce_create_record" | "ops_load_cycle_plan_excel",
      "arguments": { ... },
      "context": { "actor": "agent", "env": "sandbox", "approver": null }
    }
    """
    tool_name = payload.get("tool_name")
    server = payload.get("server")
    arguments = payload.get("arguments", {})
    context = payload.get("context", {})

    if not tool_name:
        raise HTTPException(status_code=400, detail="Missing required 'tool_name' parameter")

    # Centralized Policy Engine Verification
    policy_res = policy_engine.evaluate(tool_name, arguments, context)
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

    # Determine server dispatch automatically if server name is not explicitly passed
    if not server:
        if tool_name.startswith("jira_"):
            server = "jira"
        elif tool_name.startswith("salesforce_"):
            server = "salesforce"
        elif tool_name.startswith("ops_"):
            server = "ops"

    if server == "jira":
        return await jira_mcp_registry.execute_tool(tool_name, arguments)
    elif server == "salesforce":
        return await salesforce_mcp_registry.execute_tool(tool_name, arguments)
    elif server == "ops":
        return await ops_mcp_registry.execute_tool(tool_name, arguments)
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported MCP server or tool prefix for '{tool_name}'")

@router.get("/runbooks", response_model=Dict[str, Any])
async def list_runbook_manifests():
    """Lists all configured Runbook Manifests, required tools, and policy guardrails."""
    return {
        "runbooks": runbook_service.runbooks,
        "tool_registry": runbook_service.get_registered_tools()
    }

@router.get("/verify-connections", response_model=Dict[str, Any])
async def verify_all_mcp_connections():
    """
    Performs connection verification for both Jira Cloud REST API and Salesforce OAuth.
    Returns structured health telemetry for real-time frontend status indicators.
    """
    jira_health = await jira_service.test_connection()
    sf_health = salesforce_service.test_connection()
    
    return {
        "mcp_status": "operational",
        "jira": jira_health,
        "salesforce": sf_health,
        "all_connected": jira_health.get("connected", False) and sf_health.get("connected", False)
    }

@router.get("/schema/{object_name}", response_model=Dict[str, Any])
async def get_sobject_mcp_schema(object_name: str):
    """
    Fetches SObject field schema metadata, API names, labels, and required fields for Salesforce read/write ops.
    """
    return salesforce_service.get_object_schema(object_name)
