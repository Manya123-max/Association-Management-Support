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

logger = logging.getLogger(__name__)

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
NOTIFICATIONS_FILE = os.path.join(DATA_DIR, "notifications.json")
OLD_NOTIFICATIONS_FILE = os.path.join(os.path.dirname(__file__), "notifications.json")
MAX_NOTIFICATIONS = 200

_notifications: List[Dict[str, Any]] = []


def _load_from_disk():
    global _notifications
    os.makedirs(DATA_DIR, exist_ok=True)
    
    # Auto-migrate legacy file if new one doesn't exist
    if not os.path.exists(NOTIFICATIONS_FILE) and os.path.exists(OLD_NOTIFICATIONS_FILE):
        try:
            import shutil
            shutil.copy2(OLD_NOTIFICATIONS_FILE, NOTIFICATIONS_FILE)
            logger.info(f"Migrated legacy notifications.json to {NOTIFICATIONS_FILE}")
        except Exception as e:
            logger.warning(f"Could not migrate legacy notifications: {e}")

    target_file = NOTIFICATIONS_FILE if os.path.exists(NOTIFICATIONS_FILE) else OLD_NOTIFICATIONS_FILE
    if os.path.exists(target_file):
        try:
            with open(target_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    _notifications = loaded
                    logger.info(f"Loaded {len(_notifications)} notifications from disk")
        except Exception as e:
            logger.warning(f"Could not load notifications from disk ({e}). Initializing clean state.")
            _notifications = []


def _save_to_disk():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp_file = f"{NOTIFICATIONS_FILE}.tmp.{os.getpid()}"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(_notifications, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_file, NOTIFICATIONS_FILE)
    except Exception as e:
        logger.warning(f"Could not save notifications to disk: {e}")
        if os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except Exception:
                pass


# Initialize on import
_load_from_disk()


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
        global _notifications
        now = time.time()
        notif_id = f"notif-{notif_type}-{ticket_id}-{int(now)}"

        # Avoid immediate duplicate notifications for the same ticket, type and addressee
        for existing in _notifications[:10]:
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

        _notifications.insert(0, notif)
        while len(_notifications) > MAX_NOTIFICATIONS:
            _notifications.pop()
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
        items = [n for n in _notifications if self._visible_to_recipient(n, email)]
        return items[:limit]

    def get_notifications(self, limit: int = 50, unread_only: bool = False, recipient_email: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns notifications ordered newest first, optionally filtered by recipient."""
        _load_from_disk()
        items = _notifications
        if recipient_email is not None:
            items = [n for n in items if self._visible_to_recipient(n, recipient_email)]
        if unread_only:
            items = [n for n in items if n.get("unread")]
        return items[:limit]

    def mark_as_read(self, notif_id: str, recipient_email: Optional[str] = None) -> bool:
        """Marks a notification as read if visible to the caller."""
        for n in _notifications:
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
        for n in _notifications:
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
            for n in _notifications
            if n.get("unread")
            and (recipient_email is None or self._visible_to_recipient(n, recipient_email))
        )

    def resolve_ticket_notifications(self, ticket_id: str) -> None:
        """Removes or updates approval-required notifications for a ticket once resolved."""
        global _notifications
        clean_id = (ticket_id or "").strip().upper()
        if not clean_id:
            return
        modified = False
        for n in _notifications:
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
        global _notifications
        clean_id = (ticket_id or "").strip().upper()
        if not clean_id:
            return
        _load_from_disk()
        initial_len = len(_notifications)
        _notifications = [
            n for n in _notifications 
            if n.get("ticketId", "").upper() != clean_id and n.get("ticket_id", "").upper() != clean_id
        ]
        if len(_notifications) != initial_len:
            _save_to_disk()

    def sync_live_jira_notifications(self, valid_ticket_keys: set) -> None:
        """Purges notifications for tickets that no longer exist in live Jira."""
        global _notifications
        if not valid_ticket_keys:
            return
        uppercase_valid = {k.upper() for k in valid_ticket_keys}
        initial_len = len(_notifications)
        _notifications = [
            n for n in _notifications 
            if (n.get("ticketId", "").upper() in uppercase_valid or n.get("ticket_id", "").upper() in uppercase_valid or (time.time() - n.get("timestamp", 0) < 86400 * 7))
        ]
        if len(_notifications) != initial_len:
            _save_to_disk()

    def clear_all_notifications(self) -> None:
        """Clears all notifications from memory and disk."""
        global _notifications
        _notifications = []
        _save_to_disk()


notification_service = NotificationService()
