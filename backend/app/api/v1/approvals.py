"""
Approval routing API.

Who may approve is resolved from the Salesforce org and Jira account that are connected right now,
so these endpoints return different people when the connections change. The approver identity used
for a decision always comes from the signed-in user, never from the request body.
"""
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.blocking import run_blocking
from app.config import settings
from app.core.auth import (
    create_scoped_token,
    decode_scoped_token,
    get_current_tenant_id,
    get_current_user,
    get_current_user_optional,
    require_role,
)
from app.db.session import AsyncSessionLocal
from app.models.db_models import ApprovalRecipient, ApprovalRequest
from app.services.approval_request_service import ApprovalRoutingError, approval_request_service
from app.services.approver_directory_service import approver_directory_service
from app.services.tenant_connection_service import tenant_connection_service
from app.services.notification_service import notification_service

logger = logging.getLogger("approvals_api")

router = APIRouter(prefix="/approvals", tags=["Human Approval Routing"])

# A session scoped to reviewing one request, obtained by following the link in an approval email.
LINK_COOKIE = "nexus_approval_link"
LINK_PURPOSE = "approval_link"
LINK_SESSION_SECONDS = 30 * 60


class LinkExchangeRequest(BaseModel):
    request_id: str
    token: str


async def _approval_actor(request: Request, request_id: str) -> Tuple[str, str, str]:
    """
    Who is acting on this request, and how they proved it: either a signed-in console account,
    or the emailed link for this one request. Returns (email, method, tenant_id).

    Someone arriving by link has no console session, so the tenant comes from the request they
    were sent. The link already proves they were one of its recipients.
    """
    scoped = request.cookies.get(LINK_COOKIE)
    if scoped:
        claims = decode_scoped_token(scoped, LINK_PURPOSE)
        if claims.get("request_id") == request_id and claims.get("email"):
            async with AsyncSessionLocal() as session:
                approval = await session.get(ApprovalRequest, request_id)
            if not approval:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That request no longer exists.")
            return claims["email"], "email_link", approval.tenant_id

    user = await get_current_user_optional(request)
    if user:
        if user.get("role") not in ("admin", "approver"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your account does not have permission to approve.",
            )
        if not user.get("email"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your account has no email address.")
        return user["email"], "console", user.get("tenant_id") or "tenant_default"

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Sign in, or open this request using the link in your approval email.",
    )


class DecisionRequest(BaseModel):
    decision: str = Field(description="APPROVED or REJECTED")
    comments: Optional[str] = Field(default=None, max_length=2000)
    expected_plan_hash: Optional[str] = Field(default=None, description="Guards against the plan changing after it was sent")


@router.get("/directory", response_model=Dict[str, Any])
async def get_approver_directory(
    project_key: Optional[str] = Query(default=None, description="Jira project key, e.g. CRAFT"),
    requester_email: Optional[str] = Query(default=None),
    refresh: bool = Query(default=False, description="Bypass the cache and re-read the connected systems"),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "operator"])),
):
    """Shows who would be asked to approve, and which connected systems they came from."""
    directory = await approver_directory_service.resolve(project_key, requester_email=requester_email, force_refresh=refresh)
    return {
        **directory.summary(),
        "approvers": [a.model_dump() for a in directory.approvers],
        "resolved_at": directory.resolved_at,
    }


@router.post("/directory/refresh", response_model=Dict[str, Any])
async def refresh_approver_directory(current_user: Dict[str, Any] = Depends(require_role(["admin"]))):
    """Forgets every cached approver list; the next lookup re-reads Salesforce and Jira."""
    approver_directory_service.invalidate()
    identity = await approver_directory_service.get_connection_identity(force=True)
    return {"status": "refreshed", "connection": identity.model_dump()}


@router.get("/mine", response_model=List[Dict[str, Any]])
async def list_my_approvals(
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Approval requests waiting on the signed-in user."""
    return await approval_request_service.list_pending_for(current_user.get("email") or "", tenant_id=tenant_id)


@router.get("/notifications/mine", response_model=List[Dict[str, Any]])
async def list_my_notifications(
    limit: int = Query(50, ge=1, le=200),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """In-app notices addressed to the signed-in user, plus console-wide ones."""
    return await run_blocking(notification_service.get_for_recipient, current_user.get("email") or "", limit=limit)


@router.post("/link/exchange", response_model=Dict[str, Any])
async def open_request_from_email_link(payload: LinkExchangeRequest, response: Response):
    """
    Turns the one-time link from an approval email into a short session for that one request.

    This only opens the request for review. It never approves anything: that is a separate,
    deliberate step. The link stays usable until the request is decided or expires, so an
    approver can come back to it, and every use is recorded.
    """
    token_hash = approval_request_service.hash_link_token(payload.token)
    now = datetime.now(timezone.utc)

    async with AsyncSessionLocal() as session:
        recipient = (await session.execute(
            select(ApprovalRecipient).where(
                ApprovalRecipient.request_id == payload.request_id,
                ApprovalRecipient.link_token_hash == token_hash,
            )
        )).scalars().first()
        if not recipient:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This link is not valid.")
        if recipient.link_token_expires_at and recipient.link_token_expires_at < now:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This link has expired.")

        approval = await session.get(ApprovalRequest, payload.request_id)
        if not approval:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That request no longer exists.")

        if recipient.link_token_used_at is None:
            recipient.link_token_used_at = now
        approval.audit_events = (approval.audit_events or []) + [
            {"event": "LINK_OPENED", "at": now.isoformat(), "by": recipient.email}
        ]
        await session.commit()

        summary = {
            "request_id": approval.id,
            "ticket_id": approval.ticket_id,
            "title": approval.title,
            "action_summary": approval.action_summary,
            "risk_notes": approval.risk_notes or [],
            "requested_by": approval.requested_by,
            "required_level": approval.required_level,
            "status": approval.status,
            "expires_at": approval.expires_at.isoformat() if approval.expires_at else None,
            "decided_by": approval.decided_by,
        }
        approver_email = recipient.email

    response.set_cookie(
        key=LINK_COOKIE,
        value=create_scoped_token(LINK_PURPOSE, {"request_id": payload.request_id, "email": approver_email}, LINK_SESSION_SECONDS),
        max_age=LINK_SESSION_SECONDS,
        httponly=True,
        secure=settings.cookie_is_secure,
        samesite="lax",
        path="/",
    )
    return {"request": summary, "approver_email": approver_email, "expires_in_seconds": LINK_SESSION_SECONDS}


@router.post("/{request_id}/decision", response_model=Dict[str, Any])
async def record_approval_decision(
    request_id: str,
    payload: DecisionRequest,
    request: Request,
):
    """
    Records an approve or reject. The approver is whoever proved who they are, either by
    signing in or through the link addressed to them. A caller can never name someone else.
    """
    approver_email, method, tenant_id = await _approval_actor(request, request_id)
    # Someone deciding by email link may also be signed in to a different account; that account
    # is not who approved, so its identity and tenant must not be used.
    current_user = (await get_current_user_optional(request) or {}) if method == "console" else {}
    await tenant_connection_service.act_for(tenant_id)
    try:
        result = await approval_request_service.record_decision(
            request_id=request_id,
            decision=payload.decision,
            approver_email=approver_email,
            tenant_id=tenant_id,
            comments=payload.comments,
            expected_plan_hash=payload.expected_plan_hash,
        )
        result["decided_via"] = method
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    # An approval unlocks the existing execution gate, then hands the work to the queue so the
    # approver is not left waiting for Salesforce. They are told when it finishes.
    if result["status"] == "APPROVED":
        try:
            from app.services.approval_store import approval_store
            await run_blocking(approval_store.record_approval,
                issue_key=result["ticket_id"],
                reviewer_id=current_user.get("id") or approver_email,
                reviewer_email=approver_email,
                client_plan_hash=result["plan_hash"],
            )
            result["execution_unlocked"] = True
        except Exception as e:
            logger.warning(f"[Approvals] Decision recorded but execution gate not unlocked for {result['ticket_id']}: {e}")
            result["execution_unlocked"] = False
            result["warning"] = "Your decision was recorded, but the change was not started. Please open the ticket."
            return result

        try:
            from app.services.job_queue_service import job_queue_service
            queued = await job_queue_service.enqueue_ticket_resolution(
                result["ticket_id"],
                task_type="APPROVED_EXECUTION",
                priority="High",
                payload={
                    "approver_email": approver_email,
                    "requester_email": result.get("requested_by"),
                    "approval_request_id": result["request_id"],
                },
            )
            result["execution_task_id"] = queued.get("task_id")
            result["execution_started"] = True
        except Exception as e:
            logger.error(f"[Approvals] Could not start the approved change for {result['ticket_id']}: {e}", exc_info=True)
            result["execution_started"] = False
            result["warning"] = (
                "Your approval was recorded, but the change could not be started automatically. "
                "Please open the ticket."
            )
    return result


@router.post("/request", response_model=Dict[str, Any])
async def raise_approval_request(
    payload: Dict[str, Any] = Body(...),
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"])),
):
    """Raises an approval request for a ticket and notifies the resolved approvers."""
    issue_key = (payload.get("issue_key") or "").strip()
    plan_hash = (payload.get("plan_hash") or "").strip()
    title = (payload.get("title") or "").strip()
    if not issue_key or not plan_hash or not title:
        raise HTTPException(status_code=400, detail="issue_key, plan_hash and title are required.")
    try:
        return await approval_request_service.request_approval(
            issue_key=issue_key,
            plan_hash=plan_hash,
            title=title,
            tenant_id=tenant_id,
            jira_project_key=payload.get("jira_project_key"),
            requester_email=payload.get("requester_email"),
            action_summary=payload.get("action_summary"),
            risk_notes=payload.get("risk_notes") or [],
            required_level=int(payload.get("required_level") or 1),
        )
    except ApprovalRoutingError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
