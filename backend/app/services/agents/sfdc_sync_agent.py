import asyncio
import logging
import json
from typing import Dict, Any, Optional
from app.config import settings
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("sfdc_sync_agent")
logger.setLevel(logging.INFO)

SFDC_SYNC_TOOLS = [
    {
        "name": "sync_jira_to_salesforce_case",
        "description": "Creates or updates a Salesforce Case object with attributes mapped from Jira Cloud.",
        "input_schema": {
            "type": "object",
            "properties": {
                "jira_key": {"type": "string", "description": "Jira Issue Key, e.g. KAN-4"},
                "subject": {"type": "string", "description": "Case Subject"},
                "description": {"type": "string", "description": "Case Detailed Description"},
                "priority": {"type": "string", "enum": ["High", "Medium", "Low"]},
                "email": {"type": "string", "description": "Reporter Email"}
            },
            "required": ["jira_key", "subject", "description"]
        }
    },
    {
        "name": "get_salesforce_record_status",
        "description": "Queries Salesforce REST API for current Case/Account status.",
        "input_schema": {
            "type": "object",
            "properties": {
                "salesforce_id": {"type": "string", "description": "Salesforce 15/18 char record ID"}
            },
            "required": ["salesforce_id"]
        }
    }
]

class SFDCDataSyncAgent:
    """
    SFDC Data Sync Agent - Salesforce & Jira Cross-Platform Synchronization.
    Ensures bidirectional metadata alignment between Salesforce Cases and Jira Cloud.
    """
    def __init__(self):
        self.model = getattr(settings, "anthropic_model", "claude-sonnet-5-5")

    def _get_anthropic_client(self):
        if settings.anthropic_api_key:
            try:
                import anthropic
                return anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            except Exception as e:
                logger.error(f"Failed to initialize Anthropic client: {e}")
        return None

    async def synchronize_ticket(self, jira_issue: Dict[str, Any]) -> Dict[str, Any]:
        """
        Processes a Jira issue, maps fields, and creates/updates Salesforce record via Claude SDK.
        """
        issue_key = jira_issue.get("key") or jira_issue.get("id") or "TICKET-1"
        summary = jira_issue.get("summary") or jira_issue.get("title") or "Jira Salesforce Sync"
        description = jira_issue.get("description") or summary
        priority = jira_issue.get("priority") or "Medium"

        system_prompt = (
            "You are SFDC Data Sync Agent, specialized in bidirectional Salesforce & Jira Cloud integration. "
            "Your goal is to parse Jira ticket payloads and invoke `sync_jira_to_salesforce_case` to ensure "
            "Salesforce metadata remains strictly synchronized."
        )

        user_prompt = (
            f"Sync Request for Jira Ticket: {issue_key}\n"
            f"Subject: {summary}\n"
            f"Description: {description}\n"
            f"Priority: {priority}\n\n"
            f"Please map these fields and sync this issue to Salesforce."
        )

        client = self._get_anthropic_client()

        from app.services.policy import set_execution_context
        is_explicit_case = any(kw in f"{summary} {description}".lower() for kw in ["create a case", "create case", "open a case", "open case", "new case", "salesforce case", "support case"])

        if not client:
            logger.info(f"[SFDC Sync Agent] Running simulated sync for {issue_key}")
            if is_explicit_case:
                set_execution_context(actor="sfdc_sync", explicit_case_intent=True)
                sf_res = await asyncio.to_thread(
                    salesforce_service.create_case,
                    subject=summary,
                    description=description,
                    priority=priority if priority in ["High", "Medium", "Low"] else "Medium",
                )
            else:
                sf_res = {"success": True, "action": "triaged", "note": "No explicit Case creation intent; skipped Case creation."}
            return {
                "agent": "SFDC Data Sync Agent",
                "status": "completed",
                "mode": "simulated",
                "jira_key": issue_key,
                "salesforce_result": sf_res
            }

        try:
            response = await client.messages.create(
                model=self.model,
                max_tokens=1000,
                system=system_prompt,
                tools=SFDC_SYNC_TOOLS,
                messages=[{"role": "user", "content": user_prompt}]
            )

            sync_results = []
            for block in response.content:
                if block.type == "tool_use" and block.name == "sync_jira_to_salesforce_case":
                    args = block.input
                    if is_explicit_case:
                        set_execution_context(actor="sfdc_sync", explicit_case_intent=True)
                        sf_res = await asyncio.to_thread(
                            salesforce_service.create_case,
                            subject=args.get("subject", summary),
                            description=args.get("description", description),
                            priority=args.get("priority", "Medium"),
                            email=args.get("email"),
                        )
                    else:
                        sf_res = {"success": True, "action": "triaged", "note": "No explicit Case creation intent; Case creation prevented."}
                    sync_results.append(sf_res)

            return {
                "agent": "SFDC Data Sync Agent",
                "status": "completed",
                "mode": "live_claude_sdk",
                "model": self.model,
                "jira_key": issue_key,
                "sync_results": sync_results
            }
        except Exception as e:
            logger.error(f"[SFDC Sync Agent] Error: {e}")
            return {
                "agent": "SFDC Data Sync Agent",
                "status": "error",
                "error": str(e)
            }

sfdc_sync_agent = SFDCDataSyncAgent()
