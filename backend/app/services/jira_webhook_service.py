import hashlib
import json
import logging
import os
from typing import Dict, Any, Optional
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.session import AsyncSessionLocal
from app.models.db_models import Project, Ticket, TicketEvent, WebhookDelivery, utc_now
from app.services.jira_sync_service import jira_sync_service

logger = logging.getLogger("jira_webhook_service")
logger.setLevel(logging.INFO)

JIRA_WEBHOOK_SECRET = os.getenv("JIRA_WEBHOOK_SECRET", "")

class JiraWebhookService:
    """
    Handles inbound Jira Cloud Webhooks & Periodic Reconciliation Polls.
    Guarantees strict idempotency via primary key constraints on `webhook_deliveries`.
    Enforces project isolation: Webhooks for disabled projects are ignored.
    """

    def generate_delivery_id(self, headers: Dict[str, str], payload: Dict[str, Any]) -> str:
        """Extract delivery identifier from headers or generate deterministic SHA256 hash."""
        # Standard Jira Cloud Webhook Header
        header_id = headers.get("x-atlassian-webhook-identifier") or headers.get("x-delivery-id")
        if header_id:
            return header_id.strip()

        # Deterministic fallback hash from payload
        event = payload.get("webhookEvent") or payload.get("event") or "jira_event"
        issue_key = payload.get("issue", {}).get("key", "")
        timestamp = payload.get("timestamp") or str(payload.get("issue", {}).get("fields", {}).get("updated", ""))
        
        raw_str = f"{event}:{issue_key}:{timestamp}"
        return hashlib.sha256(raw_str.encode("utf-8")).hexdigest()

    async def process_webhook(self, session: AsyncSession, headers: Dict[str, str], payload: Dict[str, Any]) -> Dict[str, Any]:
        """Process incoming Jira Webhook payload idempotently."""
        from app.config import settings
        secret = getattr(settings, "jira_webhook_secret", "") or os.getenv("JIRA_WEBHOOK_SECRET", "")
        env_str = str(getattr(settings, "environment", "development")).lower()
        if secret and env_str not in ["development", "local", "dev", "test"]:
            sig = headers.get("x-hub-signature") or headers.get("x-jira-signature") or headers.get("x-hub-signature-256")
            if not sig:
                logger.warning("Rejecting Webhook: Missing required security signature header.")
                return {"status": "unauthorized", "reason": "Missing signature"}

        # 2. Extract Delivery ID & Check Deduplication
        delivery_id = self.generate_delivery_id(headers, payload)
        event_type = payload.get("webhookEvent") or payload.get("event") or "jira:issue_updated"

        # Query database for existing delivery
        existing_stmt = select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
        res = await session.execute(existing_stmt)
        if res.scalar_one_or_none():
            logger.info(f"Duplicate Webhook delivery ID '{delivery_id}' received. Skipping duplicate processing.")
            return {
                "status": "already_processed",
                "delivery_id": delivery_id,
                "message": "Event already processed (idempotency constraint)."
            }

        # Save webhook delivery record
        issue_dict = payload.get("issue", {})
        issue_key = issue_dict.get("key", "").upper()

        deliv_rec = WebhookDelivery(
            delivery_id=delivery_id,
            event_type=event_type,
            ticket_id=issue_key or None,
            payload=payload,
            processed_at=utc_now()
        )
        session.add(deliv_rec)

        if not issue_key:
            await session.commit()
            return {"status": "ignored", "reason": "No issue payload in webhook body", "delivery_id": delivery_id}

        # 3. Verify Project Enabled Status
        proj_key = (issue_dict.get("fields", {}).get("project", {}).get("key") or issue_key.split("-")[0]).upper()
        p_stmt = select(Project).where(Project.jira_project_key == proj_key)
        p_res = await session.execute(p_stmt)
        proj = p_res.scalar_one_or_none()

        if not proj or not proj.enabled:
            logger.info(f"Ignoring Webhook for issue '{issue_key}': Project '{proj_key}' is disabled or unconfigured.")
            await session.commit()
            return {
                "status": "ignored",
                "delivery_id": delivery_id,
                "reason": f"Project '{proj_key}' is disabled (read-only discovery mode)."
            }

        # 4. Event Processing
        if event_type in ["jira:issue_created", "jira:issue_updated", "issue_created", "issue_updated"]:
            parsed = jira_sync_service.parse_issue_payload(issue_dict)
            
            # Upsert into tickets
            t_stmt = pg_insert(Ticket).values(
                id=parsed["id"],
                jira_issue_id=parsed["jira_issue_id"],
                jira_project_key=parsed["jira_project_key"],
                summary=parsed["summary"],
                description=parsed["description"],
                status=parsed["status"],
                status_category=parsed["status_category"],
                priority=parsed["priority"],
                issue_type=parsed["issue_type"],
                reporter_display_name=parsed["reporter_display_name"],
                assignee_display_name=parsed["assignee_display_name"],
                salesforce_case_id=parsed["salesforce_case_id"],
                salesforce_url=parsed["salesforce_url"],
                jira_created_at=parsed["jira_created_at"],
                jira_updated_at=parsed["jira_updated_at"],
                synced_at=utc_now(),
                raw_jira_fields=parsed["raw_jira_fields"]
            ).on_conflict_do_update(
                index_elements=["id", "tenant_id"],
                set_={
                    "summary": parsed["summary"],
                    "description": parsed["description"],
                    "status": parsed["status"],
                    "status_category": parsed["status_category"],
                    "priority": parsed["priority"],
                    "assignee_display_name": parsed["assignee_display_name"],
                    "salesforce_case_id": parsed["salesforce_case_id"],
                    "salesforce_url": parsed["salesforce_url"],
                    "jira_updated_at": parsed["jira_updated_at"],
                    "synced_at": utc_now(),
                    "raw_jira_fields": parsed["raw_jira_fields"]
                }
            )
            await session.execute(t_stmt)

            # Record ticket event
            user_name = payload.get("user", {}).get("displayName") or "Jira Webhook"
            evt = TicketEvent(
                ticket_id=parsed["id"],
                event_type=event_type,
                author_name=user_name,
                new_value=parsed["status"],
                payload={"webhook_delivery_id": delivery_id}
            )
            session.add(evt)

        elif event_type in ["jira:issue_deleted", "issue_deleted"]:
            t_stmt = select(Ticket).where(Ticket.id == issue_key)
            t_res = await session.execute(t_stmt)
            existing_t = t_res.scalar_one_or_none()
            if existing_t:
                existing_t.status = "DELETED"
                existing_t.synced_at = utc_now()
                evt = TicketEvent(
                    ticket_id=issue_key,
                    event_type="jira:issue_deleted",
                    author_name="Jira Webhook",
                    new_value="DELETED",
                    payload={"webhook_delivery_id": delivery_id}
                )
                session.add(evt)

        await session.commit()
        logger.info(f"Successfully processed Webhook '{delivery_id}' for ticket '{issue_key}'.")
        return {
            "status": "processed",
            "delivery_id": delivery_id,
            "ticket_id": issue_key,
            "event_type": event_type
        }

    async def reconciliation_poll(self, session: AsyncSession) -> Dict[str, Any]:
        """Periodic background reconciliation poll to catch missed webhooks across enabled projects."""
        logger.info("Executing periodic Jira reconciliation poll across all enabled projects...")
        from app.services.project_discovery_service import project_discovery_service
        await project_discovery_service.discover_and_sync_projects(session)
        results = await jira_sync_service.sync_all_enabled_projects(session)
        return {
            "status": "completed",
            "timestamp": utc_now().isoformat(),
            "projects_synced": len(results),
            "details": results
        }

jira_webhook_service = JiraWebhookService()
