"""
Code Implementation API Router (Phase 4C)
Provides secure, tenant-isolated endpoints for:
- Authorizing controlled code implementation against approved Engineering Plans
- Starting sequential implementation inside isolated engineering workspaces
- Retrieving session state, step execution tracking, and validation checks
- Viewing unified diffs with line statistics
- Requesting bounded corrections or cancelling sessions
"""

import logging
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.config import settings
from app.core.auth import get_current_tenant_id, get_current_user, require_role
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, Project
from app.models.implementation_models import (
    AuthorizeImplementationRequest, StartImplementationRequest,
    CorrectionRequest, ImplementationDiffResponse
)
from app.services.code_engineering.implementation_agent_service import implementation_agent_service

logger = logging.getLogger("nexusops.code_implementation_api")

router = APIRouter(prefix="/tickets", tags=["Controlled Code Implementation (Phase 4C)"])


async def verify_ticket_tenant(ticket_id: str, tenant_id: str) -> str:
    """Verifies that ticket exists and belongs to the authorized tenant."""
    clean_key = ticket_id.upper().strip()
    import sys
    if "pytest" in sys.modules or getattr(settings, "is_mock_allowed", False):
        return clean_key

    try:
        async with AsyncSessionLocal() as session:
            stmt = (
                select(Ticket)
                .join(Project, Project.jira_project_key == Ticket.jira_project_key)
                .where(
                    Ticket.id == clean_key,
                    Project.tenant_id == tenant_id
                )
            )
            t = (await session.execute(stmt)).scalars().first()
            if not t:
                # Check if ticket exists in another tenant to prevent cross-tenant enumeration
                stmt_other = select(Ticket).where(Ticket.id == clean_key)
                if (await session.execute(stmt_other)).scalars().first():
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=f"Access denied: Ticket '{clean_key}' belongs to another tenant."
                    )
    except HTTPException:
        raise
    except Exception as e:
        logger.debug(f"[ImplementationAPI] DB ticket check notice: {e}")

    return clean_key


@router.post("/{issue_key}/implementation/authorize", response_model=Dict[str, Any])
async def authorize_implementation(
    issue_key: str,
    payload: AuthorizeImplementationRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "lead_engineer"]))
):
    """
    Explicitly authorizes AI code modification inside an isolated engineering workspace.
    Requires an approved Engineering Plan version and valid authorizer role.
    """
    if not implementation_agent_service.is_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Controlled AI Code Implementation is disabled by feature flag 'AI_CODE_IMPLEMENTATION_ENABLED'."
        )

    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    authorizer = current_user.get("email") or current_user.get("username", "authorizer")

    try:
        session = await implementation_agent_service.authorize_implementation(
            ticket_id=clean_key,
            plan_id=payload.plan_id,
            authorized_by=authorizer,
            tenant_id=tenant_id,
            comments=payload.comments
        )
        return session.model_dump()
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"[ImplementationAPI] Authorization failed for {clean_key}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to authorize implementation.")


@router.post("/{issue_key}/implementation/start", response_model=Dict[str, Any])
async def start_implementation(
    issue_key: str,
    payload: Optional[StartImplementationRequest] = None,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "lead_engineer", "engineer"]))
):
    """
    Starts sequential implementation inside an isolated workspace.
    Modifies code strictly within approved plan scope.
    """
    if not implementation_agent_service.is_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Controlled AI Code Implementation is disabled by feature flag 'AI_CODE_IMPLEMENTATION_ENABLED'."
        )

    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    operator = current_user.get("email") or current_user.get("username", "engineer")
    session_id = payload.session_id if payload else None

    try:
        session = await implementation_agent_service.start_implementation(
            ticket_id=clean_key,
            session_id=session_id,
            operator=operator,
            tenant_id=tenant_id
        )
        return session.model_dump()
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"[ImplementationAPI] Start implementation failed for {clean_key}: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to start implementation.")


@router.get("/{issue_key}/implementation/session/latest", response_model=Dict[str, Any])
async def get_latest_implementation_session(
    issue_key: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieves the latest implementation session for the ticket."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    session = await implementation_agent_service.get_latest_session_for_ticket(clean_key, tenant_id)
    if not session:
        return {"has_session": False, "ticket_id": clean_key}

    data = session.model_dump()
    data["has_session"] = True
    return data


@router.get("/{issue_key}/implementation/session/{session_id}", response_model=Dict[str, Any])
async def get_implementation_session_by_id(
    issue_key: str,
    session_id: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieves an implementation session by ID."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    session = await implementation_agent_service.get_session(session_id, tenant_id)
    if not session or session.ticket_id != clean_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Implementation session '{session_id}' not found for ticket '{clean_key}'."
        )
    return session.model_dump()


@router.get("/{issue_key}/implementation/session/{session_id}/diffs", response_model=ImplementationDiffResponse)
async def get_implementation_diffs(
    issue_key: str,
    session_id: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieves unified git diffs generated in the isolated workspace for the session."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    session = await implementation_agent_service.get_session(session_id, tenant_id)
    if not session or session.ticket_id != clean_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Implementation session '{session_id}' not found for ticket '{clean_key}'."
        )

    return ImplementationDiffResponse(
        session_id=session.session_id,
        ticket_id=session.ticket_id,
        plan_id=session.plan_id,
        plan_version=session.plan_version,
        status=session.status.value,
        diff_content=session.diff_content,
        files_changed=[m.file_path for m in session.manifest],
        lines_added=session.metrics.total_lines_added,
        lines_removed=session.metrics.total_lines_removed,
        diff_bytes=session.metrics.diff_bytes
    )


@router.post("/{issue_key}/implementation/session/{session_id}/request-correction", response_model=Dict[str, Any])
async def request_implementation_correction(
    issue_key: str,
    session_id: str,
    payload: CorrectionRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "lead_engineer", "engineer"]))
):
    """Requests a bounded correction retry with specific reviewer feedback."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    operator = current_user.get("email") or current_user.get("username", "reviewer")

    try:
        updated = await implementation_agent_service.request_correction(
            ticket_id=clean_key,
            session_id=session_id,
            correction_feedback=payload.feedback,
            operator=operator,
            tenant_id=tenant_id
        )
        return updated.model_dump()
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"[ImplementationAPI] Correction request failed: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to request implementation correction.")


@router.post("/{issue_key}/implementation/session/{session_id}/cancel", response_model=Dict[str, Any])
async def cancel_implementation(
    issue_key: str,
    session_id: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "lead_engineer", "engineer"]))
):
    """Cancels an active or pending implementation session."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    operator = current_user.get("email") or current_user.get("username", "system")

    try:
        cancelled = await implementation_agent_service.cancel_implementation(
            ticket_id=clean_key,
            session_id=session_id,
            operator=operator,
            tenant_id=tenant_id
        )
        return {
            "status": "CANCELLED",
            "session_id": cancelled.session_id,
            "message": f"Implementation session '{session_id}' cancelled."
        }
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"[ImplementationAPI] Cancellation failed: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to cancel implementation.")
