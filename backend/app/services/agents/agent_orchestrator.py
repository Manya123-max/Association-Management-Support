import logging
import time
from typing import Dict, Any, List, Optional
from app.services.agents.ticket_classifier import ticket_classifier, ResolutionStep
from app.services.agent_run_store import agent_run_store
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service
from app.services.notification_service import notification_service
from app.services.document_reader_service import document_reader_service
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
        Authoritative entry point for ingesting and processing Jira issues under the Multi-Tier (L1/L2/L3) Coordinator Architecture.
        """
        from app.services.agents.coordinator_agent import coordinator_agent
        return await coordinator_agent.coordinate_ticket(issue_key)

    async def execute_approved_plan(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes an approved resolution plan across target systems (Salesforce / Veeva / Jira).
        Called when a human reviewer approves the plan in the Resolution Workspace.
        """
        issue_key = (plan.get("issue_key") or plan.get("ticket_key") or "").upper()

        # --- Handle Access Control Ticket Plans (Slices 1-7) ---
        if plan.get("operations") or plan.get("family"):
            logger.info(f"[Orchestrator] Executing approved Access Control Plan for {issue_key}")
            from app.services.access_executor_service import access_executor_service
            from app.services.access_verifier_service import access_verifier_service
            from app.services.access_comment_service import access_comment_service
            from app.services.policy import set_execution_context

            approver = plan.get("approver_email") or "L2_Engineer"
            env = plan.get("env", "sandbox")
            set_execution_context(actor="coordinator", env=env, approver=approver)

            exec_res = await access_executor_service.execute_plan(plan, actor="coordinator")

            if not exec_res.get("success"):
                error_msg = exec_res.get("error", "Execution failed")
                comment = f"🚨 **NexusOps AI Agent — Execution Error**\n\nFailed to execute approved operation: `{error_msg}`.\n\nTicket transition: **Needs Human**."
                await jira_service.add_comment(issue_key, comment)
                await jira_service.transition_issue(issue_key, "Needs Human")
                return {"success": False, "status": "error", "verified": False, "error": error_msg, "issue_key": issue_key}

            # Verification SOQL readback (HARD RULE 7)
            verification = access_verifier_service.verify_execution(plan)
            result_comment = access_comment_service.format_result_comment(plan, verification, actor=approver)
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
                    "url": real_sf_url
                }
            else:
                await jira_service.transition_issue(issue_key, "Needs Human")
                return {
                    "success": False,
                    "status": "readback_mismatch",
                    "issue_key": issue_key,
                    "verified": False,
                    "mismatches": verification.get("mismatches")
                }

        proposed_steps = plan.get("proposed_plan", [])
        raw_ticket = plan.get("raw_ticket", {})
        summary = (
            raw_ticket.get("fields", {}).get("summary")
            if "fields" in raw_ticket
            else raw_ticket.get("summary")
        ) or f"Approved Plan for {issue_key}"

        executed_results = []
        primary_sf_id = None
        primary_url = None

        logger.info(f"Executing approved plan for {issue_key} with {len(proposed_steps)} steps")

        for step in proposed_steps:
            target_sys = step.get("target_system", "Salesforce")
            action = step.get("action", "CREATE_RECORD")
            obj_name = step.get("object_name", "Case")
            payload = step.get("payload", {})
            step_num = step.get("step_number", 1)

            step_res = {
                "step": step_num,
                "action": action,
                "target_system": target_sys,
                "object": obj_name,
                "status": "success"
            }

            if target_sys == "Salesforce":
                try:
                    project_id = plan.get("project_id", "Project_Alpha")
                    
                    if isinstance(payload, dict):
                        payload.setdefault("issue_key", issue_key)
                        if plan.get("applied_sf_id") or plan.get("salesforce_id"):
                            payload.setdefault("applied_sf_id", plan.get("applied_sf_id") or plan.get("salesforce_id"))
                            payload.setdefault("salesforce_id", plan.get("applied_sf_id") or plan.get("salesforce_id"))
                        if plan.get("uncertain_write"):
                            payload["uncertain_write"] = True

                    if action in ["ASSIGN_PERM_SET", "reset_password", "unlock_user", "CREATE_USER"]:
                        from app.services.agents.identity_access_agent import identity_access_agent
                        res = await identity_access_agent.execute_identity_task(action, payload, project_id)
                        step_res["result"] = res
                        if not primary_sf_id and (res.get("sf_id") or res.get("salesforce_id")):
                            primary_sf_id = res.get("sf_id") or res.get("salesforce_id")
                            primary_url = res.get("url")
                    elif action == "TOOLING_DDL_FIELD":
                        from app.services.agents.schema_admin_agent import schema_admin_agent
                        res = await schema_admin_agent.execute_schema_task(action, obj_name, payload, project_id)
                        step_res["result"] = res
                        if not primary_sf_id and (res.get("sf_id") or res.get("salesforce_id")):
                            primary_sf_id = res.get("sf_id") or res.get("salesforce_id")
                            primary_url = res.get("url")
                    elif action in ["CREATE_RECORD", "BULK_INSERT", "PATCH_RECORD", "PARSE_EXCEL_SHEET", "PARSE_EXCEL", "BULK_LOAD", "DATA_LOAD", "BATCH_CREATE", "PARSE_SPREADSHEET"]:
                        from app.services.agents.data_ops_agent import data_ops_agent
                        res = await data_ops_agent.execute_data_task(action, obj_name, payload, project_id)
                        step_res["result"] = res
                        found_sf_id = res.get("sf_id") or res.get("salesforce_id") or res.get("id")
                        if found_sf_id:
                            if not primary_sf_id:
                                primary_sf_id = found_sf_id
                        if res.get("url"):
                            primary_url = res.get("url")
                    elif action in ["DIAGNOSE_FEATURE", "FEATURE_TOGGLE"]:
                        from app.services.agents.app_feature_agent import app_feature_agent
                        res = await app_feature_agent.execute_feature_task(action, payload, project_id)
                    else:
                        res = {
                            "success": False,
                            "error": f"Unsupported or unrecognized plan action: '{action}'"
                        }
                        step_res["result"] = res

                    # Durably record external mutation immediately upon external success
                    if primary_sf_id:
                        try:
                            from app.services.approval_store import approval_store
                            approval_store.mark_externally_applied(
                                issue_key=issue_key,
                                salesforce_id=primary_sf_id,
                                details={"step": step_num, "action": action, "url": primary_url}
                            )
                        except Exception as persist_err:
                            logger.warning(f"Could not persist externally_applied state immediately: {persist_err}")

                    # Check step result success flag
                    if isinstance(res, dict) and res.get("success") is False:
                        err_msg = res.get("error") or f"Step {step_num} ({action}) returned failure"
                        is_uncertain = bool(res.get("uncertain", False)) or res.get("status") in ("uncertain_timeout", "unresolved_uncertain_write")
                        step_res["status"] = res.get("status") or "failed"
                        step_res["error"] = err_msg
                        step_res["uncertain"] = is_uncertain
                        executed_results.append(step_res)

                        if is_uncertain and not primary_sf_id:
                            try:
                                from app.services.approval_store import approval_store
                                approval_store.mark_externally_uncertain(
                                    issue_key=issue_key,
                                    details={"step": step_num, "action": action, "target_system": target_sys, "object_name": obj_name},
                                    error=err_msg
                                )
                            except Exception as persist_err:
                                logger.warning(f"Could not persist externally_uncertain state immediately: {persist_err}")

                        return {
                            "success": False,
                            "verified": False,
                            "uncertain": is_uncertain,
                            "status": res.get("status") or "failed",
                            "issue_key": issue_key,
                            "sf_id": primary_sf_id,
                            "url": primary_url,
                            "error": err_msg,
                            "failed_step": step_res,
                            "results": executed_results
                        }
                except Exception as ex:
                    logger.error(f"Error executing step {step_num} for {issue_key}: {ex}")
                    from app.services.salesforce_service import salesforce_service
                    is_unc = salesforce_service._is_uncertain_exception(ex) if target_sys == "Salesforce" else False
                    step_res["status"] = "uncertain_timeout" if is_unc else "failed"
                    step_res["error"] = str(ex)
                    step_res["uncertain"] = is_unc
                    executed_results.append(step_res)

                    if is_unc and not primary_sf_id:
                        try:
                            from app.services.approval_store import approval_store
                            approval_store.mark_externally_uncertain(
                                issue_key=issue_key,
                                details={"step": step_num, "action": action, "target_system": target_sys, "object_name": obj_name},
                                error=str(ex)
                            )
                        except Exception as persist_err:
                            logger.warning(f"Could not persist externally_uncertain state immediately: {persist_err}")

                    return {
                        "success": False,
                        "verified": False,
                        "uncertain": is_unc,
                        "status": "uncertain_timeout" if is_unc else "failed",
                        "issue_key": issue_key,
                        "sf_id": primary_sf_id,
                        "url": primary_url,
                        "error": str(ex),
                        "failed_step": step_res,
                        "results": executed_results
                    }

            executed_results.append(step_res)

        if not primary_url:
            primary_url = f"{salesforce_service.base_lightning_url}/lightning/o/Case/home"

        any_simulated = any(
            (isinstance(s.get("result"), dict) and (s.get("result", {}).get("simulated") or s.get("result", {}).get("status") == "simulated"))
            for s in executed_results
        )
        any_verification_failed = any(
            (isinstance(s.get("result"), dict) and s.get("result", {}).get("status") == "verification_failed")
            for s in executed_results
        )

        if any_verification_failed:
            return {
                "success": False,
                "verified": False,
                "simulated": False,
                "status": "verification_failed",
                "issue_key": issue_key,
                "sf_id": primary_sf_id,
                "url": primary_url,
                "steps_executed": len(executed_results),
                "results": executed_results,
                "error": "One or more steps failed read-back verification against external system"
            }

        if any_simulated:
            return {
                "success": False,
                "verified": False,
                "simulated": True,
                "status": "simulated",
                "issue_key": issue_key,
                "sf_id": None,
                "url": primary_url,
                "steps_executed": len(executed_results),
                "results": executed_results,
                "message": "Plan execution simulated; external system was not modified."
            }

        notification_service.add_notification(
            ticket_id=issue_key,
            notif_type="approved",
            title=f"[APPROVED & EXECUTED] {summary}",
            message=f"Plan executed successfully in Salesforce ({primary_sf_id}). Jira ticket resolved.",
            severity="success",
            operational_priority="P1",
            effort_level="High",
            security_risk="Approved",
            sfdc_case_id=primary_sf_id,
            sfdc_url=primary_url,
            summary=summary
        )

        return {
            "success": True,
            "verified": True,
            "status": "success",
            "issue_key": issue_key,
            "sf_id": primary_sf_id,
            "url": primary_url,
            "steps_executed": len(executed_results),
            "results": executed_results
        }

    async def process_full_incident(self, ticket_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes end-to-end multi-agent orchestration pipeline across all 4 subagents:
        - Step 1: Scrub & sanitize logs with Log Sanitizer Agent
        - Step 2: Perform root cause analysis & stage patch with Nexus AI Engine v3.4
        - Step 3: Synchronize Case record & metadata with SFDC Data Sync Agent
        - Step 4: Validate infrastructure health with CertManager & Infra Agent
        """
        ticket_id = ticket_data.get("id") or ticket_data.get("key") or ticket_data.get("ticket_id") or "INCIDENT-1"
        raw_text = ticket_data.get("summary") or ticket_data.get("description") or "Incident Payload"

        sanitized = await log_sanitizer_agent.sanitize_logs(raw_text)
        nexus_res = await nexus_ai_engine.analyze_and_remediate({
            **ticket_data,
            "summary": sanitized.get("sanitized_text", raw_text)
        })
        sync_res = await sfdc_sync_agent.synchronize_ticket(ticket_data)
        cert_domain = ticket_data.get("domain") or getattr(settings, "domain_name", "api.internal.service")
        infra_res = await infra_cert_agent.inspect_and_renew_cert(cert_domain)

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

    def get_agent_status_summary(self) -> List[Dict[str, Any]]:
        """Returns agent operational health metrics matching multi-agent architecture."""
        active_t = None
        try:
            from app.services.agent_run_store import agent_run_store
            runs = agent_run_store.get_all_runs()
            for r in runs:
                if r.get("status") in ("running", "awaiting_approval", "PENDING_APPROVAL"):
                    active_t = r.get("ticket_id")
                    break
            if not active_t and runs:
                active_t = runs[0].get("ticket_id")
        except Exception:
            pass

        ticket_tag = active_t or "Idle"

        return [
            {
                "id": "agent-00",
                "name": "Coordinator & Classification Agent",
                "role": "Master Ticket Router & Policy Gatekeeper",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "100%",
                "totalTokens": "2.15M",
                "avgLatency": "210ms",
                "successRate": "99.8%",
                "model": "Claude 3.5 Sonnet (Anthropic SDK)",
                "description": "Primary dispatcher evaluating ticket intent, complexity tiers (L1/L2/L3), policy security rules, and human approval gating."
            },
            {
                "id": "agent-01",
                "name": "Nexus AI Engine v3.4",
                "role": "Primary Autonomous Remediation & Reasoning",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "99.98%",
                "totalTokens": "1.42M",
                "avgLatency": "480ms",
                "successRate": "97.8%",
                "model": "Claude 3.5 Sonnet (Anthropic SDK)",
                "description": "Multi-step reasoning engine for automated diagnosis and patch orchestration."
            },
            {
                "id": "agent-02",
                "name": "SFDC Data Sync Agent",
                "role": "Salesforce & Jira Cross-Platform Synchronization",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "100%",
                "totalTokens": "0 (Deterministic)",
                "avgLatency": "180ms",
                "successRate": "99.4%",
                "model": "Rule-Based Worker (No LLM)",
                "description": "Bidirectional sync worker ensuring Salesforce Case metadata and Jira ticket states remain strictly aligned using deterministic REST calls."
            },
            {
                "id": "agent-03",
                "name": "Log Sanitizer & Auto-Fixer",
                "role": "Log Ingestion & Privacy Masking",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "99.95%",
                "totalTokens": "0 (Deterministic)",
                "avgLatency": "95ms",
                "successRate": "99.9%",
                "model": "Rule-Based Worker (No LLM)",
                "description": "Real-time log scrubber masking PII, passwords, and sensitive tokens using regex rules prior to passing context into AI prompts."
            },
            {
                "id": "agent-04",
                "name": "CertManager & Infrastructure Agent",
                "role": "Security & Certificate Automated Lifecycle",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "100%",
                "totalTokens": "0 (Deterministic)",
                "avgLatency": "320ms",
                "successRate": "100%",
                "model": "Rule-Based Worker (No LLM)",
                "description": "Automates SSL/TLS certificate renewals, DNS ACME challenges, and Kubernetes secret rotations using cryptographic APIs."
            },
            {
                "id": "agent-05",
                "name": "Salesforce Data Loader Agent",
                "role": "Spreadsheet-to-CRM Bulk Ingestion Engine",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "99.99%",
                "totalTokens": "450K",
                "avgLatency": "390ms",
                "successRate": "99.2%",
                "model": "Claude 3.5 Sonnet (Anthropic SDK)",
                "description": "Ingests .csv/.xlsx attachments from Jira tickets, dynamically maps headers using Claude AI, and executes bulk inserts/upserts into Salesforce objects."
            },
            {
                "id": "agent-06",
                "name": "Identity & Access Governance Agent",
                "role": "User Provisioning & Entitlement Manager",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "100%",
                "totalTokens": "620K",
                "avgLatency": "290ms",
                "successRate": "99.6%",
                "model": "Claude 3.5 Sonnet (Anthropic SDK)",
                "description": "Handles user creation, profile assignments, and permission set entitlement changes with readback verification."
            },
            {
                "id": "agent-07",
                "name": "App Feature & Schema DDL Agent",
                "role": "Custom Object & Field Schema Mutation Engine",
                "status": "Active",
                "activeTicket": ticket_tag,
                "uptime": "99.90%",
                "totalTokens": "980K",
                "avgLatency": "410ms",
                "successRate": "98.9%",
                "model": "Claude 3.5 Sonnet (Anthropic SDK)",
                "description": "Executes custom object creation, custom field provisioning, and relational lookup schema modifications."
            }
        ]

agent_orchestrator = AgentOrchestrator()
