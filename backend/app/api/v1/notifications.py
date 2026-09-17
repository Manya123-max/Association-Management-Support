from fastapi import APIRouter, Query, HTTPException
from typing import Dict, Any, List
from app.services.notification_service import notification_service

router = APIRouter(prefix="/notifications", tags=["Live Notification Center"])

@router.get("", response_model=List[Dict[str, Any]])
async def list_notifications(limit: int = Query(50, ge=1, le=200)):
    """Returns real-time notifications for auto-resolved tickets and human approval requests."""
    return notification_service.get_notifications(limit=limit)

@router.get("/unread-count", response_model=Dict[str, int])
async def get_unread_notification_count():
    """Returns current unread count for the Header notification bell badge."""
    return {"unread_count": notification_service.get_unread_count()}

@router.post("/{notif_id}/read", response_model=Dict[str, Any])
async def mark_notification_read(notif_id: str):
    """Marks a single notification as read."""
    success = notification_service.mark_as_read(notif_id)
    return {"success": success, "id": notif_id}

@router.post("/read-all", response_model=Dict[str, Any])
async def mark_all_notifications_read():
    """Marks all notifications as read."""
    count = notification_service.mark_all_read()
    return {"success": True, "marked_read": count}
