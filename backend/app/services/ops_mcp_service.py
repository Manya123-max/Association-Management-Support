import re
import logging
from typing import Dict, Any, List
from app.core.blocking import run_blocking
from app.services.salesforce_service import salesforce_service
from app.services.policy import policy_engine, PolicyViolationError, PolicyApprovalRequiredError

logger = logging.getLogger("ops_mcp")
logger.setLevel(logging.INFO)

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

def validate_email(email: Any) -> bool:
    if not email or not isinstance(email, str):
        return False
    return bool(EMAIL_REGEX.match(email.strip()))

def validate_non_empty(val: Any) -> bool:
    if not val or not isinstance(val, str) or not val.strip():
        return False
    return True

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
                "name": "ops_reactivate_user",
                "description": "Reactivates a deactivated Salesforce user record (IsActive = True) safely.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "Username or Email to reactivate"},
                        "request_key": {"type": "string", "description": "Jira ticket ID for audit trail"}
                    },
                    "required": ["username_or_email"]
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
                "name": "ops_reset_password",
                "description": "Sets or resets a Salesforce User's password with compliance verification.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "Username or Email of the user"},
                        "new_password": {"type": "string", "description": "The new password conforming to security policy"},
                        "require_change_on_login": {"type": "boolean", "default": True, "description": "Whether user must change password at next login"},
                        "request_key": {"type": "string", "description": "Jira issue key for audit trail"}
                    },
                    "required": ["username_or_email", "new_password"]
                }
            },
            {
                "name": "ops_hierarchical_bulk_load",
                "description": "Performs relational topological multi-sheet bulk ingestion into Salesforce using hier_loader.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "issue_key": {"type": "string", "description": "Jira ticket ID with attachment e.g. DEEP-1"},
                        "dry_run": {"type": "boolean", "default": False}
                    },
                    "required": ["issue_key"]
                }
            },
            {
                "name": "ops_update_user",
                "description": "Updates fields on an existing Salesforce user safely (e.g. Profile, Role, Title, Department, Manager).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "username_or_email": {"type": "string", "description": "User username or email"},
                        "fields_to_update": {"type": "object", "description": "Dict of User fields to update"},
                        "request_key": {"type": "string", "description": "Jira issue key"}
                    },
                    "required": ["username_or_email", "fields_to_update"]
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
        """Dispatches execution for custom Ops MCP tools with input validation and policy enforcement."""
        logger.info(f"Executing Ops MCP Tool '{tool_name}' with args: {arguments}")
        try:
            # 1. Enforce Policy Engine Guard Check
            policy_engine.guard(tool_name, arguments)

            # 2. Input Validation & Dispatch
            if tool_name in ["ops_load_cycle_plan_excel", "ops_hierarchical_bulk_load"]:
                issue_key = arguments.get("issue_key", "")
                if not validate_non_empty(issue_key):
                    return {"success": False, "error": "issue_key must be a non-empty string.", "code": "INVALID_INPUT"}
                override_obj = arguments.get("target_object")
                return await data_loader_agent.load_from_jira_ticket(issue_key=issue_key.upper().strip(), override_object=override_obj)

            elif tool_name == "ops_update_user":
                usr = arguments.get("username_or_email") or arguments.get("email")
                fields_to_update = arguments.get("fields_to_update", {})
                req_key = arguments.get("request_key")
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be non-empty.", "code": "INVALID_INPUT"}
                res = await run_blocking(salesforce_service.update_generic_record,
                    object_name="User",
                    update_data=fields_to_update,
                    search_field="Username",
                    search_value=usr
                )
                return {"success": res.get("success", False), "result": res}

            elif tool_name == "ops_provision_user":
                email = arguments.get("email")
                last_name = arguments.get("last_name")
                profile = arguments.get("profile_name", "Standard User")
                req_key = arguments.get("request_key")

                if not email and last_name:
                    first = arguments.get("first_name", "user")
                    email = f"{str(first).lower().strip()}.{str(last_name).lower().strip()}@dev-ed.com"

                if not validate_email(email):
                    return {"success": False, "error": f"Invalid email format: '{email}'.", "code": "INVALID_EMAIL"}
                if not validate_non_empty(last_name):
                    return {"success": False, "error": "last_name must be a non-empty string.", "code": "INVALID_INPUT"}

                return await run_blocking(salesforce_service.provision_user, email=email.strip(), last_name=last_name.strip(), profile_name=profile, request_key=req_key)

            elif tool_name == "ops_reactivate_user":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                req_key = arguments.get("request_key")
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be a non-empty string.", "code": "INVALID_INPUT"}
                return await run_blocking(salesforce_service.reactivate_user, username_or_email=usr.strip(), request_key=req_key)

            elif tool_name == "ops_deactivate_user":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                req_key = arguments.get("request_key")
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be a non-empty string.", "code": "INVALID_INPUT"}
                return await run_blocking(salesforce_service.deactivate_user, username_or_email=usr.strip(), request_key=req_key)

            elif tool_name == "ops_assign_permission_set":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                ps_name = arguments.get("permission_set_name")
                req_key = arguments.get("request_key")
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be a non-empty string.", "code": "INVALID_INPUT"}
                if not validate_non_empty(ps_name):
                    return {"success": False, "error": "permission_set_name must be a non-empty string.", "code": "INVALID_INPUT"}
                return await run_blocking(salesforce_service.assign_permission_set, username_or_email=usr.strip(), permission_set_name=ps_name.strip(), request_key=req_key)

            elif tool_name == "ops_remove_permission_set":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                ps_name = arguments.get("permission_set_name")
                req_key = arguments.get("request_key")
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be a non-empty string.", "code": "INVALID_INPUT"}
                if not validate_non_empty(ps_name):
                    return {"success": False, "error": "permission_set_name must be a non-empty string.", "code": "INVALID_INPUT"}
                return await run_blocking(salesforce_service.remove_permission_set, username_or_email=usr.strip(), permission_set_name=ps_name.strip(), request_key=req_key)

            elif tool_name == "ops_assign_permission_set_license":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                lic_name = arguments.get("license_developer_name")
                req_key = arguments.get("request_key")
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be a non-empty string.", "code": "INVALID_INPUT"}
                if not validate_non_empty(lic_name):
                    return {"success": False, "error": "license_developer_name must be a non-empty string.", "code": "INVALID_INPUT"}
                return await run_blocking(salesforce_service.assign_permission_set_license, username_or_email=usr.strip(), license_developer_name=lic_name.strip(), request_key=req_key)

            elif tool_name == "ops_reset_password":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username")
                new_pwd = arguments.get("new_password")
                req_key = arguments.get("request_key")
                chg_on_login = arguments.get("require_change_on_login", True)
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be a non-empty string.", "code": "INVALID_INPUT"}
                if not validate_non_empty(new_pwd):
                    return {"success": False, "error": "new_password must be a non-empty string.", "code": "INVALID_INPUT"}
                return await run_blocking(salesforce_service.reset_user_password,
                    username_or_email=usr.strip(),
                    new_password=new_pwd,
                    require_change_on_login=chg_on_login,
                    request_key=req_key
                )

            elif tool_name == "ops_remove_permission_set_license":
                usr = arguments.get("username_or_email") or arguments.get("email") or arguments.get("username") or arguments.get("user_email")
                lic_name = arguments.get("license_developer_name")
                req_key = arguments.get("request_key")
                if not validate_non_empty(usr):
                    return {"success": False, "error": "username_or_email must be a non-empty string.", "code": "INVALID_INPUT"}
                if not validate_non_empty(lic_name):
                    return {"success": False, "error": "license_developer_name must be a non-empty string.", "code": "INVALID_INPUT"}
                return await run_blocking(salesforce_service.remove_permission_set_license, username_or_email=usr.strip(), license_developer_name=lic_name.strip(), request_key=req_key)

            else:
                return {"success": False, "error": f"Unknown Ops MCP tool '{tool_name}'", "code": "UNKNOWN_TOOL"}

        except PolicyViolationError as e:
            logger.warning(f"Ops MCP Policy Violation ({tool_name}): {e}")
            return {"success": False, "error": e.reason, "code": e.code}
        except PolicyApprovalRequiredError as e:
            logger.warning(f"Ops MCP Approval Required ({tool_name}): {e}")
            return {"success": False, "requires_approval": True, "error": e.reason, "code": e.code, "tier": e.tier}
        except Exception as e:
            logger.error(f"Ops MCP Tool execution error ({tool_name}): {e}")
            return {"success": False, "error": str(e), "code": "EXECUTION_ERROR"}

ops_mcp_registry = OpsMCPToolRegistry()
ops_mcp_service = ops_mcp_registry
