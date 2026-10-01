import logging
from typing import Dict, Any, List
from app.services.salesforce_service import salesforce_service
from app.services.agents.data_loader_agent import data_loader_agent

logger = logging.getLogger("ops_mcp")
logger.setLevel(logging.INFO)

class OpsMCPToolRegistry:
    """
    Exposes deterministic operational workflows (Excel Data Loader, Idempotent User Provisioning, 
    Deactivation, and Policy-Guarded Entitlements) as narrow, typed MCP tools.
    """

    @staticmethod
    def get_tool_definitions() -> List[Dict[str, Any]]:
        return [
            {
                "name": "ops_load_cycle_plan_excel",
                "description": "Parses ticket Excel attachment, maps relational sheets, and inserts Cycle_Plan__c and child records idempotently.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira issue key e.g. DEEP-2"},
                        "dry_run": {"type": "boolean", "default": False, "description": "If true, validates schema without committing DML."}
                    },
                    "required": ["issue_key"]
                }
            },
            {
                "name": "ops_provision_user",
                "description": "Creates or reactivates a Salesforce User entity idempotently. Rejects duplicate requests.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "email": {"type": "string", "description": "User email address"},
                        "last_name": {"type": "string", "description": "User last name"},
                        "profile_name": {"type": "string", "default": "Standard User"},
                        "request_key": {"type": "string", "description": "Idempotency key (Jira ticket ID)"}
                    },
                    "required": ["email", "last_name"]
                }
            },
            {
                "name": "ops_deactivate_user",
                "description": "Deactivates a Salesforce user record (IsActive = False) safely.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "Username or Email to deactivate"},
                        "request_key": {"type": "string", "description": "Jira ticket ID for audit trail"}
                    },
                    "required": ["username_or_email"]
                }
            },
            {
                "name": "ops_assign_permission_set",
                "description": "Assigns a PermissionSet to a User. Enforces Policy SFDC-SEC-POL-202 (blocks CLM/DocuSign sets).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "Target user username or email"},
                        "permission_set_name": {"type": "string", "description": "Permission Set API Name or Label"},
                        "request_key": {"type": "string", "description": "Jira issue key"}
                    },
                    "required": ["username_or_email", "permission_set_name"]
                }
            },
            {
                "name": "ops_remove_permission_set",
                "description": "Removes a PermissionSet from a User safely and idempotently.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "Target user username or email"},
                        "permission_set_name": {"type": "string", "description": "Permission Set API Name or Label"},
                        "request_key": {"type": "string", "description": "Jira issue key"}
                    },
                    "required": ["username_or_email", "permission_set_name"]
                }
            },
            {
                "name": "ops_assign_permission_set_license",
                "description": "Assigns a PermissionSetLicense to a User safely.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "Target user username or email"},
                        "license_developer_name": {"type": "string", "description": "License Developer Name or Label"},
                        "request_key": {"type": "string", "description": "Jira issue key"}
                    },
                    "required": ["username_or_email", "license_developer_name"]
                }
            },
            {
                "name": "ops_remove_permission_set_license",
                "description": "Removes a PermissionSetLicense from a User safely.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "Target user username or email"},
                        "license_developer_name": {"type": "string", "description": "License Developer Name or Label"},
                        "request_key": {"type": "string", "description": "Jira issue key"}
                    },
                    "required": ["username_or_email", "license_developer_name"]
                }
            }
        ]

    @staticmethod
    async def execute_tool(tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches execution for custom Ops MCP tools."""
        logger.info(f"Executing Ops MCP Tool '{tool_name}' with args: {arguments}")
        try:
            if tool_name == "ops_load_cycle_plan_excel":
                issue_key = arguments.get("issue_key", "").upper()
                override_obj = arguments.get("target_object")
                return await data_loader_agent.load_from_jira_ticket(issue_key=issue_key, override_object=override_obj)

            elif tool_name == "ops_provision_user":
                email = arguments.get("email")
                last_name = arguments.get("last_name")
                profile = arguments.get("profile_name", "Standard User")
                req_key = arguments.get("request_key")
                return salesforce_service.provision_user(email=email, last_name=last_name, profile_name=profile, request_key=req_key)

            elif tool_name == "ops_deactivate_user":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                req_key = arguments.get("request_key")
                return salesforce_service.deactivate_user(username_or_email=usr, request_key=req_key)

            elif tool_name == "ops_assign_permission_set":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                ps_name = arguments.get("permission_set_name")
                req_key = arguments.get("request_key")
                return salesforce_service.assign_permission_set(username_or_email=usr, permission_set_name=ps_name, request_key=req_key)

            elif tool_name == "ops_remove_permission_set":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                ps_name = arguments.get("permission_set_name")
                req_key = arguments.get("request_key")
                return salesforce_service.remove_permission_set(username_or_email=usr, permission_set_name=ps_name, request_key=req_key)

            elif tool_name == "ops_assign_permission_set_license":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                lic_name = arguments.get("license_developer_name")
                req_key = arguments.get("request_key")
                return salesforce_service.assign_permission_set_license(username_or_email=usr, license_developer_name=lic_name, request_key=req_key)

            elif tool_name == "ops_remove_permission_set_license":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                lic_name = arguments.get("license_developer_name")
                req_key = arguments.get("request_key")
                return salesforce_service.remove_permission_set_license(username_or_email=usr, license_developer_name=lic_name, request_key=req_key)

            else:
                return {"success": False, "error": f"Unknown Ops MCP tool '{tool_name}'"}

        except Exception as e:
            logger.error(f"Ops MCP Tool execution error ({tool_name}): {e}")
            return {"success": False, "error": str(e)}

ops_mcp_registry = OpsMCPToolRegistry()
