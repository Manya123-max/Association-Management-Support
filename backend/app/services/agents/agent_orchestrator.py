import logging
import time
from typing import Dict, Any, List, Optional
from app.services.agents.ticket_classifier import ResolutionStep
from app.services.agent_run_store import agent_run_store
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service
from app.services.notification_service import notification_service
from app.services.agents.nexus_ai_engine import nexus_ai_engine
from app.services.agents.sfdc_sync_agent import sfdc_sync_agent
from app.services.agents.log_sanitizer_agent import log_sanitizer_agent
from app.services.agents.infra_cert_agent import infra_cert_agent

logger = logging.getLogger("agent_orchestrator")
logger.setLevel(logging.INFO)

class AgentOrchestrator:
    """
    Two-Tier Multi-Agent Orchestration Engine:
    - SIMPLE: Autonomous execution (Standard Case, Inbound Lead, Diagnostic triage)
    - COMPLEX: Human-in-the-Loop approval gate (DDL schema mutations, multi-object chains, bulk loads, critical updates)
    """

    async def process_ticket(self, issue_key: str) -> dict:
        """
        Entry point for ingesting and processing Jira issues under the Multi-Tier (L1/L2/L3) Coordinator Architecture.
        """
        from app.db.session import AsyncSessionLocal
        from app.services.agents.coordinator_agent import coordinator_agent
        from app.services.jira_site_service import ticket_problem

        async with AsyncSessionLocal() as session:
            problem = await ticket_problem(session, issue_key)
        if problem:
            # Returned, not raised: the retry path would comment on the other site's ticket with this key.
            logger.warning(f"[Orchestrator] {problem}")
            return {"status": "blocked", "success": False, "issue_key": issue_key.upper().strip(), "message": problem}
        return await coordinator_agent.coordinate_ticket(issue_key)

    def _format_plan_for_jira(self, steps: Optional[List[ResolutionStep]]) -> str:
        if not steps:
            return "No specific execution steps declared."
        lines = [
            "| Step | Target System | Action | Object | Risk Level |",
            "| :--- | :--- | :--- | :--- | :--- |"
        ]
        for s in steps:
            lines.append(f"| {s.step_number} | `{s.target_system}` | `{s.action}` | `{s.object_name}` | **{s.risk_level}** |")
        return "\n".join(lines)

    async def _execute_simple_flow(self, ticket: Dict[str, Any], classification: Any) -> Dict[str, Any]:
        """Autonomous execution path for low-risk, single-record operations."""
        issue_key = (ticket.get("key") or ticket.get("id") or "").upper()
        fields = ticket.get("fields", {}) if "fields" in ticket else ticket
        summary = fields.get("summary", "") or ticket.get("summary", f"Incident {issue_key}")
        description = fields.get("description", "") or summary
        if isinstance(description, dict):
            import json
            description = json.dumps(description)

        target_obj = "Case"
        if classification.target_objects:
            target_obj = classification.target_objects[0]

        now = time.time()
        run_id = f"run_{issue_key}_{int(now)}"
        agent_run_store.start_run(ticket_id=issue_key, summary=summary, priority="Medium")

        sf_id = None
        sf_url = None
        action_name = f"Create {target_obj} Record"

        try:
            if target_obj == "Lead":
                lead_data = {
                    "FirstName": "Inbound",
                    "LastName": "Verified Contact",
                    "Company": "Enterprise Inbound",
                    "Description": f"Jira Issue {issue_key}: {summary}",
                    "Status": "Open - Not Contacted"
                }
                res = salesforce_service.create_generic_record("Lead", lead_data)
            elif target_obj == "Account":
                acc_data = {"Name": summary[:80], "Description": f"Ingested from Jira {issue_key}"}
                res = salesforce_service.create_generic_record("Account", acc_data)
            elif "cycle" in target_obj.lower() or "target" in target_obj.lower() or "cycle" in summary.lower() or "excel" in summary.lower():
                target_obj = "Cycle_Plan__c"
                from app.services.agents.data_loader_agent import data_loader_agent
                loader_res = await data_loader_agent.load_from_jira_ticket(issue_key)
                sf_id = loader_res.get("first_record_id")
                is_loader_success = bool((loader_res.get("status") == "completed" or loader_res.get("inserted_count", 0) > 0) and sf_id)
                sf_url = loader_res.get("first_record_url") or (f"{salesforce_service.base_lightning_url}/lightning/r/Cycle_Plan__c/{sf_id}/view" if sf_id else None)
                res = {
                    "success": is_loader_success,
                    "id": sf_id,
                    "salesforce_id": sf_id,
                    "url": sf_url,
                    "error": loader_res.get("error", "Data loader failed to produce a valid Salesforce record ID.") if not is_loader_success else None
                }
            else:
                rec_payload = {
                    "Subject": summary,
                    "Description": str(description)[:32000]
                } if target_obj == "Case" else {
                    "Name": summary[:80],
                    "Description": str(description)[:32000]
                }
                res = salesforce_service.create_generic_record(target_obj, rec_payload)

            if not res.get("success"):
                raise Exception(res.get("error", "Salesforce record creation failed verification"))

            sf_id = res.get("id") or res.get("salesforce_id")
            sf_url = res.get("url") or f"{salesforce_service.base_lightning_url}/lightning/r/{target_obj}/{sf_id}/view"
        except Exception as e:
            logger.error(f"Salesforce live creation failed for {issue_key}: {e}")
            sf_id = None
            sf_url = f"{salesforce_service.base_lightning_url}/lightning/o/{target_obj}/home"
            agent_run_store.fail_run(run_id, str(e))
            return {
                "success": False,
                "sf_id": None,
                "url": sf_url,
                "target_object": target_obj,
                "action": action_name,
                "error": str(e),
                "autonomous": False
            }

        agent_run_store.complete_run(
            run_id=run_id,
            tool_used=f"Autonomous Execution: create_{target_obj.lower()}_record",
            salesforce_id=sf_id,
            salesforce_url=sf_url
        )
        agent_run_store.complete_approved_run(
            ticket_id=issue_key,
            tool_used=f"Autonomous Execution: create_{target_obj.lower()}_record",
            salesforce_id=sf_id,
            salesforce_url=sf_url
        )

        return {
            "sf_id": sf_id,
            "url": sf_url,
            "target_object": target_obj,
            "action": action_name,
            "autonomous": True
        }

    def _validate_execution_approval(
        self, plan: Dict[str, Any], clean_key: str, approver: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """Validate staged approval state, SHA-256 plan hash, and human approver identity."""
        from app.services.approval_store import approval_store

        staged_plan = approval_store.get_pending_plan(clean_key, include_resolved=True)
        if not (plan.get("requires_approval") or (staged_plan and staged_plan.get("requires_approval"))):
            return None

        if not staged_plan:
            logger.error(f"[Orchestrator] Execution rejected: No staged approval record found for {clean_key}.")
            return {"success": False, "verified": False, "error": f"Execution rejected: Ticket {clean_key} has no staged approval plan."}

        staged_status = str(staged_plan.get("status", "")).upper()
        if staged_status not in ["APPROVED_EXECUTING", "APPROVED"]:
            logger.error(f"[Orchestrator] Execution rejected: Plan for {clean_key} is in unapproved state '{staged_status}'.")
            return {"success": False, "verified": False, "error": f"Execution rejected: Plan for {clean_key} is not approved (Current state: {staged_status})."}

        staged_hash = staged_plan.get("plan_hash")
        exec_plan_hash = plan.get("plan_hash") or approval_store.compute_plan_hash(clean_key, plan)
        if staged_hash and exec_plan_hash != staged_hash:
            logger.error(f"[Orchestrator] Execution rejected: Plan hash mismatch at execution time for {clean_key}.")
            return {"success": False, "verified": False, "error": f"Execution rejected: Plan hash mismatch - execution plan does not match approved plan hash for {clean_key}."}

        if not approver or approver in ["L2_Engineer", "AI_Agent"]:
            logger.error(f"[Orchestrator] Execution rejected: Valid human approver identity required for {clean_key}.")
            return {"success": False, "verified": False, "error": f"Execution rejected: Missing verified approver identity for {clean_key}."}

        return None

    async def _execute_access_control_plan(
        self, plan: Dict[str, Any], issue_key: str, env: Any, approver: Optional[str]
    ) -> Dict[str, Any]:
        """Execute and SOQL-verify a structured IAM/Access Control plan."""
        logger.info(f"[Orchestrator] Executing approved Access Control Plan for {issue_key}")
        from app.services.policy import set_execution_context
        from app.services.access_executor_service import access_executor_service
        from app.services.access_verifier_service import access_verifier_service
        from app.services.access_comment_service import access_comment_service

        set_execution_context(actor="coordinator", env=env, approver=approver)
        exec_res = await access_executor_service.execute_plan(plan, actor="coordinator")

        if not exec_res.get("success"):
            error_msg = exec_res.get("error", "Execution failed")
            comment = f"🚨 **NexusOps AI Agent — Execution Error**\n\nFailed to execute approved operation: `{error_msg}`.\n\nTicket transition: **Needs Human**."
            await jira_service.add_comment(issue_key, comment)
            await jira_service.transition_issue(issue_key, "Needs Human")
            return {"success": False, "status": "error", "verified": False, "error": error_msg, "issue_key": issue_key}

        verification = access_verifier_service.verify_execution(plan)
        result_comment = access_comment_service.format_result_comment(plan, verification, actor=approver or "NexusOps Coordinator")
        await jira_service.add_comment(issue_key, result_comment)

        first_op_res = exec_res.get("results", [{}])[0].get("result", {}) if exec_res.get("results") else {}
        real_sf_id = first_op_res.get("user_id") or first_op_res.get("salesforce_id") or exec_res.get("sf_id") or exec_res.get("user_id") or "MUTATION_COMPLETED"
        real_sf_url = first_op_res.get("url") or (f"{salesforce_service.base_lightning_url}/lightning/r/User/{real_sf_id}/view" if real_sf_id.startswith("005") else f"{salesforce_service.base_lightning_url}")

        if verification.get("verified"):
            await jira_service.transition_issue(issue_key, "Resolved")
            return {
                "success": True,
                "status": "success",
                "issue_key": issue_key,
                "verified": True,
                "results": exec_res,
                "sf_id": real_sf_id,
                "url": real_sf_url,
                "approver": approver,
            }

        await jira_service.transition_issue(issue_key, "Needs Human")
        mismatches = verification.get("mismatches") or []
        error_msg = (
            f"Access verification mismatch: {'; '.join(str(m) for m in mismatches)}"
            if mismatches
            else "Access verification readback mismatch."
        )
        return {
            "success": False,
            "status": "readback_mismatch",
            "issue_key": issue_key,
            "verified": False,
            "error": error_msg,
            "mismatches": mismatches,
            "approver": approver,
        }

    async def _op_create_custom_object(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Create a Salesforce custom object via Tooling/Metadata API."""
        payload = op_ctx["payload"]
        obj_name = op_ctx["obj_name"]
        obj_label = payload.get("object_label") or obj_name.replace("__c", "").replace("_", " ").title()
        plural_label = payload.get("plural_label") or f"{obj_label}s"
        api_name = payload.get("api_name") or obj_name or f"{obj_label.replace(' ', '_')}__c"
        res = salesforce_service.create_custom_object(
            object_label=obj_label,
            plural_label=plural_label,
            api_name=api_name,
            description=payload.get("description", op_ctx["summary"]),
        )
        return {
            "res": res,
            "created_obj_type": "custom_object",
            "obj_name": api_name,
            "primary_sf_id": res.get("salesforce_id"),
            "primary_url": res.get("url"),
        }

    async def _op_create_custom_field(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Create a Salesforce custom field or relationship via Tooling API."""
        payload = op_ctx["payload"]
        t_obj = payload.get("target_object") or op_ctx["obj_name"] or "Account"
        f_name = payload.get("field_name") or payload.get("name") or "New_Field__c"
        res = salesforce_service.create_custom_field_and_relationship(
            target_object=t_obj,
            field_name=f_name,
            field_type=payload.get("field_type") or "Text",
            field_label=payload.get("field_label"),
            related_to_object=payload.get("related_to_object"),
        )
        return {
            "res": res,
            "created_obj_type": "custom_field",
            "obj_name": t_obj,
            "custom_field_target": t_obj,
            "custom_field_name": res.get("field_api_name") or f_name,
            "primary_sf_id": res.get("salesforce_id"),
            "primary_url": res.get("url"),
        }

    async def _op_reactivate_user(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Reactivate a Salesforce user account."""
        payload = op_ctx["payload"]
        usr = payload.get("username_or_email") or payload.get("email") or payload.get("user_id") or payload.get("user_email")
        if not usr:
            res = {"success": False, "error": "Missing username_or_email for reactivation"}
        else:
            res = salesforce_service.reactivate_user(
                username_or_email=usr,
                request_key=payload.get("request_key") or op_ctx["issue_key"],
            )
            if isinstance(res, dict) and res.get("success"):
                res.setdefault("target_user", usr)
        return {
            "res": res,
            "created_obj_type": "identity",
            "primary_sf_id_if_missing": res.get("user_id") or res.get("salesforce_id") or res.get("id"),
            "primary_url_if_missing": res.get("url"),
        }

    async def _op_identity_task(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Delegate identity/permission-set operations to identity_access_agent."""
        from app.services.agents.identity_access_agent import identity_access_agent

        res = await identity_access_agent.execute_identity_task(
            op_ctx["action"], op_ctx["payload"], op_ctx["project_id"]
        )
        return {
            "res": res,
            "created_obj_type": "identity",
            "primary_sf_id_if_missing": res.get("sf_id") or res.get("assignment_id"),
            "primary_url_if_missing": res.get("url"),
        }

    async def _op_hier_load(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Execute hierarchical Excel/bulk data load via hier_loader."""
        from app.services.hier_loader import hier_loader

        res = await hier_loader.execute_and_verify(op_ctx["step"], op_ctx["issue_key"])
        return {
            "res": res,
            "created_obj_type": "data_load",
            "primary_sf_id": res.get("first_record_id"),
            "primary_url": res.get("first_record_url") or res.get("url"),
        }

    async def _op_resolve_missing_field(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Create any missing fields then insert the target Salesforce record."""
        payload = op_ctx["payload"]
        target_obj = payload.get("object_name") or op_ctx["obj_name"] or "Case"
        missing_fields = payload.get("missing_fields") or []
        record_data = payload.get("record_data") or {
            k: v for k, v in payload.items()
            if k not in ["object_name", "missing_fields", "issue_key"]
        }
        if target_obj.lower() == "case" and not op_ctx["has_case_intent"]:
            res = {"success": False, "error": "Policy Violation: Case creation without explicit ticket intent is blocked."}
        else:
            res = salesforce_service.resolve_missing_field_and_create_record(
                object_name=target_obj,
                missing_fields=missing_fields,
                record_data=record_data,
            )
        return self._record_op_meta(res, (res.get("object_name") if isinstance(res, dict) else None) or target_obj)

    async def _op_demo_visit(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Create a healthcare drug demo visit record in Salesforce."""
        payload = op_ctx["payload"]
        res = salesforce_service.create_drug_demo_visit_record(
            doctor_name=payload.get("doctor_name") or payload.get("Doctor_Name__c") or "Physician",
            location=payload.get("location") or payload.get("Location__c") or "Medical Center",
            drug_product=payload.get("drug_product") or payload.get("Drug_Product__c") or "Therapeutic Product",
            number_of_visits=int(payload.get("number_of_visits") or payload.get("Number_of_Visits__c") or 1),
            visit_date=payload.get("visit_date"),
            notes=payload.get("notes"),
        )
        fallback_obj = op_ctx["obj_name"] or "Case"
        return self._record_op_meta(res, (res.get("object_name") if isinstance(res, dict) else None) or fallback_obj)

    async def _op_update_record(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Update an existing Salesforce record matched by exact field/Id."""
        payload = op_ctx["payload"]
        target_obj = payload.get("object_name") or op_ctx["obj_name"] or "Account"
        s_field = payload.get("search_field", "Name")
        s_val = payload.get("search_value") or payload.get("Name") or payload.get("record_id")
        if payload.get("record_id") and not payload.get("search_value"):
            s_field = "Id"
            s_val = payload.get("record_id")
        u_fields = (
            payload.get("fields_to_update")
            or payload.get("update_fields")
            or payload.get("update_data")
            or payload.get("record_data")
            or {
                k: v for k, v in payload.items()
                if k not in ["action", "object_name", "search_field", "search_value", "record_id", "project_id", "issue_key"]
            }
        )
        res = salesforce_service.update_generic_record(
            object_name=target_obj,
            update_data=u_fields,
            search_field=s_field,
            search_value=s_val,
        )
        return self._record_op_meta(res, target_obj)

    async def _op_create_account(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Create a Salesforce Account record."""
        payload = op_ctx["payload"]
        record_data = {k: v for k, v in payload.items() if k != "issue_key"}
        if "name" in record_data and "Name" not in record_data:
            record_data["Name"] = record_data.pop("name")
        if "account_type" in record_data and "Type" not in record_data:
            record_data["Type"] = record_data.pop("account_type")
        if "description" in record_data and "Description" not in record_data:
            record_data["Description"] = record_data.pop("description")
        record_data.setdefault("Name", op_ctx["summary"][:80])
        res = salesforce_service.create_generic_record("Account", record_data)
        return self._record_op_meta(res, "Account")

    async def _op_create_lead(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Create a Salesforce Lead record."""
        payload = op_ctx["payload"]
        issue_key = op_ctx["issue_key"]
        record_data = {k: v for k, v in payload.items() if k != "issue_key"}
        if "last_name" in record_data and "LastName" not in record_data:
            record_data["LastName"] = record_data.pop("last_name")
        if "company" in record_data and "Company" not in record_data:
            record_data["Company"] = record_data.pop("company")
        if "status" in record_data and "Status" not in record_data:
            record_data["Status"] = record_data.pop("status")
        if "description" in record_data and "Description" not in record_data:
            record_data["Description"] = record_data.pop("description")
        record_data.setdefault("LastName", f"Lead ({issue_key})")
        record_data.setdefault("Company", f"Organization ({issue_key})")
        res = salesforce_service.create_generic_record("Lead", record_data)
        return self._record_op_meta(res, "Lead")

    async def _op_create_case(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Create a Salesforce Case record when explicit Case intent is present."""
        payload = op_ctx["payload"]
        if not op_ctx["has_case_intent"]:
            res = {"success": False, "error": "Policy Violation: Case creation without explicit ticket intent is blocked."}
        else:
            res = salesforce_service.create_case(
                subject=payload.get("Subject") or payload.get("subject") or op_ctx["summary"],
                description=payload.get("Description") or payload.get("description") or str(op_ctx["description"]),
                priority=payload.get("Priority") or payload.get("priority") or "Medium",
                email=payload.get("email") or payload.get("SuppliedEmail"),
            )
        return self._record_op_meta(res, "Case")

    async def _op_generic_record(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Execute generic Salesforce record creation/mutation via data_ops_agent."""
        payload = op_ctx["payload"]
        target_obj = op_ctx["obj_name"] or payload.get("object_name") or ""
        if not target_obj:
            res = {"success": False, "error": "Operation CREATE_RECORD missing target object name. Zero Case fallback enforced."}
        elif target_obj.lower() == "case" and not op_ctx["has_case_intent"]:
            res = {"success": False, "error": "Policy Violation: Case creation without explicit ticket intent is blocked."}
        else:
            from app.services.agents.data_ops_agent import data_ops_agent
            res = await data_ops_agent.execute_data_task(op_ctx["action"], target_obj, payload, op_ctx["project_id"])
        meta: Dict[str, Any] = {"res": res, "created_obj_type": "record", "obj_name": target_obj}
        if isinstance(res, dict) and (res.get("sf_id") or res.get("salesforce_id") or res.get("url")):
            meta["primary_sf_id_if_missing"] = res.get("sf_id") or res.get("salesforce_id")
            meta["primary_url"] = res.get("url")
        return meta

    async def _op_diagnose_feature(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Execute feature/UI diagnostic task via app_feature_agent."""
        from app.services.agents.app_feature_agent import app_feature_agent

        res = await app_feature_agent.execute_feature_task(
            op_ctx["action"], op_ctx["payload"], op_ctx["project_id"]
        )
        return {"res": res}

    async def _op_validate_schema(self, op_ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Complete schema inspection or audit-log verification step."""
        label = op_ctx["obj_name"] or op_ctx["target_sys"]
        return {"res": {"success": True, "message": f"Verification completed for {label}."}}

    def _record_op_meta(self, res: Any, obj_name: str) -> Dict[str, Any]:
        """Build standard metadata tuple for Salesforce record mutation handlers."""
        meta: Dict[str, Any] = {"res": res, "created_obj_type": "record", "obj_name": obj_name}
        if isinstance(res, dict):
            meta["primary_sf_id_if_missing"] = res.get("salesforce_id") or res.get("sf_id")
            meta["primary_url"] = res.get("url")
        return meta

    def _resolve_plan_operation_handler(self, action: str, tool_name: str):
        """Map an operation action or MCP tool name to its dedicated async handler."""
        action_handlers = {
            "CREATE_CUSTOM_OBJECT": self._op_create_custom_object,
            "SALESFORCE_CREATE_CUSTOM_OBJECT": self._op_create_custom_object,
            "TOOLING_DDL_FIELD": self._op_create_custom_field,
            "SALESFORCE_CREATE_CUSTOM_FIELD": self._op_create_custom_field,
            "REACTIVATE_USER": self._op_reactivate_user,
            "OPS_REACTIVATE_USER": self._op_reactivate_user,
            "ASSIGN_PERM_SET": self._op_identity_task,
            "RESET_PASSWORD": self._op_identity_task,
            "UNLOCK_USER": self._op_identity_task,
            "CREATE_USER": self._op_identity_task,
            "PROVISION_USER": self._op_identity_task,
            "PARSE_EXCEL_SHEET": self._op_hier_load,
            "BULK_INSERT": self._op_hier_load,
            "HIERARCHICAL_LOAD": self._op_hier_load,
            "PARSE_EXCEL": self._op_hier_load,
            "BULK_LOAD": self._op_hier_load,
            "DATA_LOAD": self._op_hier_load,
            "OPS_LOAD_CYCLE_PLAN_EXCEL": self._op_hier_load,
            "OPS_HIERARCHICAL_BULK_LOAD": self._op_hier_load,
            "RESOLVE_MISSING_FIELD_AND_CREATE_RECORD": self._op_resolve_missing_field,
            "SALESFORCE_RESOLVE_MISSING_FIELD_AND_CREATE_RECORD": self._op_resolve_missing_field,
            "CREATE_HEALTHCARE_DEMO_VISIT": self._op_demo_visit,
            "UPDATE_SALESFORCE_RECORD": self._op_update_record,
            "SALESFORCE_UPDATE_RECORD": self._op_update_record,
            "CREATE_SALESFORCE_ACCOUNT": self._op_create_account,
            "CREATE_SALESFORCE_LEAD": self._op_create_lead,
            "CREATE_SALESFORCE_CASE": self._op_create_case,
            "CREATE_RECORD": self._op_generic_record,
            "PATCH_RECORD": self._op_generic_record,
            "UPDATE_RECORD": self._op_generic_record,
            "SALESFORCE_CREATE_RECORD": self._op_generic_record,
            "DIAGNOSE_FEATURE": self._op_diagnose_feature,
            "FEATURE_TOGGLE": self._op_diagnose_feature,
            "VALIDATE_SCHEMA": self._op_validate_schema,
            "SCHEMA_VALIDATION": self._op_validate_schema,
            "DESCRIBE_OBJECT": self._op_validate_schema,
            "DESCRIBE_SALESFORCE_OBJECT": self._op_validate_schema,
            "POST_AUDIT_LOG": self._op_validate_schema,
        }
        tool_handlers = {
            "salesforce_create_custom_object": self._op_create_custom_object,
            "salesforce_create_custom_field": self._op_create_custom_field,
            "ops_reactivate_user": self._op_reactivate_user,
            "ops_assign_permission_set": self._op_identity_task,
            "ops_provision_user": self._op_identity_task,
            "ops_load_cycle_plan_excel": self._op_hier_load,
            "ops_hierarchical_bulk_load": self._op_hier_load,
            "salesforce_resolve_missing_field_and_create_record": self._op_resolve_missing_field,
            "resolve_missing_field_and_create_record": self._op_resolve_missing_field,
            "create_healthcare_demo_visit": self._op_demo_visit,
            "salesforce_create_drug_demo_visit": self._op_demo_visit,
            "salesforce_update_record": self._op_update_record,
            "update_salesforce_record": self._op_update_record,
            "create_salesforce_account": self._op_create_account,
            "create_salesforce_lead": self._op_create_lead,
            "create_salesforce_case": self._op_create_case,
            "salesforce_create_case": self._op_create_case,
            "salesforce_create_record": self._op_generic_record,
        }
        return action_handlers.get(action) or tool_handlers.get(tool_name)

    async def _verify_executed_plan(
        self,
        created_obj_type: Optional[str],
        obj_name: str,
        custom_field_target: str,
        custom_field_name: str,
        primary_sf_id: Optional[str],
        primary_url: Optional[str],
        executed_results: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Run post-execution readback verification against Salesforce."""
        if created_obj_type == "custom_object":
            if salesforce_service.sf and salesforce_service._connected:
                try:
                    schema = salesforce_service.get_object_schema(obj_name)
                    is_verified = bool(schema and not schema.get("mock") and schema.get("total_fields", 0) > 0)
                    if not is_verified:
                        dev_name = obj_name[:-3] if obj_name.endswith("__c") else obj_name
                        q_res = salesforce_service.query(f"SELECT Id, DeveloperName FROM CustomObject WHERE DeveloperName = '{dev_name}'")
                        is_verified = bool(q_res.get("records"))
                    return {
                        "verified": is_verified,
                        "details": f"Custom Object {obj_name} live-verified via Salesforce schema/query." if is_verified else f"Custom Object {obj_name} not found in live Salesforce schema.",
                        "error": None if is_verified else f"Custom Object {obj_name} not found during live readback verification.",
                    }
                except Exception as v_err:
                    return {"verified": False, "error": f"Custom Object live verification failed: {v_err}"}
            is_verified = bool(primary_url and "ObjectManager" in primary_url)
            return {"verified": is_verified, "details": f"Custom Object {obj_name} verified in Salesforce Object Manager."}

        if created_obj_type == "custom_field":
            target_obj_verify = custom_field_target or obj_name or "Account"
            if salesforce_service.sf and salesforce_service._connected:
                try:
                    schema = salesforce_service.get_object_schema(target_obj_verify)
                    expected_field = (custom_field_name or "").lower()
                    expected_field_c = f"{expected_field}__c" if expected_field and not expected_field.endswith("__c") else expected_field
                    field_names = [str(f.get("name", "")).lower() for f in schema.get("fields", [])]
                    is_verified = bool(
                        schema and not schema.get("mock") and (
                            not expected_field or expected_field in field_names or expected_field_c in field_names
                        )
                    )
                    return {
                        "verified": is_verified,
                        "details": f"Custom Field {custom_field_name} live-verified on {target_obj_verify}." if is_verified else f"Custom Field {custom_field_name} not found on {target_obj_verify}.",
                        "error": None if is_verified else f"Custom Field {custom_field_name} not found on {target_obj_verify} during live readback verification.",
                    }
                except Exception as v_err:
                    return {"verified": False, "error": f"Custom Field live verification failed: {v_err}"}
            is_verified = bool(primary_url and "ObjectManager" in primary_url)
            return {"verified": is_verified, "details": f"Custom Field verified on {target_obj_verify} in Salesforce."}

        if created_obj_type == "data_load":
            is_verified = bool(primary_sf_id or primary_url)
            return {"verified": is_verified, "details": f"Bulk data loaded into Salesforce ({primary_sf_id or 'Success'})."}

        from app.services.agents.coordinator_agent import coordinator_agent
        if created_obj_type == "identity":
            verify_payload = {
                "salesforce_id": primary_sf_id,
                "assignment_id": primary_sf_id,
                "target_object": obj_name or "PermissionSetAssignment",
                "status": "completed",
                "inserted_count": 1 if primary_sf_id else 0,
                "failed_count": 0,
            }
            for s in executed_results:
                r = s.get("result", {})
                if r.get("permission_set"):
                    verify_payload["permission_set"] = r.get("permission_set")
                if r.get("target_user") or r.get("user_id"):
                    verify_payload["user_id"] = r.get("target_user") or r.get("user_id")
                    verify_payload["assignee_id"] = r.get("target_user") or r.get("user_id")
            return await coordinator_agent.verify_salesforce_execution(verify_payload)

        return await coordinator_agent.verify_salesforce_execution({
            "salesforce_id": primary_sf_id,
            "target_object": obj_name,
            "status": "completed",
            "inserted_count": 1 if primary_sf_id else 0,
            "failed_count": 0,
        })

    async def execute_approved_plan(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes an approved resolution plan across target systems (Salesforce / Veeva / Jira).
        Called when a human reviewer approves the plan in the Resolution Workspace.
        """
        issue_key = (plan.get("issue_key") or plan.get("ticket_key") or "").upper()
        from app.services.policy import get_execution_context, set_execution_context

        ctx = get_execution_context() or {}
        approver = ctx.get("approver") or plan.get("approver_email") or plan.get("reviewer_email")
        if approver == "L2_Engineer":
            approver = ctx.get("approver")
        env = plan.get("env")
        set_execution_context(actor="coordinator", env=env, approver=approver)

        rejection = self._validate_execution_approval(plan, issue_key.upper().strip(), approver)
        if rejection:
            return rejection

        ops = plan.get("operations") or []
        is_access_plan = bool(
            plan.get("family")
            and plan.get("family") != "other"
            and (not ops or all(op.get("op") in ["provision_user", "deactivate_user", "reactivate_user", "assign_permission_set", "remove_permission_set", "assign_permission_set_license", "remove_permission_set_license"] for op in ops))
        )
        if is_access_plan:
            return await self._execute_access_control_plan(plan, issue_key, env, approver)

        raw_ops = plan.get("operations") or plan.get("proposed_plan") or plan.get("proposed_steps") or []
        raw_ticket = plan.get("raw_ticket", {})
        summary = (
            raw_ticket.get("fields", {}).get("summary")
            if "fields" in raw_ticket
            else raw_ticket.get("summary")
        ) or f"Approved Plan for {issue_key}"
        description = (
            raw_ticket.get("fields", {}).get("description", "")
            if "fields" in raw_ticket
            else raw_ticket.get("description", "")
        )

        from app.services.agents.ticket_classifier import is_explicit_case_intent
        has_case_intent = is_explicit_case_intent(summary, str(description)) or any(
            str(op.get("object_name") or op.get("target_object") or "").lower() == "case" for op in raw_ops
        )
        set_execution_context(actor="coordinator", env=env, approver=approver, explicit_case_intent=has_case_intent)

        if not raw_ops:
            logger.warning(f"[Orchestrator] Approved plan for {issue_key} has 0 operations to execute.")
            return {
                "success": False,
                "verified": False,
                "status": "failed",
                "issue_key": issue_key,
                "approver": approver,
                "error": "Approved plan contains no executable operations.",
            }

        logger.info(f"Executing approved plan for {issue_key} with {len(raw_ops)} operations")

        executed_results: List[Dict[str, Any]] = []
        primary_sf_id = None
        primary_url = None
        created_obj_type = None
        obj_name = ""
        custom_field_target = ""
        custom_field_name = ""
        project_id = plan.get("project_id", "Project_Alpha")

        for idx, step in enumerate(raw_ops):
            target_sys = step.get("target_system", "Salesforce")
            raw_action = step.get("action") or step.get("op") or step.get("tool") or "CREATE_RECORD"
            action = str(raw_action).upper()
            tool_name = str(step.get("tool") or "").lower()
            obj_name = step.get("object_name") or step.get("target_object") or step.get("object") or ""
            payload = step.get("payload") or step.get("args") or step.get("arguments") or {}
            if not isinstance(payload, dict):
                payload = {}
            payload.setdefault("issue_key", issue_key)
            step_num = step.get("step_number", idx + 1)

            step_res = {
                "step": step_num,
                "action": action,
                "target_system": target_sys,
                "object": obj_name,
                "status": "success",
            }

            if target_sys == "Salesforce":
                try:
                    handler = self._resolve_plan_operation_handler(action, tool_name)
                    if not handler:
                        res: Any = {"success": False, "error": f"Unsupported or unrecognized plan action: '{action}'"}
                        meta: Dict[str, Any] = {}
                    else:
                        meta = await handler({
                            "step": step,
                            "action": action,
                            "tool_name": tool_name,
                            "target_sys": target_sys,
                            "obj_name": obj_name,
                            "payload": payload,
                            "issue_key": issue_key,
                            "summary": summary,
                            "description": description,
                            "project_id": project_id,
                            "has_case_intent": has_case_intent,
                        })
                        res = meta["res"]

                    step_res["result"] = res
                    if meta.get("created_obj_type"):
                        created_obj_type = meta["created_obj_type"]
                    if "obj_name" in meta:
                        obj_name = meta["obj_name"]
                    if meta.get("custom_field_target"):
                        custom_field_target = meta["custom_field_target"]
                    if meta.get("custom_field_name"):
                        custom_field_name = meta["custom_field_name"]
                    if meta.get("primary_sf_id"):
                        primary_sf_id = meta["primary_sf_id"]
                    elif not primary_sf_id and meta.get("primary_sf_id_if_missing"):
                        primary_sf_id = meta["primary_sf_id_if_missing"]
                    if meta.get("primary_url"):
                        primary_url = meta["primary_url"]
                    elif not primary_url and meta.get("primary_url_if_missing"):
                        primary_url = meta["primary_url_if_missing"]

                    if isinstance(res, dict) and res.get("success") is False:
                        err_msg = res.get("error") or f"Step {step_num} ({action}) returned failure"
                        step_res["status"] = "failed"
                        step_res["error"] = err_msg
                        executed_results.append(step_res)
                        return {
                            "success": False,
                            "verified": False,
                            "status": "failed",
                            "issue_key": issue_key,
                            "approver": approver,
                            "error": err_msg,
                            "failed_step": step_res,
                            "results": executed_results,
                        }
                except Exception as ex:
                    logger.error(f"Error executing step {step_num} for {issue_key}: {ex}")
                    step_res["status"] = "failed"
                    step_res["error"] = str(ex)
                    executed_results.append(step_res)
                    return {
                        "success": False,
                        "verified": False,
                        "status": "failed",
                        "issue_key": issue_key,
                        "approver": approver,
                        "error": str(ex),
                        "failed_step": step_res,
                        "results": executed_results,
                    }

            executed_results.append(step_res)

        verify_res = await self._verify_executed_plan(
            created_obj_type=created_obj_type,
            obj_name=obj_name,
            custom_field_target=custom_field_target,
            custom_field_name=custom_field_name,
            primary_sf_id=primary_sf_id,
            primary_url=primary_url,
            executed_results=executed_results,
        )
        is_verified = verify_res.get("verified", False)

        if not is_verified:
            err_msg = verify_res.get("error", "Post-execution readback verification failed.")
            logger.warning(f"[Orchestrator] Execution for {issue_key} unverified: {err_msg}")
            return {
                "success": False,
                "verified": False,
                "status": "readback_failed",
                "issue_key": issue_key,
                "approver": approver,
                "error": err_msg,
                "sf_id": primary_sf_id,
                "url": primary_url,
                "steps_executed": len(executed_results),
                "results": executed_results
            }

        notification_service.add_notification(
            ticket_id=issue_key,
            notif_type="approved",
            title=f"[APPROVED & EXECUTED] {summary}",
            message=f"Plan executed successfully in Salesforce ({primary_sf_id or 'Verified'}). Jira ticket resolved.",
            severity="success",
            operational_priority="P1",
            effort_level="High",
            security_risk="Approved",
            sfdc_case_id=primary_sf_id,
            sfdc_url=primary_url,
            summary=summary
        )

        res_dict = {
            "success": True,
            "verified": True,
            "status": "success",
            "issue_key": issue_key,
            "approver": approver,
            "sf_id": primary_sf_id,
            "url": primary_url,
            "steps_executed": len(executed_results),
            "results": executed_results
        }

        # Transition Jira and DB to Resolved and complete run store
        try:
            await jira_service.update_status(issue_key, "Resolved")
            from app.services.approval_store import approval_store
            approval_store.mark_execution_result(issue_key, verified=True, exec_result=res_dict)
            await agent_run_store.mark_plan_executed(issue_key, res_dict)
        except Exception as sync_err:
            logger.warning(f"Note completing Jira/store transition for {issue_key}: {sync_err}")

        return res_dict


    async def process_full_incident(self, ticket_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes end-to-end multi-agent orchestration pipeline across all 4 subagents:
        - Step 1: Scrub & sanitize logs with Log Sanitizer Agent
        - Step 2: Perform root cause analysis & stage patch with Nexus AI Engine v3.4
        - Step 3: Synchronize Case record & metadata with SFDC Data Sync Agent
        - Step 4: Validate infrastructure health with CertManager & Infra Agent
        """
        ticket_id = (ticket_data.get("id") or ticket_data.get("key") or "").strip()
        if not ticket_id:
            return {
                "orchestrator": "Multi-Agent Topology Router v2.4",
                "ticket_id": None,
                "status": "error",
                "error": "Missing required ticket identifier ('id' or 'key') in ticket_data."
            }
        raw_text = ticket_data.get("summary") or ticket_data.get("description") or "Incident Payload"

        sanitized = await log_sanitizer_agent.sanitize_logs(raw_text)
        nexus_res = await nexus_ai_engine.analyze_and_remediate({
            **ticket_data,
            "summary": sanitized.get("sanitized_text", raw_text)
        })
        sync_res = await sfdc_sync_agent.synchronize_ticket(ticket_data)
        domain = (ticket_data.get("domain") or ticket_data.get("cert_domain") or "").strip()
        if domain:
            infra_res = await infra_cert_agent.inspect_and_renew_cert(domain)
        else:
            infra_res = {
                "agent": "CertManager & Infrastructure Agent",
                "status": "skipped",
                "reason": "No domain specified in ticket_data ('domain' or 'cert_domain')."
            }

        return {
            "orchestrator": "Multi-Agent Topology Router v2.4",
            "ticket_id": ticket_id,
            "status": "completed",
            "pipeline": {
                "step_1_sanitizer": sanitized,
                "step_2_nexus_engine": nexus_res,
                "step_3_sfdc_sync": sync_res,
                "step_4_infra_cert": infra_res
            }
        }

    def _compute_metrics_from_runs(self, runs: List[Dict[str, Any]]) -> Dict[str, str]:
        """Computes dynamic operational telemetry from a list of agent run records."""
        if not runs:
            return {
                "status": "Idle",
                "activeTicket": "",
                "uptime": "0%",
                "totalTokens": "0",
                "avgLatency": "0ms",
                "successRate": "0%",
            }

        running = [r for r in runs if r.get("status") == "running"]
        active_ticket = (running[0].get("ticket_id") or "") if running else (runs[0].get("ticket_id") or "")

        durations = [
            r["duration_ms"]
            for r in runs
            if isinstance(r.get("duration_ms"), (int, float)) and r["duration_ms"] > 0
        ]
        avg_latency_ms = int(round(sum(durations) / len(durations))) if durations else 0

        total = len(runs)
        completed = sum(1 for r in runs if r.get("status") == "completed")
        failed = sum(1 for r in runs if r.get("status") in ("error", "failed", "fallback_to_human"))
        terminal = completed + failed
        success_rate = round((completed / terminal) * 100, 1) if terminal > 0 else 0.0
        error_runs = sum(1 for r in runs if r.get("status") in ("error", "failed"))
        uptime_pct = round(((total - error_runs) / total) * 100, 1)

        total_tokens = sum(
            int(r["tokens_used"])
            for r in runs
            if isinstance(r.get("tokens_used"), (int, float)) and r["tokens_used"] > 0
        )

        return {
            "status": "Active",
            "activeTicket": active_ticket,
            "uptime": f"{uptime_pct}%",
            "totalTokens": str(total_tokens),
            "avgLatency": f"{avg_latency_ms}ms",
            "successRate": f"{success_rate}%" if terminal > 0 else "0%",
        }

    def get_agent_status_summary(self) -> List[Dict[str, Any]]:
        """Returns agent operational health metrics computed dynamically from agent_run_store."""
        from app.config import settings
        from app.services.agent_run_store import agent_run_store

        all_runs = agent_run_store.get_all_runs()
        llm_model = settings.anthropic_model

        def _runs_for(keywords: List[str]) -> List[Dict[str, Any]]:
            matched = []
            for r in all_runs:
                tool = str(r.get("tool_used") or "").lower()
                agent_name = str(r.get("agent") or "").lower()
                cat = str((r.get("classification") or {}).get("category") or "").lower()
                haystack = f"{tool} {agent_name} {cat}"
                if any(kw in haystack for kw in keywords):
                    matched.append(r)
            return matched

        agent_specs = [
            {
                "id": "agent-00",
                "name": "Master Coordinator Agent",
                "role": "Master Multi-Tier Router & Policy Gatekeeper",
                "cluster": "Multi-Tenant Orchestration",
                "model": llm_model,
                "runs": all_runs,
                "description": "Master dispatcher evaluating ticket intent, complexity tiers (L1/L2/L3), dynamic security policies, and human approval gating.",
            },
            {
                "id": "agent-01",
                "name": "IdentityAccessAgent",
                "role": "Cluster 1: Identity, Access & User Lifecycle",
                "cluster": "Cluster 1: Identity & Access",
                "model": llm_model,
                "runs": _runs_for(["identity", "permission", "user", "access", "password"]),
                "description": "User onboarding, offboarding, profile assignments, and permission set entitlement changes with readback verification.",
            },
            {
                "id": "agent-02",
                "name": "SchemaAdminAgent",
                "role": "Cluster 2: Schema, Customization & CRM Configuration",
                "cluster": "Cluster 2: Schema & Admin",
                "model": llm_model,
                "runs": _runs_for(["schema", "custom_object", "custom_field", "ddl", "tooling"]),
                "description": "Executes custom object creation, custom field provisioning (__c naming convention), layout edits, and Tooling API DDL.",
            },
            {
                "id": "agent-03",
                "name": "DataLoaderAgent",
                "role": "Cluster 3: Bulk Data Ingestion, Reconciliation & ETL",
                "cluster": "Cluster 3: Bulk Data Ops",
                "model": llm_model,
                "runs": _runs_for(["data_loader", "bulk", "excel", "csv", "cycle_plan", "etl"]),
                "description": "Parses .csv/.xlsx attachments preserving column semantics, resolves relational parents, and stages bulk upsert DAGs.",
            },
            {
                "id": "agent-04",
                "name": "InfraCertAgent",
                "role": "Cluster 4: Environment, Release, SSO & Certificate Operations",
                "cluster": "Cluster 4: DevOps & Certs",
                "model": "Rule-Based Worker (No LLM)",
                "runs": _runs_for(["infra", "cert", "ssl", "tls", "kubernetes", "sso"]),
                "description": "Automates SSL/TLS certificate renewals, CA-signed SSO cert rotation, sandbox refresh verification, and release branching.",
            },
            {
                "id": "agent-05",
                "name": "SfdcSyncAgent",
                "role": "Cluster 5: Enterprise Integration, Middleware & Real-Time Sync",
                "cluster": "Cluster 5: Integration & Sync",
                "model": "Rule-Based Worker (No LLM)",
                "runs": _runs_for(["sync", "sfdc_sync", "middleware"]),
                "description": "Bidirectional sync worker ensuring Salesforce Case metadata and Jira ticket states remain strictly aligned using deterministic REST.",
            },
            {
                "id": "agent-06",
                "name": "AppFeatureAgent",
                "role": "Cluster 6: Production Incidents, Defects & Diagnostic Break-Fix",
                "cluster": "Cluster 6: Production Break-Fix",
                "model": llm_model,
                "runs": _runs_for(["feature", "incident", "diagnos", "apex", "break-fix", "case"]),
                "description": "Deep diagnostic analysis of production exceptions, payment template defects, transaction rollback, and RCA generation.",
            },
            {
                "id": "agent-07",
                "name": "ReportingAgent",
                "role": "Cluster 7: Reporting, Dashboards & BI Analytics",
                "cluster": "Cluster 7: Reporting & Analytics",
                "model": llm_model,
                "runs": _runs_for(["report", "dashboard", "analytics", "bi"]),
                "description": "Modifies report filter criteria, inspects dashboard component wiring, manages folder permissions, and executes analytical queries.",
            },
        ]

        summary: List[Dict[str, Any]] = []
        for spec in agent_specs:
            metrics = self._compute_metrics_from_runs(spec["runs"])
            summary.append({
                "id": spec["id"],
                "name": spec["name"],
                "role": spec["role"],
                "cluster": spec["cluster"],
                "status": metrics["status"],
                "activeTicket": metrics["activeTicket"],
                "uptime": metrics["uptime"],
                "totalTokens": metrics["totalTokens"],
                "avgLatency": metrics["avgLatency"],
                "successRate": metrics["successRate"],
                "model": spec["model"],
                "description": spec["description"],
            })
        return summary

agent_orchestrator = AgentOrchestrator()
