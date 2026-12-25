import logging
from fastapi import APIRouter, Query, Depends
from typing import Dict, Any, List
from app.core.auth import get_current_user, require_role
from app.services.notification_service import notification_service
from app.services.jira_service import jira_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/notifications", tags=["Live Notification Center"], dependencies=[Depends(get_current_user)])

@router.get("", response_model=List[Dict[str, Any]])
async def list_notifications(
    limit: int = Query(50, ge=1, le=200),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Returns real-time notifications addressed to the signed-in user or console-wide."""
    if jira_service.is_configured():
        try:
            live_issues = await jira_service.search_issues(max_results=100)
            valid_keys = {iss.get("key") for iss in live_issues if iss.get("key")}
            if valid_keys:
                notification_service.sync_live_jira_notifications(valid_keys)
        except Exception as _exc:
            logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/api/v1/notifications.py', 24, _exc)
    return notification_service.get_for_recipient(current_user.get("email") or "", limit=limit)

@router.get("/unread-count", response_model=Dict[str, int])
async def get_unread_notification_count(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Returns current unread count for the signed-in user's notification bell badge."""
    return {"unread_count": notification_service.get_unread_count(recipient_email=current_user.get("email") or "")}

@router.post("/{notif_id}/read", response_model=Dict[str, Any])
async def mark_notification_read(
    notif_id: str,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """Marks a single notification as read for the signed-in recipient."""
    success = notification_service.mark_as_read(notif_id, recipient_email=current_user.get("email") or "")
    return {"success": success, "id": notif_id}

@router.post("/read-all", response_model=Dict[str, Any])
async def mark_all_notifications_read(current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))):
    """Marks notifications visible to the signed-in user as read."""
    count = notification_service.mark_all_read(recipient_email=current_user.get("email") or "")
    return {"success": True, "marked_read": count}

@router.post("/clear-stale", response_model=Dict[str, Any])
async def clear_stale_notifications(current_user: Dict[str, Any] = Depends(require_role(["admin"]))):
    """Purges all historical notifications from memory and disk."""
    notification_service.clear_all_notifications()
    return {"status": "success", "message": "All stale notifications cleared successfully."}
