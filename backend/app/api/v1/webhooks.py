import hmac
import hashlib
import logging
from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from typing import Dict, Any, Optional
from app.config import settings

logger = logging.getLogger("jira_webhook")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="/webhooks", tags=["Jira Webhooks"])

received_webhooks: list = []

def verify_jira_signature(raw_body: bytes, signature_header: Optional[str]) -> bool:
    """
    Verifies HMAC-SHA256 signature over raw request body using JIRA_WEBHOOK_SECRET.
    Uses hmac.compare_digest for constant-time security comparison.
    """
    if not settings.jira_webhook_secret:
        if str(settings.environment).lower() != "development":
            logger.error("[Jira Webhook Security] JIRA_WEBHOOK_SECRET is empty in non-development environment.")
            return False
        # Development mode fallback only if no secret set
        return True

    if not signature_header:
        return False

    # Extract hex digest (supports format "sha256=abcdef..." or raw hex)
    clean_sig = signature_header.replace("sha256=", "").strip()
    expected_hmac = hmac.new(
        settings.jira_webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(expected_hmac.lower(), clean_sig.lower())


@router.post("/jira", response_model=Dict[str, Any])
async def handle_jira_webhook(
    request: Request,
    x_hub_signature: Optional[str] = Header(None, alias="X-Hub-Signature"),
    x_atlassian_webhook_signature: Optional[str] = Header(None, alias="X-Atlassian-Webhook-Signature"),
    x_signature: Optional[str] = Header(None, alias="X-Signature")
):
    """
    Jira Webhook Receiver Endpoint.
    Verifies HMAC-SHA256 signature over raw body before parsing or processing.
    """
    # Refuse to process in non-development if secret is empty
    if str(settings.environment).lower() != "development" and not settings.jira_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Webhook Configuration Error: JIRA_WEBHOOK_SECRET must be configured in non-development environment."
        )

    raw_body = await request.body()
    sig_header = x_hub_signature or x_atlassian_webhook_signature or x_signature

    if not verify_jira_signature(raw_body, sig_header):
        logger.warning("[Jira Webhook Security] HMAC signature verification failed or signature header missing.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: Invalid or missing Jira webhook HMAC-SHA256 signature."
        )

    try:
        import json
        body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        event_name = body.get("webhookEvent", "unknown_event")
        issue = body.get("issue", {})
        issue_key = issue.get("key", "UNKNOWN")
        fields = issue.get("fields", {})

        summary = fields.get("summary", "No summary provided")
        description = fields.get("description", "")
        priority = fields.get("priority", {}).get("name", "Medium")
        status_name = fields.get("status", {}).get("name", "Open")
        issue_type = fields.get("issuetype", {}).get("name", "Task")
        assignee = fields.get("assignee", {}).get("displayName") if fields.get("assignee") else "Unassigned"

        normalized = {
            "id": f"jira-hook-{issue_key}",
            "key": issue_key,
            "title": summary,
            "description": str(description),
            "status": status_name,
            "priority": priority,
            "issue_type": issue_type,
            "assignee": assignee,
            "source": "Jira Cloud Webhook",
            "event_name": event_name,
            "received_at": body.get("timestamp")
        }

        received_webhooks.insert(0, normalized)
        logger.info(f"Successfully verified & processed Jira Webhook event '{event_name}' for ticket {issue_key}")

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
                asyncio.create_task(data_loader_agent.load_from_jira_ticket(issue_key))
                triggered_action = "data_loader"
            else:
                from app.services.agents.agent_orchestrator import agent_orchestrator
                asyncio.create_task(agent_orchestrator.process_ticket(issue_key))
                triggered_action = "orchestrator"

        return {
            "status": "success",
            "message": f"Webhook '{event_name}' verified and received for {issue_key}",
            "triggered_action": triggered_action,
            "ticket": normalized
        }
    except Exception as e:
        logger.error(f"Error processing Jira Webhook: {e}")
        raise HTTPException(status_code=400, detail="Invalid webhook JSON payload.")

@router.get("/jira/recent", response_model=Dict[str, Any])
async def get_recent_webhooks():
    return {
        "total": len(received_webhooks),
        "events": received_webhooks[:20]
    }
