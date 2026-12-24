import logging
from typing import Dict, Any, List, Optional
from app.models.access_request import AccessRequest
from app.services.access_resolver_service import AccessResolutionResult
from app.services.policy import policy_engine, PolicyDecision

logger = logging.getLogger("access_plan_builder_service")
logger.setLevel(logging.INFO)

RESTRICTED_KEYWORDS = ["clm", "docusign"]
FORBIDDEN_PROFILES = ["system administrator", "systemadmin", "sysadmin"]

OP_TO_TOOL_MAP = {
    "provision_user": "ops_provision_user",
    "deactivate_user": "ops_deactivate_user",
    "reactivate_user": "ops_reactivate_user",
    "assign_permission_set": "ops_assign_permission_set",
    "remove_permission_set": "ops_remove_permission_set",
    "assign_permission_set_license": "ops_assign_permission_set_license",
    "remove_permission_set_license": "ops_remove_permission_set_license"
}

class AccessPlanBuilderService:
    """
    Plan Builder & Tier Decision Engine:
    Constructs an immutable execution plan detailing 'before' state, exact ordered DML operations, 
    and 'expected_after' state. Evaluates deterministic policy & per-project config tier rules.
    """

    def build_plan(
        self, 
        issue_key: str, 
        req: AccessRequest, 
        res: AccessResolutionResult, 
        project_config: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        
        project_config = project_config or {}
        jira_key = (issue_key.split("-")[0] if "-" in issue_key else issue_key).upper()
        from app.services.salesforce_service import salesforce_service
        env = (req.environment or project_config.get("default_env") or salesforce_service.get_policy_environment()).lower()

        # Build initial 'before' state
        before_state = {
            "is_active": res.user_data.get("IsActive", True) if res.user_data else (False if req.family == "create_user" else None),
            "profile": res.user_data.get("ProfileName") if res.user_data else None,
            "role": res.user_data.get("UserRoleName") if res.user_data else None,
            "permission_sets": [ps["Label"] for ps in res.current_permission_sets] if res.current_permission_sets else []
        }

        operations = []
        expected_perm_sets = list(before_state["permission_sets"])

        # ---------------------------------------------------------------------
        # 1. BUILD OPERATIONS & EXPECTED AFTER STATE
        # ---------------------------------------------------------------------
        if req.family == "create_user":
            u_email = req.user_email or (f"{req.first_name.lower().strip()}.{req.last_name.lower().strip()}@dev-ed.com" if (req.first_name and req.last_name) else "user@dev-ed.com")
            operations.append({
                "op": "provision_user",
                "email": u_email,
                "first_name": req.first_name,
                "last_name": req.last_name,
                "profile_name": req.profile or "Standard User",
                "request_key": f"{issue_key}:provision_user:{u_email}"
            })
            expected_after = {
                "is_active": True,
                "profile": req.profile or "Standard User",
                "role": req.role,
                "permission_sets": []
            }

        elif req.family in ["reactivate_user", "activate_user"]:
            u_name = res.user_data.get("Username") if res.user_data else (req.user_email or req.username)
            operations.append({
                "op": "reactivate_user",
                "username_or_email": u_name,
                "request_key": f"{issue_key}:reactivate_user:{u_name}"
            })
            expected_after = dict(before_state)
            expected_after["is_active"] = True

        elif req.family == "deactivate_user":
            u_name = res.user_data.get("Username") if res.user_data else (req.user_email or req.username)
            operations.append({
                "op": "deactivate_user",
                "username_or_email": u_name,
                "request_key": f"{issue_key}:deactivate_user:{u_name}"
            })
            expected_after = dict(before_state)
            expected_after["is_active"] = False

        elif req.family == "add_permission_set":
            u_name = res.user_data.get("Username") if res.user_data else (req.user_email or req.username)
            current_ps_names = {ps["Name"].lower() for ps in res.current_permission_sets} | {ps["Label"].lower() for ps in res.current_permission_sets}

            for ps in res.permission_sets_to_add:
                ps_name = ps["Name"]
                ps_label = ps["Label"]
                lic_id = ps.get("LicenseId")

                if ps_name.lower() in current_ps_names or ps_label.lower() in current_ps_names:
                    operations.append({
                        "op": "assign_permission_set",
                        "permission_set_name": ps_name,
                        "status": "already_done",
                        "request_key": f"{issue_key}:assign_ps:{ps_name}"
                    })
                else:
                    # License dependency ordering: License FIRST, then PermSet
                    if lic_id:
                        lic_info = next((l for l in res.required_licenses if l["Id"] == lic_id), None)
                        if lic_info:
                            operations.append({
                                "op": "assign_permission_set_license",
                                "username_or_email": u_name,
                                "license_developer_name": lic_info["DeveloperName"],
                                "request_key": f"{issue_key}:assign_psl:{lic_info['DeveloperName']}"
                            })

                    operations.append({
                        "op": "assign_permission_set",
                        "username_or_email": u_name,
                        "permission_set_name": ps_name,
                        "permission_set_label": ps_label,
                        "request_key": f"{issue_key}:assign_ps:{ps_name}"
                    })

                    if ps_label not in expected_perm_sets:
                        expected_perm_sets.append(ps_label)

            expected_after = dict(before_state)
            expected_after["permission_sets"] = expected_perm_sets

        elif req.family == "remove_permission_set":
            u_name = res.user_data.get("Username") if res.user_data else (req.user_email or req.username)
            current_ps_names = {ps["Name"].lower() for ps in res.current_permission_sets} | {ps["Label"].lower() for ps in res.current_permission_sets}

            for ps in res.permission_sets_to_remove:
                ps_name = ps["Name"]
                ps_label = ps["Label"]

                if ps_name.lower() not in current_ps_names and ps_label.lower() not in current_ps_names:
                    operations.append({
                        "op": "remove_permission_set",
                        "permission_set_name": ps_name,
                        "status": "already_done",
                        "request_key": f"{issue_key}:remove_ps:{ps_name}"
                    })
                else:
                    # License dependency ordering: PermSet FIRST, then License
                    operations.append({
                        "op": "remove_permission_set",
                        "username_or_email": u_name,
                        "permission_set_name": ps_name,
                        "permission_set_label": ps_label,
                        "request_key": f"{issue_key}:remove_ps:{ps_name}"
                    })

                    expected_perm_sets = [p for p in expected_perm_sets if p.lower() not in [ps_name.lower(), ps_label.lower()]]

            expected_after = dict(before_state)
            expected_after["permission_sets"] = expected_perm_sets

        else:
            expected_after = dict(before_state)

        # ---------------------------------------------------------------------
        # 2. EVALUATE TIER & APPROVAL RULES (Stricter Rule Wins)
        # ---------------------------------------------------------------------
        tier = 1
        requires_approval = False
        approval_reasons = []
        policy_code = None

        # Rule A: Admin Profile Requested
        if req.profile and req.profile.strip().lower() in FORBIDDEN_PROFILES:
            tier = 2
            requires_approval = True
            policy_code = "FORBIDDEN_PROFILES"
            approval_reasons.append("Policy DENY: Assigning System Administrator profile is strictly forbidden.")

        # Rule B: Restricted Permission Sets (CLM / DocuSign)
        for ps in res.permission_sets_to_add:
            p_name_lower = ps.get("Name", "").lower()
            p_label_lower = ps.get("Label", "").lower()
            if any(kw in p_name_lower or kw in p_label_lower for kw in RESTRICTED_KEYWORDS):
                tier = 2
                requires_approval = True
                policy_code = policy_code or "SFDC-SEC-POL-202"
                approval_reasons.append(f"Policy SFDC-SEC-POL-202: Permission set '{ps.get('Label')}' contains restricted CLM/DocuSign entitlement requiring Tier 2 human approval.")

        # Rule C: Production Environment Approval Rule
        if env in ["prod", "production"]:
            if not req.approver_email:
                tier = 2
                requires_approval = True
                policy_code = policy_code or "PRODUCTION_WRITE_REQUIRES_APPROVAL"
                approval_reasons.append(f"Governance Policy: User modifications in Production environment ({env}) require an explicit authenticated approver.")

        # Rule D: Errors or Ambiguities in Resolution
        if not res.success or res.ambiguity_errors or res.missing_records:
            tier = 2
            requires_approval = True
            for amb in res.ambiguity_errors:
                approval_reasons.append(f"Resolution Warning: {amb}")
            for mis in res.missing_records:
                approval_reasons.append(f"Missing Record: {mis}")
            if not approval_reasons:
                approval_reasons.append("Resolution Ambiguity: Missing or ambiguous records require human intervention.")

        # Rule E: Policy Engine Guardrail Evaluation on Planned Operations
        for op in operations:
            op_name = op.get("op")
            tool_name = OP_TO_TOOL_MAP.get(op_name)
            if tool_name:
                args = dict(op)
                args.pop("op", None)
                p_eval = policy_engine.evaluate(tool_name, args, {
                    "actor": "agent",
                    "env": env,
                    "approver": req.approver_email
                })
                if p_eval.get("decision") == PolicyDecision.REQUIRE_APPROVAL:
                    requires_approval = True
                    op_tier = p_eval.get("tier", 2)
                    tier = max(tier, op_tier)
                    p_code = p_eval.get("code")
                    p_reason = p_eval.get("reason")
                    if p_code and not policy_code:
                        policy_code = p_code
                    if p_reason and p_reason not in approval_reasons:
                        approval_reasons.append(p_reason)

        summary_reason = " • ".join(approval_reasons) if approval_reasons else f"Automated {req.family} operations"

        return {
            "ticket_key": issue_key,
            "jira_project_key": jira_key,
            "env": env,
            "family": req.family,
            "target_user_id": res.user_data.get("Id") if res.user_data else None,
            # Carried so the pre-flight check and the record of what happened can reason about
            # licences without querying Salesforce again.
            "user_license_name": res.user_data.get("UserLicenseName") if res.user_data else None,
            "permission_set_licenses": [
                lic.get("DeveloperName") for lic in (res.required_licenses or []) if lic.get("DeveloperName")
            ],
            "operations": operations,
            "before": before_state,
            "expected_after": expected_after,
            "tier": tier,
            "requires_approval": requires_approval,
            "approval_reasons": approval_reasons,
            "policy_code": policy_code or ("SFDC-DEL-POL-301" if any(op.get("op") == "deactivate_user" for op in operations) else None),
            "plan_summary": summary_reason,
            "classification": {
                "complexity_reason": summary_reason,
                "is_complex": requires_approval,
                "agent_assigned": "Identity & Access Specialist Agent"
            },
            "approver_email": req.approver_email
        }

access_plan_builder_service = AccessPlanBuilderService()
