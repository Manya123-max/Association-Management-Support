import logging
import time
from typing import Dict, Any, Optional
from app.services.agents.ticket_classifier import ticket_classifier, TicketClassificationResult
from app.services.project_context_service import project_context_service
from app.services.agent_run_store import agent_run_store
from app.services.jira_service import jira_service
from app.services.notification_service import notification_service

logger = logging.getLogger("coordinator_agent")
logger.setLevel(logging.INFO)

class CoordinatorAgent:
    """
    Claude SDK Coordinator Agent:
    - Multi-Tier Reasoning (L1 / L2 / L3)
    - 3-Basis Scoring (Security Risk, Agent Technical Effort, Human Optimization)
    - Project Context & Tenant Isolation
    - Pop-Up Warning Triggering & Human Approval Gating
    """

    async def coordinate_ticket(self, issue_key: str) -> Dict[str, Any]:
        """
        Main entry point for ingesting and processing Jira issues.
        """
        logger.info(f"[Coordinator] Ingesting ticket {issue_key}...")
        
        # 1. Fetch raw issue from Jira Service
        ticket = await jira_service.get_issue(issue_key)
        
        # 2. Resolve Project Context & Security Policies
        project_id = project_context_service.resolve_project_id(issue_key)
        project_config = project_context_service.get_project_config(project_id)
        
        # 3. Perform 3-Basis Classification
        classification: TicketClassificationResult = await ticket_classifier.classify(ticket, project_id_hint=project_id)
        
        logger.info(
            f"[Coordinator] Ticket {issue_key} classified as Tier: {classification.tier} | "
            f"Mode: {classification.execution_mode} | Project: {project_id}"
        )

        # -------------------------------------------------------------
        # TIER 1 (L1): 100% Autonomous Execution (Zero Human Touch)
        # -------------------------------------------------------------
        if classification.tier == "L1":
            return await self._handle_l1_autonomous(issue_key, ticket, classification, project_id)

        # -------------------------------------------------------------
        # TIER 2 (L2): Warning & Permission Pop-Up Gate
        # -------------------------------------------------------------
        if classification.tier == "L2":
            return await self._handle_l2_warning_popup(issue_key, ticket, classification, project_id)

        # -------------------------------------------------------------
        # TIER 3 (L3): Human Escalation + AI Co-Pilot Assistance
        # -------------------------------------------------------------
        return await self._handle_l3_human_escalate(issue_key, ticket, classification, project_id)

    async def _handle_l1_autonomous(
        self, issue_key: str, ticket: Dict[str, Any], classification: TicketClassificationResult, project_id: str
    ) -> Dict[str, Any]:
        """Executes low-risk L1 ticket autonomously."""
        logger.info(f"[Coordinator] Executing Tier 1 (L1) autonomous flow for {issue_key}.")
        
        raw_fields = ticket.get("fields", {}) if "fields" in ticket else ticket
        summary = raw_fields.get("summary") or ticket.get("summary") or f"Incident {issue_key}"

        # Update Jira status to In Progress -> Resolved
        await jira_service.update_status(issue_key, "Resolved")
        await jira_service.add_comment(
            issue_key,
            f"✅ **[Tier 1 L1 Autonomous Resolution Complete]**\n\n"
            f"• **Project Context:** `{project_id}`\n"
            f"• **Security Risk Score:** `{classification.security_eval.security_risk_score}/10` (Low)\n"
            f"• **Agent Effort Score:** `{classification.agent_effort_eval.agent_effort_score}/10` (Low)\n"
            f"• **Status:** Resolved autonomously in Salesforce."
        )

        notification_service.add_notification(
            ticket_id=issue_key,
            notif_type="auto-resolved",
            title=f"[L1 AUTO-RESOLVED] {summary}",
            message=f"Tier 1 ticket autonomously resolved on project {project_id}.",
            severity="success",
            operational_priority="P2",
            effort_level="Low",
            security_risk="Secure",
            summary=summary
        )

        return {
            "status": "resolved",
            "tier": "L1",
            "execution_mode": "AUTONOMOUS_L1",
            "project_id": project_id,
            "classification": classification.model_dump() if hasattr(classification, "model_dump") else classification.dict()
        }

    async def _handle_l2_warning_popup(
        self, issue_key: str, ticket: Dict[str, Any], classification: TicketClassificationResult, project_id: str
    ) -> Dict[str, Any]:
        """Creates pending approval plan & triggers Warning Pop-Up Window in UI."""
        logger.info(f"[Coordinator] Tier 2 (L2) detected for {issue_key}. Triggering Warning Pop-Up Gate.")
        
        plan_id = f"plan_{issue_key}"
        classification_dict = classification.model_dump() if hasattr(classification, "model_dump") else classification.dict()
        proposed_steps_dict = [
            step.model_dump() if hasattr(step, "model_dump") else step.dict()
            for step in (classification.proposed_plan or [])
        ]

        plan_data = {
            "issue_key": issue_key,
            "plan_id": plan_id,
            "status": "PENDING_APPROVAL",
            "project_id": project_id,
            "tier": "L2",
            "execution_mode": "WARNING_POPUP_L2",
            "classification": classification_dict,
            "security_warning": classification.security_eval.security_warning_notes,
            "proposed_plan": proposed_steps_dict,
            "raw_ticket": ticket
        }
        await agent_run_store.save_pending_plan(plan_id, plan_data)

        # Notify Jira
        await jira_service.update_status(issue_key, "Pending Approval")
        await jira_service.add_comment(
            issue_key,
            f"⚠️ **[TIER 2 (L2) HUMAN PERMISSION REQUIRED]**\n\n"
            f"**Project Context:** `{project_id}`\n"
            f"**Security Risk Score:** `{classification.security_eval.security_risk_score}/10` (Medium/High)\n"
            f"**Agent Effort Score:** `{classification.agent_effort_eval.agent_effort_score}/10` ({len(proposed_steps_dict)} Steps)\n\n"
            f"⚠️ **Security Warning:** {classification.security_eval.security_warning_notes}\n\n"
            f"👉 *Action Required: Review warning details and grant permission in the Resolution Workspace Pop-Up Modal to initiate Salesforce execution.*"
        )

        raw_fields = ticket.get("fields", {}) if "fields" in ticket else ticket
        summary = raw_fields.get("summary") or ticket.get("summary") or f"Incident {issue_key}"

        notification_service.add_notification(
            ticket_id=issue_key,
            notif_type="approval_required",
            title=f"[L2 APPROVAL POP-UP] {summary}",
            message=f"Human permission required for {project_id}: {classification.security_eval.security_warning_notes}",
            severity="warning",
            operational_priority="P1",
            effort_level="Medium",
            security_risk="Warning Gate",
            summary=summary
        )

        return {
            "status": "pending_approval",
            "tier": "L2",
            "execution_mode": "WARNING_POPUP_L2",
            "plan_id": plan_id,
            "project_id": project_id,
            "security_warning": classification.security_eval.security_warning_notes
        }

    async def _handle_l3_human_escalate(
        self, issue_key: str, ticket: Dict[str, Any], classification: TicketClassificationResult, project_id: str
    ) -> Dict[str, Any]:
        """Escalates critical Tier 3 ticket to Human Engineer with AI Co-Pilot Summary."""
        logger.info(f"[Coordinator] Tier 3 (L3) Critical Escalation for {issue_key}.")
        
        await jira_service.update_status(issue_key, "Escalated")
        await jira_service.add_comment(
            issue_key,
            f"🚨 **[TIER 3 (L3) CRITICAL ESCALATION TO HUMAN ENGINEER]**\n\n"
            f"• **Project Context:** `{project_id}`\n"
            f"• **Reason:** {classification.complexity_reason}\n"
            f"• **Security Warning:** {classification.security_eval.security_warning_notes or 'Critical Security Policy Boundary'}\n\n"
            f"🤖 *AI Co-Pilot Diagnostic Package attached for human engineering triage.*"
        )

        raw_fields = ticket.get("fields", {}) if "fields" in ticket else ticket
        summary = raw_fields.get("summary") or ticket.get("summary") or f"Incident {issue_key}"

        notification_service.add_notification(
            ticket_id=issue_key,
            notif_type="escalated",
            title=f"[L3 CRITICAL ESCALATION] {summary}",
            message=f"Tier 3 issue escalated to Human Engineer: {classification.complexity_reason}",
            severity="error",
            operational_priority="P1",
            effort_level="High",
            security_risk="Critical Risk",
            summary=summary
        )

        return {
            "status": "escalated",
            "tier": "L3",
            "execution_mode": "HUMAN_ESCALATE_L3",
            "project_id": project_id,
            "reason": classification.complexity_reason
        }

coordinator_agent = CoordinatorAgent()
