"""
Operational notifications: auto-resolved tickets, approval requests and manager actions.

Stored in Postgres and limited to the current tenant. These calls block: from async code, use
run_blocking.
"""
import logging
import time
import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, or_, select, update

from app.db.session import SyncSessionLocal
from app.models.db_models import ConsoleNotification

logger = logging.getLogger(__name__)

MAX_NOTIFICATIONS = 200  # per tenant
RECENT = 10              # a repeat of something this recent is not announced again
APPROVAL_TYPES = ("approval-required", "approval_required")


def _newest_first(stmt):
    return stmt.order_by(ConsoleNotification.timestamp.desc(), ConsoleNotification.id)


def _as_dict(row: ConsoleNotification) -> Dict[str, Any]:
    return {**row.data, "unread": row.unread}


def _for_ticket(ticket_id: str):
    return func.upper(ConsoleNotification.ticket_id) == ticket_id


class NotificationService:
    def add_notification(
        self,
        ticket_id: str,
        notif_type: str,  # "auto-resolved", "approval-required", "approved"
        title: str,
        message: str,
        severity: str = "info",  # "success", "warning", "error", "info"
        operational_priority: str = "P2",
        effort_level: str = "Low",
        security_risk: str = "Secure",
        sfdc_case_id: Optional[str] = None,
        sfdc_url: Optional[str] = None,
        summary: Optional[str] = None,
        recipient_email: Optional[str] = None,
        recipient_name: Optional[str] = None,
        action_url: Optional[str] = None
    ) -> Dict[str, Any]:
        """Creates and persists a new operational notification."""
        now = time.time()
        notif_id = f"notif-{notif_type}-{ticket_id}-{int(now)}-{uuid.uuid4().hex[:6]}"
        addressee = (recipient_email or "").lower() or None

        notif = {
            "id": notif_id,
            "ticketId": ticket_id,
            "ticket_id": ticket_id,
            "type": notif_type,
            "notif_type": notif_type,
            "title": title,
            "message": message,
            "time": "Just now",
            "timestamp": now,
            "severity": severity,
            "unread": True,
            "operationalPriority": operational_priority,
            "effortLevel": effort_level,
            "securityRisk": security_risk,
            "sfdcCaseId": sfdc_case_id,
            "sfdcUrl": sfdc_url,
            "summary": summary or message,
            # When set, this notice is addressed to one person (e.g. an approver) rather than the whole console.
            "recipientEmail": addressee,
            "recipient_email": addressee,
            "recipientName": recipient_name,
            "actionUrl": action_url
        }

        with SyncSessionLocal() as session:
            # Avoid immediate duplicate notifications for the same ticket, type and addressee
            for row in session.execute(_newest_first(select(ConsoleNotification)).limit(RECENT)).scalars():
                if (row.ticket_id, row.notif_type, row.recipient_email) == (ticket_id, notif_type, addressee):
                    return _as_dict(row)

            session.add(ConsoleNotification(
                id=notif_id, ticket_id=ticket_id, notif_type=notif_type,
                recipient_email=addressee, unread=True, timestamp=now, data=notif,
            ))
            session.flush()
            old = session.execute(
                _newest_first(select(ConsoleNotification.id)).offset(MAX_NOTIFICATIONS)
            ).scalars().all()
            if old:
                session.execute(delete(ConsoleNotification).where(ConsoleNotification.id.in_(old)))
            session.commit()
        return notif

    @staticmethod
    def _list(limit: int, *where) -> List[Dict[str, Any]]:
        with SyncSessionLocal() as session:
            stmt = _newest_first(select(ConsoleNotification).where(*where)).limit(limit)
            return [_as_dict(row) for row in session.execute(stmt).scalars()]

    def get_for_recipient(self, email: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Notices addressed to one person, plus the unaddressed console-wide ones."""
        return self._list(limit, or_(
            ConsoleNotification.recipient_email.is_(None),
            ConsoleNotification.recipient_email == (email or "").lower(),
        ))

    def get_notifications(self, limit: int = 50, unread_only: bool = False) -> List[Dict[str, Any]]:
        """Returns notifications ordered newest first."""
        return self._list(limit, *([ConsoleNotification.unread.is_(True)] if unread_only else []))

    @staticmethod
    def _change(stmt) -> int:
        with SyncSessionLocal() as session:
            count = session.execute(stmt.execution_options(synchronize_session=False)).rowcount
            session.commit()
            return count

    def mark_as_read(self, notif_id: str) -> bool:
        """Marks a notification as read."""
        return self._change(
            update(ConsoleNotification).where(ConsoleNotification.id == notif_id).values(unread=False)
        ) > 0

    def mark_all_read(self) -> int:
        """Marks all notifications as read."""
        return self._change(
            update(ConsoleNotification).where(ConsoleNotification.unread.is_(True)).values(unread=False)
        )

    def get_unread_count(self) -> int:
        """Returns the number of unread notifications."""
        with SyncSessionLocal() as session:
            return session.execute(
                select(func.count(ConsoleNotification.id)).where(ConsoleNotification.unread.is_(True))
            ).scalar_one()

    def resolve_ticket_notifications(self, ticket_id: str) -> None:
        """Turns a ticket's approval requests into resolved notices."""
        clean_id = (ticket_id or "").strip().upper()
        if not clean_id:
            return
        with SyncSessionLocal() as session:
            rows = session.execute(select(ConsoleNotification).where(
                _for_ticket(clean_id), ConsoleNotification.notif_type.in_(APPROVAL_TYPES)
            ).with_for_update()).scalars().all()
            for row in rows:
                row.notif_type = "auto-resolved"
                row.unread = False
                row.data = {
                    **row.data,
                    "type": "auto-resolved",
                    "notif_type": "auto-resolved",
                    "title": f"[RESOLVED] {row.data.get('summary', clean_id)}",
                    "severity": "success",
                }
            session.commit()

    def clear_ticket_notifications(self, ticket_id: str) -> None:
        """Removes all notifications associated with a deleted Jira ticket."""
        clean_id = (ticket_id or "").strip().upper()
        if clean_id:
            self._change(delete(ConsoleNotification).where(_for_ticket(clean_id)))

    def sync_live_jira_notifications(self, valid_ticket_keys: set) -> None:
        """Purges week-old notifications for tickets that no longer exist in live Jira."""
        if not valid_ticket_keys:
            return
        self._change(delete(ConsoleNotification).where(
            func.upper(ConsoleNotification.ticket_id).not_in({k.upper() for k in valid_ticket_keys}),
            ConsoleNotification.timestamp <= time.time() - 86400 * 7,
        ))

    def clear_all_notifications(self) -> None:
        """Clears the current tenant's notifications."""
        self._change(delete(ConsoleNotification))


notification_service = NotificationService()
