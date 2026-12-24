import asyncio
import re
import logging
from fastapi import APIRouter, HTTPException, Body, Depends, status
from typing import Dict, Any, List, Optional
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

SF_QUERY_TOOLS = {"salesforce_query_records", "soql_query", "report_aggregate"}

ALLOWED_SF_QUERY_SCHEMA = {
    "account": {"id", "name", "type", "industry", "billingcity", "billingcountry", "ownerid", "createddate", "lastmodifieddate"},
    "contact": {"id", "firstname", "lastname", "name", "title", "department", "accountid", "createddate", "lastmodifieddate"},
    "case": {"id", "casenumber", "subject", "status", "priority", "origin", "type", "accountid", "ownerid", "createddate", "lastmodifieddate"},
    "lead": {"id", "name", "firstname", "lastname", "company", "title", "status", "leadsource", "ownerid", "createddate", "lastmodifieddate"},
    "opportunity": {"id", "name", "stagename", "amount", "closedate", "accountid", "ownerid", "createddate", "lastmodifieddate"},
    "user": {"id", "username", "name", "email", "isactive", "profileid", "userroleid", "department", "title"},
    "profile": {"id", "name", "userlicenseid"},
    "userrole": {"id", "name", "developername"},
    "permissionset": {"id", "name", "label", "isownedbyprofile"},
    "permissionsetassignment": {"id", "assigneeid", "permissionsetid"},
    "cycle__c": {"id", "name", "status__c", "start_date__c", "end_date__c", "country__c", "external_id__c", "createddate", "lastmodifieddate"},
    "cycle_plan__c": {"id", "name", "cycle__c", "status__c", "ownerid", "territory__c", "external_id__c", "createddate", "lastmodifieddate"},
    "cycle_plan_target__c": {"id", "name", "cycle_plan__c", "account__c", "target_frequency__c", "external_id__c"},
    "cycle_plan_channel__c": {"id", "name", "cycle_plan__c", "channel__c", "planned_activity__c"},
    "cycle_plan_product__c": {"id", "name", "cycle_plan__c", "product__c", "weight__c"},
    "apexclass": {"id", "name", "apiversion", "status", "lengthwithoutcomments"},
    "apextrigger": {"id", "name", "tableenumorid", "status", "apiversion"},
}

_SOQL_KEYWORDS = {
    "where", "and", "or", "not", "in", "like", "null", "true", "false", "is",
    "order", "by", "asc", "desc", "nulls", "first", "last", "group", "having",
    "limit", "offset", "today", "yesterday", "last_n_days", "next_n_days",
    "this_week", "last_week", "this_month", "last_month", "this_year",
    "includes", "excludes", "count", "count_distinct", "sum", "avg", "min", "max",
}


def _validate_allowed_salesforce_query(soql: str) -> None:
    """Enforce allow-listed objects and fields for SOQL queries sent through /mcp/execute."""
    raw = (soql or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Missing SOQL query parameter.")

    if ";" in raw or "--" in raw or "/*" in raw:
        raise HTTPException(status_code=403, detail="Disallowed SOQL syntax.")
    if re.search(r"\bFIELDS\s*\(|\(\s*SELECT\b|\bUNION\b", raw, re.IGNORECASE):
        raise HTTPException(status_code=403, detail="Subqueries, UNION, and FIELDS() are not permitted.")

    m = re.match(
        r"^\s*SELECT\s+(?P<select>.+?)\s+FROM\s+(?P<obj>[A-Za-z_][A-Za-z0-9_]*)(?P<rest>(?:\s+.*)?)\s*$",
        raw,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        raise HTTPException(status_code=403, detail="Only simple single-object SELECT ... FROM queries are permitted.")

    obj_key = m.group("obj").lower()
    allowed_fields = ALLOWED_SF_QUERY_SCHEMA.get(obj_key)
    if not allowed_fields:
        raise HTTPException(
            status_code=403,
            detail=f"Salesforce object '{m.group('obj')}' is not in the MCP query allow-list.",
        )

    select_clause = m.group("select").strip()
    if "*" in select_clause:
        raise HTTPException(status_code=403, detail="Wildcard SELECT * is not permitted.")

    for item in select_clause.split(","):
        token = item.strip()
        agg_match = re.match(r"^(COUNT|COUNT_DISTINCT|SUM|AVG|MIN|MAX)\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)?\s*\)$", token, re.IGNORECASE)
        if agg_match:
            inner = (agg_match.group(2) or "").lower()
            if inner and inner not in allowed_fields:
                raise HTTPException(
                    status_code=403,
                    detail=f"Field '{agg_match.group(2)}' is not allow-listed for '{m.group('obj')}'.",
                )
            continue
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", token) or token.lower() not in allowed_fields:
            raise HTTPException(
                status_code=403,
                detail=f"Field '{token}' is not allow-listed for '{m.group('obj')}'.",
            )

    rest = m.group("rest") or ""
    if rest.strip():
        # Strip quoted string literals and ISO timestamps before checking clause identifiers
        scrubbed = re.sub(r"'([^'\\]|\\.)*'", " ", rest)
        scrubbed = re.sub(r"\b\d{4}-\d{2}-\d{2}(?:T[\d:.+-Z]+)?\b", " ", scrubbed)
        for ident in re.findall(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?", scrubbed):
            low = ident.lower()
            if "." in low or (low not in _SOQL_KEYWORDS and low not in allowed_fields):
                raise HTTPException(
                    status_code=403,
                    detail=f"Query references non-allowlisted field '{ident}' for '{m.group('obj')}'.",
                )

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

    if tool_name in SF_QUERY_TOOLS:
        if current_user.get("role") not in {"operator", "approver", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access Denied: Tool '{tool_name}' requires 'operator' or above.",
            )
        if tool_name in {"salesforce_query_records", "soql_query"}:
            soql_str = arguments.get("query") or arguments.get("soql") or ""
            _validate_allowed_salesforce_query(soql_str)
        elif tool_name == "report_aggregate":
            rtype = str(arguments.get("report_type") or "active_users").lower()
            if rtype not in {"active_users", "opportunities", "cases", "custom"}:
                raise HTTPException(status_code=403, detail=f"Unsupported report_type '{rtype}'.")
            if rtype == "custom" or arguments.get("custom_soql"):
                _validate_allowed_salesforce_query(str(arguments.get("custom_soql") or ""))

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
    sf_health = await asyncio.to_thread(salesforce_service.test_connection)
    
    return {
        "mcp_status": "operational",
        "jira": jira_health,
        "salesforce": sf_health,
        "all_connected": jira_health.get("connected", False) and sf_health.get("connected", False)
    }

@router.get("/schema/{object_name}", response_model=Dict[str, Any])
async def get_sobject_mcp_schema(object_name: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    """Fetches SObject field schema metadata."""
    return await asyncio.to_thread(salesforce_service.get_object_schema, object_name)
