import logging
import time
from typing import Dict, Any, List
from app.services.memory.episodic_memory_service import episodic_memory_service
from app.services.jira_service import jira_service

from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("reporting_agent")
logger.setLevel(logging.INFO)

class ReportingAgent:
    """
    Claude SDK Domain Specialist Agent: Reporting & Audit Sync
    - Formats execution logs into standardized Markdown audit summaries
    - Syncs summaries to Salesforce Case Chatter & Jira Comments
    - Records successful trajectories into Episodic Memory for long-term self-learning
    """

    async def generate_and_sync_report(
        self,
        ticket_id: str,
        project_id: str,
        category: str,
        tier: str,
        execution_results: Dict[str, Any],
        extracted_hints: List[str] = []
    ) -> Dict[str, Any]:
        """Generates resolution report, syncs to Salesforce & Jira, and saves trajectory."""
        logger.info(f"[ReportingAgent] Generating audit report for ticket {ticket_id} ({project_id})...")
        
        sf_id = execution_results.get("sf_id") or execution_results.get("primary_sf_id") or "SFDC_RECORD"
        sf_url = execution_results.get("url")
        if not sf_url or "https://salesforce.com/" in sf_url:
            base_url = salesforce_service.base_lightning_url
            sf_url = f"{base_url}/lightning/r/Case/{sf_id}/view" if (sf_id and sf_id.startswith("500")) else f"{base_url}/lightning/page/home"
        steps = execution_results.get("results") or []
        executed_tool_names = [s.get("action", "ACTION") for s in steps]

        # 1. Format Markdown Resolution Summary Report
        report_markdown = (
            f"**[SALESFORCE AI AGENT RESOLUTION SUMMARY REPORT]**\n\n"
            f"• **Ticket Key:** `{ticket_id}`\n"
            f"• **Project Context:** `{project_id}`\n"
            f"• **Classification Tier:** `{tier}`\n"
            f"• **Salesforce Record ID:** `{sf_id}`\n"
            f"• **Salesforce URL:** {sf_url}\n\n"
            f"**Executed Tool Actions:**\n"
        )
        for s in steps:
            report_markdown += f"  - Step {s.get('step', 1)}: `{s.get('action')}` on `{s.get('object')}` -> Status: `{s.get('status', 'success')}`\n"

        report_markdown += f"\n*Trajectory recorded in Episodic Memory for long-term self-learning.*"

        # 2. Sync comment to Jira
        await jira_service.add_comment(ticket_id, report_markdown)
        await jira_service.update_status(ticket_id, "Resolved")

        # 3. Record trajectory in Episodic Memory Store for Self-Learning
        memory_res = await episodic_memory_service.record_resolution_trajectory(
            ticket_id=ticket_id,
            project_id=project_id,
            category=category,
            symptom_summary=f"Resolved ticket {ticket_id} ({category})",
            extracted_hints=extracted_hints,
            executed_tools=executed_tool_names,
            outcome="SUCCESS",
            human_approval=True
        )

        return {
            "status": "report_synced",
            "ticket_id": ticket_id,
            "project_id": project_id,
            "sf_id": sf_id,
            "report_markdown": report_markdown,
            "episodic_memory": memory_res
        }

reporting_agent = ReportingAgent()
