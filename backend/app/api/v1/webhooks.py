import logging
from fastapi import APIRouter, Header, HTTPException, Request, Response
from typing import Dict, Any, Optional
from app.models.ticket import JiraWebhookEvent, NormalizedTicket

logger = logging.getLogger("jira_webhook")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="/webhooks", tags=["Jira Webhooks"])

# In-memory store for webhook events (can be swapped with SQS/PostgreSQL)
received_webhooks: list = []

@router.post("/jira", response_model=Dict[str, Any])
async def handle_jira_webhook(
    request: Request,
    x_atlassian_webhook_identifier: Optional[str] = Header(None)
):
    """
    Jira Webhook Receiver Endpoint.
    Listens for `jira:issue_created` and `jira:issue_updated` events sent directly from Jira Cloud.
    Transforms raw Jira webhook payloads into normalized incident items for AI agent processing.
    """
    try:
        body = await request.json()
        event_name = body.get("webhookEvent", "unknown_event")
        issue = body.get("issue", {})
        issue_key = issue.get("key", "UNKNOWN")
        fields = issue.get("fields", {})

        summary = fields.get("summary", "No summary provided")
        description = fields.get("description", "")
        priority = fields.get("priority", {}).get("name", "Medium")
        status = fields.get("status", {}).get("name", "Open")
        issue_type = fields.get("issuetype", {}).get("name", "Task")
        assignee = fields.get("assignee", {}).get("displayName") if fields.get("assignee") else "Unassigned"

        normalized = {
            "id": f"jira-hook-{issue_key}",
            "key": issue_key,
            "title": summary,
            "description": str(description),
            "status": status,
            "priority": priority,
            "issue_type": issue_type,
            "assignee": assignee,
            "source": "Jira Cloud Webhook",
            "event_name": event_name,
            "received_at": body.get("timestamp")
        }

        received_webhooks.insert(0, normalized)
        logger.info(f"Successfully processed Jira Webhook event '{event_name}' for ticket {issue_key}")

        # Check for Agent 05 Data Loader trigger: label 'data-load' or spreadsheet attachment
        labels = fields.get("labels", [])
        attachments = fields.get("attachment", [])
        has_sheet = any(
            str(a.get("filename", "")).lower().endswith((".csv", ".xlsx", ".xls", ".tsv"))
            for a in attachments
        ) if isinstance(attachments, list) else False

        triggered_action = "none"
        if issue_key != "UNKNOWN" and event_name in ["jira:issue_created", "jira:issue_updated", "unknown_event"]:
            import asyncio
            if "data-load" in labels or has_sheet:
                from app.services.agents.data_loader_agent import data_loader_agent
                logger.info(f"Triggering Agent 05 (Data Loader) for {issue_key} (labels={labels}, has_sheet={has_sheet})")
                asyncio.create_task(data_loader_agent.load_from_jira_ticket(issue_key))
                triggered_action = "data_loader"
            else:
                from app.services.agents.agent_orchestrator import agent_orchestrator
                logger.info(f"Triggering Two-Tier Agent Orchestrator for {issue_key} via Webhook '{event_name}'")
                asyncio.create_task(agent_orchestrator.process_ticket(issue_key))
                triggered_action = "orchestrator"

        return {
            "status": "success",
            "message": f"Webhook '{event_name}' received for {issue_key}",
            "triggered_action": triggered_action,
            "ticket": normalized
        }
    except Exception as e:
        logger.error(f"Error processing Jira Webhook: {e}")
        raise HTTPException(status_code=400, detail=f"Invalid webhook payload: {str(e)}")


@router.post("/jira-attachment-ingest", response_model=Dict[str, Any])
async def trigger_attachment_ingest(request: Request):
    """
    Dedicated endpoint for Jira spreadsheet attachment ingestion.
    Accepts Jira webhook payload or direct JSON: {"issue_key": "KAN-9", "target_object": "Account"}
    """
    try:
        body = await request.json()
        issue_key = body.get("issue_key") or body.get("issue", {}).get("key")
        if not issue_key:
            raise HTTPException(status_code=400, detail="Missing 'issue_key' in request payload.")
        
        target_obj = body.get("target_object")
        from app.services.agents.data_loader_agent import data_loader_agent
        result = await data_loader_agent.load_from_jira_ticket(issue_key.upper(), override_object=target_obj)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in jira-attachment-ingest: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/jira/recent", response_model=Dict[str, Any])
async def get_recent_webhooks():
    """Retrieve recently received Jira webhook events."""
    return {
        "total": len(received_webhooks),
        "events": received_webhooks[:20]
    }
