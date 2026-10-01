import re
import logging
from typing import Dict, Any, List, Optional
from enum import Enum

logger = logging.getLogger("policy_engine")
logger.setLevel(logging.INFO)

class PolicyDecision(str, Enum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"

RESTRICTED_OBJECTS = {
    "user", "permissionsetassignment", "permissionsetlicenseassign", 
    "userrole", "profile", "groupmember", "organization"
}

RESTRICTED_ENTITLEMENT_KEYWORDS = ["clm", "docusign"]

KNOWN_MCP_TOOLS = {
    "jira_get_issue", "jira_search_issues", "jira_create_issue", "jira_add_comment", 
    "jira_transition_issue", "jira_list_attachments", "jira_get_attachment", "jira_add_attachment",
    "salesforce_verify_connection", "salesforce_get_schema", "salesforce_query_records", 
    "salesforce_create_record", "salesforce_bulk_upsert_records", "salesforce_create_custom_object", 
    "salesforce_create_custom_field", "salesforce_resolve_missing_field_and_create_record",
    "ops_load_cycle_plan_excel", "ops_provision_user", "ops_deactivate_user", "ops_assign_permission_set",
    "ops_remove_permission_set", "ops_assign_permission_set_license", "ops_remove_permission_set_license"
}

from contextvars import ContextVar

_execution_context: ContextVar[Dict[str, Any]] = ContextVar("execution_context", default={"actor": "agent", "env": "sandbox"})

class PolicyViolationError(Exception):
    def __init__(self, code: str, reason: str):
        self.code = code
        self.reason = reason
        super().__init__(f"[Policy DENY - {code}] {reason}")

class PolicyApprovalRequiredError(Exception):
    def __init__(self, code: str, reason: str, tier: int = 2):
        self.code = code
        self.reason = reason
        self.tier = tier
        super().__init__(f"[Policy REQUIRE_APPROVAL - {code}] {reason}")

def set_execution_context(actor: str = "agent", env: str = "sandbox", approver: Optional[str] = None):
    return _execution_context.set({"actor": actor, "env": env, "approver": approver})

def get_execution_context() -> Dict[str, Any]:
    return _execution_context.get()

class PolicyEngine:
    """
    Centralized Security & Governance Policy Evaluator.
    Enforces deterministic safety boundaries, SFDC-SEC-POL-202, object DML guardrails, and role restrictions.
    """

    @staticmethod
    def guard(tool: str, args: Dict[str, Any], ctx: Optional[Dict[str, Any]] = None):
        """Enforces policy check directly inside service methods, raising exceptions on denial/approval."""
        ctx = ctx or get_execution_context()
        res = PolicyEngine.evaluate(tool, args, ctx)
        if res["decision"] == PolicyDecision.DENY:
            raise PolicyViolationError(res.get("code", "DENY"), res.get("reason", "Policy violation"))
        elif res["decision"] == PolicyDecision.REQUIRE_APPROVAL:
            raise PolicyApprovalRequiredError(res.get("code", "REQUIRE_APPROVAL"), res.get("reason", "Approval required"), res.get("tier", 2))


    @staticmethod
    def _normalize_object_name(obj_name: str) -> str:
        if not obj_name:
            return ""
        clean = obj_name.strip().lower()
        if "__" in clean and not clean.endswith("__c"):
            parts = clean.split("__")
            clean = parts[-1]
        return clean

    @staticmethod
    def evaluate(tool: str, args: Dict[str, Any], ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ctx = ctx or {}
        actor = ctx.get("actor", "agent")
        env = ctx.get("env", "sandbox")
        has_approver = bool(ctx.get("approver"))

        if tool not in KNOWN_MCP_TOOLS:
            logger.warning(f"[Policy DENY] Unknown tool '{tool}' attempted by actor '{actor}'.")
            return {
                "decision": PolicyDecision.DENY,
                "code": "UNKNOWN_TOOL",
                "reason": f"Access Denied: Tool '{tool}' is not in the registered tool manifest."
            }

        if tool == "jira_transition_issue" and actor != "coordinator":
            return {
                "decision": PolicyDecision.DENY,
                "code": "MODEL_TRANSITION_FORBIDDEN",
                "reason": "Security Boundary: AI Agent models cannot directly execute jira_transition_issue. Final workflow transitions are restricted to Coordinator after readback verification."
            }

        # Guardrail 1: Generic DML SObject Inspection
        if tool in ["salesforce_create_record", "salesforce_resolve_missing_field_and_create_record"]:
            obj = PolicyEngine._normalize_object_name(args.get("object_name", ""))
            if obj in RESTRICTED_OBJECTS:
                return {
                    "decision": PolicyDecision.DENY,
                    "code": "RESTRICTED_OBJECT_GENERIC_DML",
                    "reason": f"Policy Violation: Direct generic DML on restricted object '{args.get('object_name')}' is forbidden. Use dedicated ops_ tools."
                }

        if tool == "salesforce_bulk_upsert_records":
            obj = PolicyEngine._normalize_object_name(args.get("object_name", ""))
            if obj in RESTRICTED_OBJECTS:
                return {
                    "decision": PolicyDecision.DENY,
                    "code": "RESTRICTED_OBJECT_GENERIC_DML",
                    "reason": f"Policy Violation: Generic bulk DML on restricted object '{args.get('object_name')}' is forbidden."
                }
            for rec in args.get("records", []):
                if isinstance(rec, dict):
                    rec_obj = PolicyEngine._normalize_object_name(rec.get("attributes", {}).get("type", ""))
                    if rec_obj in RESTRICTED_OBJECTS:
                        return {
                            "decision": PolicyDecision.DENY,
                            "code": "RESTRICTED_OBJECT_GENERIC_DML",
                            "reason": f"Policy Violation: Generic bulk payload contains restricted SObject '{rec_obj}'."
                        }

        # Guardrail 2: Policy SFDC-SEC-POL-202 (CLM / DocuSign Entitlements)
        perm_set = str(args.get("permission_set_name", "") or args.get("permission_set", "")).lower()
        if perm_set:
            if any(kw in perm_set for kw in RESTRICTED_ENTITLEMENT_KEYWORDS):
                return {
                    "decision": PolicyDecision.REQUIRE_APPROVAL,
                    "code": "SFDC-SEC-POL-202",
                    "tier": 2,
                    "reason": f"Policy SFDC-SEC-POL-202 Violation: Permission set '{perm_set}' contains restricted CLM/DocuSign entitlement requiring Tier 2 human approval."
                }

        # Guardrail 3: DDL Schema Mutations & Auto-repair DDL
        if tool in ["salesforce_create_custom_object", "salesforce_create_custom_field", "salesforce_resolve_missing_field_and_create_record"]:
            return {
                "decision": PolicyDecision.REQUIRE_APPROVAL,
                "code": "DDL_MUTATION_REQUIRES_APPROVAL",
                "tier": 2,
                "reason": f"Governance Policy: Tool '{tool}' involves DDL schema mutation and requires Tier 2 Human Approval."
            }

        # Guardrail 4: Production User Creation without Approver
        if env.lower() in ["prod", "production"] and tool in ["ops_provision_user", "ops_deactivate_user"] and not has_approver:
            return {
                "decision": PolicyDecision.REQUIRE_APPROVAL,
                "code": "PROD_USER_CHANGE_REQUIRES_APPROVER",
                "tier": 2,
                "reason": f"Governance Policy: User modifications in Production ({env}) require an explicit approver field."
            }

        return {
            "decision": PolicyDecision.ALLOW,
            "code": "POLICY_PASS",
            "reason": f"Tool '{tool}' authorized under policy."
        }

policy_engine = PolicyEngine()
