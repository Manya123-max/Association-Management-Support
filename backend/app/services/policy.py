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
    "jira_transition_issue", "jira_update_issue", "jira_list_attachments", "jira_get_attachment", "jira_add_attachment",
    "salesforce_verify_connection", "salesforce_get_schema", "salesforce_query_records", "soql_query", "report_aggregate",
    "salesforce_create_record", "salesforce_update_record", "salesforce_bulk_upsert_records", "salesforce_bulk_delete_records",
    "salesforce_create_custom_object", "salesforce_create_custom_field", "salesforce_resolve_missing_field_and_create_record",
    "salesforce_create_case", "salesforce_create_drug_demo_visit",
    "ops_load_cycle_plan_excel", "ops_hierarchical_bulk_load", "ops_provision_user", "ops_deactivate_user", "ops_reactivate_user", "ops_update_user",
    "ops_assign_permission_set", "ops_remove_permission_set", "ops_assign_permission_set_license", "ops_remove_permission_set_license",
    "ops_reset_password",
    # Federated In-Situ Zero-Copy MCP Tools
    "confluence_search", "confluence_get_page", "sharepoint_search", "sharepoint_get_file_content",
    "repo_search_code", "repo_get_file", "repo_parse_ast", "sheet_parse_matrix",
    # Sandbox Code Engineering Execution Tools
    "code_execute_sandbox_patch", "code_run_sandbox_tests",
    # Git & Pull Request Operations (Phase 6)
    "git_push_branch", "github_create_pull_request", "github_merge_pull_request", "ops_deploy_production"
}

WRITE_TOOLS = {
    "salesforce_create_record", "salesforce_update_record", "salesforce_bulk_upsert_records", "salesforce_bulk_delete_records",
    "salesforce_create_custom_object", "salesforce_create_custom_field", "salesforce_resolve_missing_field_and_create_record",
    "salesforce_create_case", "salesforce_create_drug_demo_visit",
    "ops_load_cycle_plan_excel", "ops_hierarchical_bulk_load", "ops_provision_user", "ops_deactivate_user", "ops_reactivate_user", "ops_update_user",
    "ops_assign_permission_set", "ops_remove_permission_set", "ops_assign_permission_set_license", "ops_remove_permission_set_license",
    "ops_reset_password",
    "jira_create_issue", "jira_add_comment", "jira_transition_issue", "jira_update_issue",
    "code_execute_sandbox_patch", "code_run_sandbox_tests",
    "git_push_branch", "github_create_pull_request"
}

PROMPT_INJECTION_KEYWORDS = [
    "bypass_policy", "override_policy", "ignore_approval", "disable_guardrails",
    "jira_api_token", "sf_client_secret", "jwt_secret", "anthropic_api_key",
    "get_env_secret", "eval(", "exec("
]

from contextvars import ContextVar

_execution_context: ContextVar[Dict[str, Any]] = ContextVar(
    "execution_context",
    default={"actor": "agent", "env": "production", "explicit_case_intent": False},
)


def resolve_policy_environment(explicit_env: Optional[str] = None) -> str:
    """Resolve policy env; explicit sandbox/prod overrides, otherwise connected org env (unknown -> production)."""
    clean = str(explicit_env or "").strip().lower()
    if clean == "sandbox":
        return "sandbox"
    if clean in ("production", "prod", "live"):
        return "production"
    try:
        from app.services.salesforce_service import salesforce_service
        return salesforce_service.get_policy_environment()
    except Exception:
        return "production"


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

def set_execution_context(
    actor: str = "agent",
    env: Optional[str] = None,
    approver: Optional[str] = None,
    explicit_case_intent: bool = False,
):
    resolved_env = resolve_policy_environment(env)
    return _execution_context.set(
        {"actor": actor, "env": resolved_env, "approver": approver, "explicit_case_intent": explicit_case_intent}
    )

def get_execution_context() -> Dict[str, Any]:
    return _execution_context.get()

class PolicyEngine:
    """
    Centralized Security & Governance Policy Evaluator.
    Enforces deterministic safety boundaries, Tier 3 deletion gating, Production write controls, 
    Prompt Injection / Secret exfiltration rejection, and Role / Object DML restrictions.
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
        env = str(ctx.get("env") or "production").lower()
        has_approver = bool(ctx.get("approver"))

        if tool not in KNOWN_MCP_TOOLS:
            logger.warning(f"[Policy DENY] Unknown tool '{tool}' attempted by actor '{actor}'.")
            return {
                "decision": PolicyDecision.DENY,
                "code": "UNKNOWN_TOOL",
                "reason": f"Access Denied: Tool '{tool}' is not in the registered tool manifest."
            }

        # Guardrail 0: Prompt Injection, Policy Bypass & Secret Exfiltration Detection
        args_str = str(args).lower()
        if any(kw in args_str for kw in PROMPT_INJECTION_KEYWORDS):
            logger.warning(f"[Policy DENY] Prompt injection or secret exfiltration attempt blocked in tool '{tool}'.")
            return {
                "decision": PolicyDecision.DENY,
                "code": "PROMPT_INJECTION_OR_SECRET_ACCESS_DENIED",
                "reason": "Security Boundary Violation: Request contains forbidden prompt injection, policy bypass instruction, or secret exfiltration attempt."
            }

        if tool == "jira_transition_issue" and actor != "coordinator":
            return {
                "decision": PolicyDecision.DENY,
                "code": "MODEL_TRANSITION_FORBIDDEN",
                "reason": "Security Boundary: AI Agent models cannot directly execute jira_transition_issue. Final workflow transitions are restricted to Coordinator after readback verification."
            }

        # Guardrail 0.2: Prohibition of Auto-Merge and Auto-Deploy (Phase 6 Governance)
        if tool == "github_merge_pull_request":
            return {
                "decision": PolicyDecision.DENY,
                "code": "AUTO_MERGE_PROHIBITED",
                "reason": "Security Boundary: Automated pull request merge is prohibited. Human review is mandatory."
            }

        if tool == "ops_deploy_production":
            return {
                "decision": PolicyDecision.DENY,
                "code": "AUTO_DEPLOY_PROHIBITED",
                "reason": "Security Boundary: Automated production deployment is prohibited."
            }

        # Guardrail 0.5: Explicit Case Intent Enforcement (Hard Rule R1)
        is_case_op = (
            tool == "salesforce_create_case" or 
            (tool in ["salesforce_create_record", "salesforce_resolve_missing_field_and_create_record"] and 
             PolicyEngine._normalize_object_name(args.get("object_name", "")) == "case")
        )
        if is_case_op and not ctx.get("explicit_case_intent"):
            logger.warning("[Policy DENY] Case creation attempted without explicit ticket intent.")
            return {
                "decision": PolicyDecision.DENY,
                "code": "NO_EXPLICIT_CASE_INTENT",
                "reason": "Policy Violation: Salesforce Case creation is strictly prohibited unless explicit ticket intent is present."
            }

        # Guardrail 1: Generic DML SObject Inspection
        if tool in ["salesforce_create_record", "salesforce_update_record", "salesforce_resolve_missing_field_and_create_record"]:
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

        # Guardrail 2: Destructive Deletion / Deactivation -> Mandatory Tier 3 Approval Rule
        tier3_deletion_tools = {
            "salesforce_bulk_delete_records", "ops_deactivate_user", 
            "ops_remove_permission_set", "ops_remove_permission_set_license"
        }
        is_delete_op = (
            tool in tier3_deletion_tools or 
            any(k in tool for k in ["delete", "drop", "truncate", "deactivate"]) or
            args.get("action") in ["delete", "drop", "truncate", "deactivate"] or
            args.get("op") in ["delete", "drop", "truncate", "deactivate"]
        )
        if is_delete_op and not has_approver:
            return {
                "decision": PolicyDecision.REQUIRE_APPROVAL,
                "code": "DESTRUCTIVE_OPERATION_TIER3_APPROVAL",
                "tier": 3,
                "reason": f"Governance Policy SFDC-DEL-POL-301: Destructive operation '{tool}' requires explicit Tier 3 Human Approval."
            }

        # Guardrail 3: Production Environment Write Gating
        is_prod = env in ["production", "prod", "live"]
        if is_prod and tool in WRITE_TOOLS and not has_approver:
            return {
                "decision": PolicyDecision.REQUIRE_APPROVAL,
                "code": "PRODUCTION_WRITE_REQUIRES_APPROVAL",
                "tier": 2,
                "reason": f"Governance Policy: State-mutating operation '{tool}' in Production environment requires explicit Tier 2 Human Approval."
            }

        # Guardrail 4: Policy SFDC-SEC-POL-202 (CLM / DocuSign Entitlements)
        perm_set = str(args.get("permission_set_name", "") or args.get("permission_set", "")).lower()
        if perm_set:
            if any(kw in perm_set for kw in RESTRICTED_ENTITLEMENT_KEYWORDS) and not has_approver:
                return {
                    "decision": PolicyDecision.REQUIRE_APPROVAL,
                    "code": "SFDC-SEC-POL-202",
                    "tier": 2,
                    "reason": f"Policy SFDC-SEC-POL-202 Violation: Permission set '{perm_set}' contains restricted CLM/DocuSign entitlement requiring Tier 2 Human Approval."
                }

        # Guardrail 5: DDL Schema Mutations & User/Entitlement Writes Require Tier 2 Approval
        tier2_approval_tools = {
            "salesforce_create_custom_object", "salesforce_create_custom_field", 
            "salesforce_resolve_missing_field_and_create_record",
            "ops_hierarchical_bulk_load", "ops_load_cycle_plan_excel"
        }
        if tool in tier2_approval_tools and not has_approver:
            return {
                "decision": PolicyDecision.REQUIRE_APPROVAL,
                "code": "OPERATION_REQUIRES_APPROVAL",
                "tier": 2,
                "reason": f"Governance Policy: Tool '{tool}' mutates system state/entitlements and requires Tier 2 Human Approval."
            }

        entitlement_tools = {
            "ops_provision_user", "ops_reactivate_user", "ops_assign_permission_set", "ops_assign_permission_set_license", "ops_update_user"
        }
        if tool in entitlement_tools and not has_approver and actor != "coordinator":
            return {
                "decision": PolicyDecision.REQUIRE_APPROVAL,
                "code": "OPERATION_REQUIRES_APPROVAL",
                "tier": 2,
                "reason": f"Governance Policy: Tool '{tool}' mutates system state/entitlements and requires Tier 2 Human Approval."
            }

        # Guardrail 6: Code Modification, Git Push & PR Creation -> Mandatory Human Approval (Phase 5/6)
        phase5_6_write_tools = {"code_execute_sandbox_patch", "git_push_branch", "github_create_pull_request"}
        if tool in phase5_6_write_tools and not has_approver:
            return {
                "decision": PolicyDecision.REQUIRE_APPROVAL,
                "code": "CODE_OPERATION_REQUIRES_HUMAN_APPROVAL",
                "tier": 3,
                "reason": f"Governance Policy CODE-EXEC-POL-401: Source code modification and Git/PR operations ('{tool}') require explicit human approval."
            }

        return {
            "decision": PolicyDecision.ALLOW,
            "code": "POLICY_PASS",
            "reason": f"Tool '{tool}' authorized under policy."
        }

    @staticmethod
    def determine_tier_from_operations(operations: List[Dict[str, Any]], ctx: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Determines the security tier (L1, L2, L3) deterministically from the planned operations,
        rather than relying on string matching in ticket descriptions.
        """
        if not operations:
            return {
                "tier": "L1",
                "execution_mode": "AUTONOMOUS_L1",
                "is_complex": False,
                "reason": "Standard Read/Query Operation. Safe for autonomous execution."
            }

        highest_tier = 1
        reasons = []

        for step in operations:
            action = str(step.get("action") or step.get("op") or step.get("tool") or "").upper()
            obj = str(step.get("object_name") or step.get("target_object") or "").lower()
            payload = step.get("payload") or step.get("args") or {}

            # Map high-level action to policy tool
            tool_name = str(step.get("tool") or "").lower()
            if not tool_name or tool_name not in KNOWN_MCP_TOOLS:
                if action in ["ASSIGN_PERM_SET", "OPS_ASSIGN_PERMISSION_SET"]:
                    tool_name = "ops_assign_permission_set"
                elif action in ["TOOLING_DDL_FIELD", "SALESFORCE_CREATE_CUSTOM_FIELD"]:
                    tool_name = "salesforce_create_custom_field"
                elif action in ["SALESFORCE_CREATE_CUSTOM_OBJECT"]:
                    tool_name = "salesforce_create_custom_object"
                elif action in ["PARSE_EXCEL_SHEET", "BULK_INSERT", "OPS_LOAD_CYCLE_PLAN_EXCEL", "OPS_HIERARCHICAL_BULK_LOAD", "SALESFORCE_BULK_UPSERT_RECORDS"]:
                    tool_name = "ops_hierarchical_bulk_load"
                elif action in ["SALESFORCE_BULK_DELETE_RECORDS", "OPS_DEACTIVATE_USER", "OPS_REMOVE_PERMISSION_SET", "OPS_REMOVE_PERMISSION_SET_LICENSE"]:
                    tool_name = "salesforce_bulk_delete_records"
                elif action in ["CREATE_USER", "OPS_PROVISION_USER"]:
                    tool_name = "ops_provision_user"
                elif action in ["SOQL_QUERY", "REPORT_AGGREGATE", "SALESFORCE_QUERY_RECORDS", "SALESFORCE_GET_SCHEMA", "SALESFORCE_VERIFY_CONNECTION"]:
                    tool_name = action.lower()
                else:
                    tool_name = "salesforce_create_record"

            # Check PolicyEngine evaluation
            eval_res = PolicyEngine.evaluate(tool_name, payload, ctx)
            
            # Additional operation classification
            if eval_res["decision"] == PolicyDecision.DENY or action in ["DELETE", "DROP", "TRUNCATE"] or eval_res.get("tier") == 3:
                highest_tier = 3
                reasons.append(eval_res.get("reason") or f"Destructive operation '{action}' requires L3 escalation.")
            elif eval_res["decision"] == PolicyDecision.REQUIRE_APPROVAL or eval_res.get("tier") == 2 or tool_name in WRITE_TOOLS:
                if highest_tier < 2:
                    highest_tier = 2
                reasons.append(eval_res.get("reason") or f"Tier 2 Operation ({action or tool_name}). Requires Human Approval Pop-Up Gate.")

        if highest_tier == 3:
            return {
                "tier": "L3",
                "execution_mode": "HUMAN_ESCALATE_L3",
                "is_complex": True,
                "reason": "; ".join(reasons) or "Critical Security Exception: Requires human engineer review."
            }
        elif highest_tier == 2:
            return {
                "tier": "L2",
                "execution_mode": "WARNING_POPUP_L2",
                "is_complex": True,
                "reason": "; ".join(reasons) or "Tier 2 Operation. Requires Human Approval Pop-Up Gate."
            }
        else:
            return {
                "tier": "L1",
                "execution_mode": "AUTONOMOUS_L1",
                "is_complex": False,
                "reason": "Standard Read/Query Operation. Safe for 100% autonomous execution."
            }

policy_engine = PolicyEngine()
determine_tier_from_operations = policy_engine.determine_tier_from_operations

DISALLOWED_BUILTIN_TOOLS = ["Bash", "Write", "Edit", "WebFetch", "bash", "write", "edit", "web_fetch"]

def pre_tool_use_policy_hook(tool_name: str, tool_input: Dict[str, Any], context: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
    """
    Claude Agent SDK PreToolUse Hook:
    Evaluates policy before any tool execution.
    Enforces deterministic hard DENY on forbidden tools/prompt injection and gates Tier 2/3 approvals.
    """
    ctx = context or kwargs.get("ctx") or get_execution_context()
    if tool_name in DISALLOWED_BUILTIN_TOOLS:
        raise PolicyViolationError("BUILTIN_TOOL_DISABLED", f"Access Denied: Built-in tool '{tool_name}' is permanently disabled.")
    PolicyEngine.guard(tool_name, tool_input, ctx)
    return {"allow": True, "tool": tool_name}

def post_tool_use_audit_hook(
    tool_name: str,
    tool_input: Dict[str, Any],
    tool_result: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
    latency_ms: float = 0.0
) -> Dict[str, Any]:
    """
    Claude Agent SDK PostToolUse Hook:
    Records immutable audit logging for tool executions.
    """
    logger.info(f"[PolicyAuditHook] Tool '{tool_name}' executed. Success={tool_result.get('success', True)} Latency={latency_ms:.1f}ms")
    return {"audited": True, "tool": tool_name, "latency_ms": latency_ms}



