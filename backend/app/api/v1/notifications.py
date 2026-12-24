from fastapi import APIRouter, Query, HTTPException, Depends
from typing import Dict, Any, List
from app.core.blocking import run_blocking
from app.core.auth import get_current_user, require_role
from app.services.notification_service import notification_service
from app.services.jira_service import jira_service

router = APIRouter(prefix="/notifications", tags=["Live Notification Center"], dependencies=[Depends(get_current_user)])

@router.get("", response_model=List[Dict[str, Any]])
async def list_notifications(limit: int = Query(50, ge=1, le=200)):
    """Returns real-time notifications for auto-resolved tickets and human approval requests."""
    if jira_service.is_configured():
        try:
            live_issues = await jira_service.search_issues(max_results=100)
            valid_keys = {iss.get("key") for iss in live_issues if iss.get("key")}
            if valid_keys:
                await run_blocking(notification_service.sync_live_jira_notifications, valid_keys)
        except Exception:
            pass
    return await run_blocking(notification_service.get_notifications, limit=limit)

@router.get("/unread-count", response_model=Dict[str, int])
async def get_unread_notification_count():
    """Returns current unread count for the Header notification bell badge."""
    return {"unread_count": await run_blocking(notification_service.get_unread_count)}

@router.post("/{notif_id}/read", response_model=Dict[str, Any])
async def mark_notification_read(
    notif_id: str,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """Marks a single notification as read."""
    success = await run_blocking(notification_service.mark_as_read, notif_id)
    return {"success": success, "id": notif_id}

@router.post("/read-all", response_model=Dict[str, Any])
async def mark_all_notifications_read(current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))):
    """Marks all notifications as read."""
    count = await run_blocking(notification_service.mark_all_read)
    return {"success": True, "marked_read": count}

@router.post("/clear-stale", response_model=Dict[str, Any])
async def clear_stale_notifications(current_user: Dict[str, Any] = Depends(require_role(["admin"]))):
    """Purges all historical notifications from memory and disk."""
    await run_blocking(notification_service.clear_all_notifications)
    return {"status": "success", "message": "All stale notifications cleared successfully."}
