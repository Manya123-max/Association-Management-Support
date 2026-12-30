"""
Persistent store for real-time operational notifications.
Tracks auto-resolved tickets, human approval requests, and manager actions.
"""
import os
import json
import time
import uuid
import logging
from typing import Dict, Any, List, Optional
from app.core.company_files import company_path
from app.core.tenant_context import PerTenant

logger = logging.getLogger(__name__)

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
DEFAULT_NOTIFICATIONS_FILE = os.path.join(DATA_DIR, "notifications.json")
NOTIFICATIONS_FILE = DEFAULT_NOTIFICATIONS_FILE
OLD_NOTIFICATIONS_FILE = os.path.join(os.path.dirname(__file__), "notifications.json")
MAX_NOTIFICATIONS = 200


class _NotificationState:
    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []
        self.loaded = False


_states = PerTenant(_NotificationState)


def _state() -> _NotificationState:
    """The current company's notifications, read from storage the first time they are needed."""
    state = _states._pt_current()
    if not state.loaded:
        state.loaded = True
        _load_from_disk()
    return state


def __getattr__(name: str) -> Any:
    if name == "_notifications":
        return _state().items
    raise AttributeError(name)


_KNOWN_NOTIF_KEYS = {
    "id", "ticketId", "ticket_id", "type", "notif_type", "title", "message",
    "severity", "operationalPriority", "effortLevel", "securityRisk",
    "sfdcCaseId", "sfdcUrl", "summary", "recipientEmail", "recipient_email",
    "recipientName", "actionUrl", "unread", "timestamp",
}


def _row_to_notif_dict(row) -> Dict[str, Any]:
    extra = dict(row.extra_payload or {})
    item = {
        **extra,
        "id": row.id,
        "ticketId": row.ticket_id,
        "ticket_id": row.ticket_id,
        "type": row.notif_type,
        "notif_type": row.notif_type,
        "title": row.title,
        "message": row.message,
        "time": extra.get("time", "Just now"),
        "timestamp": row.created_at_ts,
        "severity": row.severity,
        "unread": bool(row.unread),
        "operationalPriority": row.operational_priority,
        "effortLevel": row.effort_level,
        "securityRisk": row.security_risk,
        "sfdcCaseId": row.sfdc_case_id,
        "sfdcUrl": row.sfdc_url,
        "summary": row.summary,
        "recipientEmail": row.recipient_email,
        "recipient_email": row.recipient_email,
        "recipientName": row.recipient_name,
        "actionUrl": row.action_url,
    }
    return item


def _load_from_disk():
    if NOTIFICATIONS_FILE == DEFAULT_NOTIFICATIONS_FILE:
        try:
            from sqlalchemy import select, desc
            from app.db.session import SyncSessionLocal
            from app.models.db_models import AppNotificationRecord

            with SyncSessionLocal() as session:
                rows = session.execute(
                    select(AppNotificationRecord).order_by(desc(AppNotificationRecord.created_at_ts)).limit(MAX_NOTIFICATIONS)
                ).scalars().all()
                if not rows and (os.path.exists(company_path(DEFAULT_NOTIFICATIONS_FILE)) or os.path.exists(company_path(OLD_NOTIFICATIONS_FILE))):
                    legacy = company_path(DEFAULT_NOTIFICATIONS_FILE) if os.path.exists(company_path(DEFAULT_NOTIFICATIONS_FILE)) else company_path(OLD_NOTIFICATIONS_FILE)
                    from app.db.json_state_migration import migrate_json_state_to_db
                    migrate_json_state_to_db(notifications_path=legacy)
                    rows = session.execute(
                        select(AppNotificationRecord).order_by(desc(AppNotificationRecord.created_at_ts)).limit(MAX_NOTIFICATIONS)
                    ).scalars().all()
                _state().items = [_row_to_notif_dict(r) for r in rows]
                return
        except Exception as e:
            logger.debug(f"PostgreSQL notification load fallback: {e}")

    os.makedirs(DATA_DIR, exist_ok=True)
    target_file = company_path(NOTIFICATIONS_FILE) if os.path.exists(company_path(NOTIFICATIONS_FILE)) else company_path(OLD_NOTIFICATIONS_FILE)
    if os.path.exists(target_file):
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    _state().items = loaded
                    logger.info(f"Loaded {len(_state().items)} notifications from disk")
        except Exception as e:
            logger.warning(f"Could not load notifications from disk ({e}). Initializing clean state.")
            _state().items = []


def _save_to_disk():
    if NOTIFICATIONS_FILE == DEFAULT_NOTIFICATIONS_FILE:
        try:
            from sqlalchemy import delete
            from app.db.session import SyncSessionLocal
            from app.models.db_models import AppNotificationRecord

            with SyncSessionLocal() as session:
                keep_ids = []
                for n in _state().items[:MAX_NOTIFICATIONS]:
                    nid = str(n.get("id") or f"notif-{uuid.uuid4().hex[:10]}")
                    keep_ids.append(nid)
                    rec = session.get(AppNotificationRecord, nid)
                    rec_email = (n.get("recipientEmail") or n.get("recipient_email") or "").lower() or None
                    extra = {k: v for k, v in n.items() if k not in _KNOWN_NOTIF_KEYS}
                    if rec:
                        rec.ticket_id = str(n.get("ticketId") or n.get("ticket_id") or "")
                        rec.notif_type = str(n.get("type") or n.get("notif_type") or "info")
                        rec.title = str(n.get("title") or "")[:512]
                        rec.message = str(n.get("message") or "")
                        rec.severity = str(n.get("severity") or "info")
                        rec.operational_priority = n.get("operationalPriority")
                        rec.effort_level = n.get("effortLevel")
                        rec.security_risk = n.get("securityRisk")
                        rec.sfdc_case_id = n.get("sfdcCaseId")
                        rec.sfdc_url = n.get("sfdcUrl")
                        rec.summary = n.get("summary")
                        rec.recipient_email = rec_email
                        rec.recipient_name = n.get("recipientName")
                        rec.action_url = n.get("actionUrl")
                        rec.unread = bool(n.get("unread", True))
                        rec.created_at_ts = float(n.get("timestamp") or time.time())
                        rec.extra_payload = extra
                    else:
                        session.add(AppNotificationRecord(
                            id=nid,
                            ticket_id=str(n.get("ticketId") or n.get("ticket_id") or ""),
                            notif_type=str(n.get("type") or n.get("notif_type") or "info"),
                            title=str(n.get("title") or "")[:512],
                            message=str(n.get("message") or ""),
                            severity=str(n.get("severity") or "info"),
                            operational_priority=n.get("operationalPriority"),
                            effort_level=n.get("effortLevel"),
                            security_risk=n.get("securityRisk"),
                            sfdc_case_id=n.get("sfdcCaseId"),
                            sfdc_url=n.get("sfdcUrl"),
                            summary=n.get("summary"),
                            recipient_email=rec_email,
                            recipient_name=n.get("recipientName"),
                            action_url=n.get("actionUrl"),
                            unread=bool(n.get("unread", True)),
                            created_at_ts=float(n.get("timestamp") or time.time()),
                            extra_payload=extra,
                        ))
                if keep_ids:
                    session.execute(delete(AppNotificationRecord).where(AppNotificationRecord.id.notin_(keep_ids)))
                else:
                    session.execute(delete(AppNotificationRecord))
                session.commit()
            return
        except Exception as e:
            logger.debug(f"PostgreSQL notification save fallback: {e}")

    os.makedirs(DATA_DIR, exist_ok=True)
    tmp_file = f"{company_path(NOTIFICATIONS_FILE)}.tmp.{os.getpid()}"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(_state().items, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_file, company_path(NOTIFICATIONS_FILE))
    except Exception as e:
        logger.warning(f"Could not save notifications to disk: {e}")
        if os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except Exception as _exc:
                logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/notification_service.py', 173, _exc)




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
        notif_id = f"notif-{notif_type}-{ticket_id}-{int(now)}"

        # Avoid immediate duplicate notifications for the same ticket, type and addressee
        for existing in _state().items[:10]:
            if (existing.get("ticketId") == ticket_id and existing.get("type") == notif_type
                    and (existing.get("recipientEmail") or None) == (recipient_email or None)):
                return existing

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
            "recipientEmail": (recipient_email or "").lower() or None,
            "recipient_email": (recipient_email or "").lower() or None,
            "recipientName": recipient_name,
            "actionUrl": action_url
        }

        _state().items.insert(0, notif)
        while len(_state().items) > MAX_NOTIFICATIONS:
            _state().items.pop()
        _save_to_disk()
        return notif

    @staticmethod
    def _visible_to_recipient(notif: Dict[str, Any], recipient_email: Optional[str]) -> bool:
        target = (notif.get("recipientEmail") or "").strip().lower()
        if not target:
            return True
        if not recipient_email:
            return False
        return target == recipient_email.strip().lower()

    def get_for_recipient(self, email: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Notices addressed to one person, plus the unaddressed console-wide ones."""
        _load_from_disk()
        items = [n for n in _state().items if self._visible_to_recipient(n, email)]
        return items[:limit]

    def get_notifications(self, limit: int = 50, unread_only: bool = False, recipient_email: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns notifications ordered newest first, optionally filtered by recipient."""
        _load_from_disk()
        items = _state().items
        if recipient_email is not None:
            items = [n for n in items if self._visible_to_recipient(n, recipient_email)]
        if unread_only:
            items = [n for n in items if n.get("unread")]
        return items[:limit]

    def mark_as_read(self, notif_id: str, recipient_email: Optional[str] = None) -> bool:
        """Marks a notification as read if visible to the caller."""
        for n in _state().items:
            if n.get("id") == notif_id:
                if recipient_email is not None and not self._visible_to_recipient(n, recipient_email):
                    return False
                n["unread"] = False
                _save_to_disk()
                return True
        return False

    def mark_all_read(self, recipient_email: Optional[str] = None) -> int:
        """Marks notifications visible to the caller as read."""
        count = 0
        for n in _state().items:
            if recipient_email is not None and not self._visible_to_recipient(n, recipient_email):
                continue
            if n.get("unread"):
                n["unread"] = False
                count += 1
        if count > 0:
            _save_to_disk()
        return count

    def get_unread_count(self, recipient_email: Optional[str] = None) -> int:
        """Returns the number of unread notifications visible to the caller."""
        _load_from_disk()
        return sum(
            1
            for n in _state().items
            if n.get("unread")
            and (recipient_email is None or self._visible_to_recipient(n, recipient_email))
        )

    def resolve_ticket_notifications(self, ticket_id: str) -> None:
        """Removes or updates approval-required notifications for a ticket once resolved."""
        clean_id = (ticket_id or "").strip().upper()
        if not clean_id:
            return
        modified = False
        for n in _state().items:
            if n.get("ticketId", "").upper() == clean_id or n.get("ticket_id", "").upper() == clean_id:
                if n.get("type") in ("approval-required", "approval_required") or n.get("notif_type") in ("approval-required", "approval_required"):
                    n["type"] = "auto-resolved"
                    n["notif_type"] = "auto-resolved"
                    n["title"] = f"[RESOLVED] {n.get('summary', clean_id)}"
                    n["severity"] = "success"
                    n["unread"] = False
                    modified = True
        if modified:
            _save_to_disk()

    def clear_ticket_notifications(self, ticket_id: str) -> None:
        """Removes all notifications associated with a deleted Jira ticket."""
        clean_id = (ticket_id or "").strip().upper()
        if not clean_id:
            return
        _load_from_disk()
        initial_len = len(_state().items)
        _state().items = [
            n for n in _state().items
            if n.get("ticketId", "").upper() != clean_id and n.get("ticket_id", "").upper() != clean_id
        ]
        if len(_state().items) != initial_len:
            _save_to_disk()

    def sync_live_jira_notifications(self, valid_ticket_keys: set) -> None:
        """Purges notifications for tickets that no longer exist in live Jira."""
        if not valid_ticket_keys:
            return
        uppercase_valid = {k.upper() for k in valid_ticket_keys}
        initial_len = len(_state().items)
        _state().items = [
            n for n in _state().items
            if (n.get("ticketId", "").upper() in uppercase_valid or n.get("ticket_id", "").upper() in uppercase_valid or (time.time() - n.get("timestamp", 0) < 86400 * 7))
        ]
        if len(_state().items) != initial_len:
            _save_to_disk()

    def clear_all_notifications(self) -> None:
        """Clears all notifications from memory and disk."""
        _state().items = []
        _save_to_disk()


notification_service = NotificationService()
