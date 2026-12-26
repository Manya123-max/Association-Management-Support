"""
Engineering Plans API Router (Phase 4B)
Provides secure, tenant-isolated endpoints for:
- Generating AI Engineering Plans
- Retrieving latest plans & version history
- Validating plan quality & source grounding
- Requesting human revisions with specific feedback
- Human approval / rejection of the engineering approach (no code modification)
"""

import logging
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from pydantic import BaseModel, Field

from app.config import settings
from app.core.auth import get_current_tenant_id, get_current_user, require_role
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, Project
from app.models.engineering_plan_models import EngineeringPlan, PlanStatus
from app.services.code_engineering.engineering_planner_service import engineering_planner_service
from app.services.code_engineering.engineering_plan_validator import engineering_plan_validator
from sqlalchemy import select

logger = logging.getLogger("engineering_plans_api")

router = APIRouter(prefix="/tickets", tags=["Engineering Plans (Phase 4B)"])


class GeneratePlanRequest(BaseModel):
    revision_comments: Optional[str] = Field(default=None, description="Optional reviewer feedback if regenerating")
    parent_plan_id: Optional[str] = Field(default=None, description="Parent plan ID if revising")


class ApprovePlanRequest(BaseModel):
    comments: Optional[str] = Field(default=None, description="Approval notes")


class RejectPlanRequest(BaseModel):
    comments: Optional[str] = Field(default=None, description="Rejection rationale")


class RevisionRequest(BaseModel):
    comments: str = Field(..., min_length=5, description="Specific feedback and changes requested")


async def verify_ticket_tenant(ticket_id: str, tenant_id: str) -> str:
    """Verifies that ticket exists and belongs to the authorized tenant."""
    clean_key = ticket_id.upper().strip()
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
    return clean_key


@router.post("/{issue_key}/engineering-plan", response_model=Dict[str, Any])
async def generate_engineering_plan(
    issue_key: str,
    payload: Optional[GeneratePlanRequest] = None,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Generates a structured, technically detailed AI Engineering Plan for an authorized ticket.
    Planning only: strictly does not modify code, create commits, or execute commands.
    """
    if not engineering_planner_service.is_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="AI Engineering Planner is currently disabled by feature flag 'AI_ENGINEERING_PLANNER_ENABLED'."
        )

    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    rev_comments = payload.revision_comments if payload else None
    parent_id = payload.parent_plan_id if payload else None

    try:
        plan = await engineering_planner_service.generate_plan(
            ticket_id=clean_key,
            tenant_id=tenant_id,
            revision_comments=rev_comments,
            parent_plan_id=parent_id,
            created_by=current_user.get("email") or current_user.get("username", "system")
        )
        return plan.model_dump()
    except Exception as e:
        logger.error(f"[EngineeringPlanAPI] Plan generation failed for {clean_key}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Engineering plan generation failed."
        )


@router.get("/{issue_key}/engineering-plan", response_model=Dict[str, Any])
async def get_latest_engineering_plan(
    issue_key: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieves the latest engineering plan for an authorized ticket."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    plan = await engineering_planner_service.get_latest_plan_for_ticket(clean_key, tenant_id)
    if not plan:
        return {"has_plan": False, "ticket_id": clean_key}

    plan_dict = plan.model_dump()
    plan_dict["has_plan"] = True
    return plan_dict


@router.get("/{issue_key}/engineering-plan/versions", response_model=List[Dict[str, Any]])
async def list_engineering_plan_versions(
    issue_key: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Lists metadata for all historical versions of engineering plans for this ticket."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    return await engineering_planner_service.list_plan_versions(clean_key, tenant_id)


@router.get("/{issue_key}/engineering-plan/{plan_id}", response_model=Dict[str, Any])
async def get_engineering_plan_by_id(
    issue_key: str,
    plan_id: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieves a specific engineering plan version by plan ID."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    plan = await engineering_planner_service.get_plan(plan_id, tenant_id)
    if not plan or plan.metadata.ticket_id != clean_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Engineering plan '{plan_id}' not found for ticket '{clean_key}'."
        )
    return plan.model_dump()


@router.post("/{issue_key}/engineering-plan/{plan_id}/validate", response_model=Dict[str, Any])
async def validate_engineering_plan(
    issue_key: str,
    plan_id: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Re-runs deterministic quality validation on an engineering plan."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    plan = await engineering_planner_service.get_plan(plan_id, tenant_id)
    if not plan or plan.metadata.ticket_id != clean_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Engineering plan '{plan_id}' not found for ticket '{clean_key}'."
        )

    report = engineering_plan_validator.validate_plan(plan)
    return report.model_dump()


@router.post("/{issue_key}/engineering-plan/{plan_id}/request-revision", response_model=Dict[str, Any])
async def request_plan_revision(
    issue_key: str,
    plan_id: str,
    payload: RevisionRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "lead_engineer", "engineer"]))
):
    """
    Submits reviewer comments requesting a revised plan.
    Marks the current plan as REVISION_REQUESTED and generates a new plan version.
    """
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    reviewer_id = current_user.get("user_id") or current_user.get("username", "reviewer")
    reviewer_email = current_user.get("email") or current_user.get("username", "reviewer@ams.internal")

    try:
        new_plan = await engineering_planner_service.request_revision(
            plan_id=plan_id,
            tenant_id=tenant_id,
            reviewer_id=reviewer_id,
            reviewer_email=reviewer_email,
            comments=payload.comments
        )
        return new_plan.model_dump()
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as ex:
        logger.error(f"[EngineeringPlanAPI] Request revision failed: {ex}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to request engineering plan revision.")


@router.post("/{issue_key}/engineering-plan/{plan_id}/approve", response_model=Dict[str, Any])
async def approve_engineering_plan(
    issue_key: str,
    plan_id: str,
    payload: Optional[ApprovePlanRequest] = None,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "lead_engineer"]))
):
    """
    Approves the technical engineering approach in the plan.
    IMPORTANT: Approving the plan approves the architectural approach ONLY.
    It strictly does NOT authorize code modification, execution, git commits, or PR creation.
    """
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    reviewer_id = current_user.get("user_id") or current_user.get("username", "approver")
    reviewer_email = current_user.get("email") or current_user.get("username", "approver@ams.internal")
    comments = payload.comments if payload else "Approved engineering approach."

    try:
        approved_plan = await engineering_planner_service.approve_plan(
            plan_id=plan_id,
            tenant_id=tenant_id,
            reviewer_id=reviewer_id,
            reviewer_email=reviewer_email,
            comments=comments
        )
        return {
            "status": "APPROVED",
            "plan_id": plan_id,
            "ticket_id": clean_key,
            "version": approved_plan.metadata.plan_version,
            "plan_hash": approved_plan.metadata.plan_hash,
            "message": "Engineering plan approved. Plan approach is now frozen and immutable. "
                       "NOTE: This approval does not modify code or execute repository changes."
        }
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as ex:
        logger.error(f"[EngineeringPlanAPI] Plan approval failed: {ex}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to approve engineering plan.")


@router.post("/{issue_key}/engineering-plan/{plan_id}/reject", response_model=Dict[str, Any])
async def reject_engineering_plan(
    issue_key: str,
    plan_id: str,
    payload: Optional[RejectPlanRequest] = None,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "approver", "lead_engineer"]))
):
    """Rejects an engineering plan."""
    clean_key = await verify_ticket_tenant(issue_key, tenant_id)
    reviewer_id = current_user.get("user_id") or current_user.get("username", "approver")
    reviewer_email = current_user.get("email") or current_user.get("username", "approver@ams.internal")
    comments = payload.comments if payload else "Rejected by human reviewer."

    try:
        rejected_plan = await engineering_planner_service.reject_plan(
            plan_id=plan_id,
            tenant_id=tenant_id,
            reviewer_id=reviewer_id,
            reviewer_email=reviewer_email,
            comments=comments
        )
        return {
            "status": "REJECTED",
            "plan_id": plan_id,
            "ticket_id": clean_key,
            "version": rejected_plan.metadata.plan_version,
            "message": "Engineering plan rejected."
        }
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as ex:
        logger.error(f"[EngineeringPlanAPI] Plan rejection failed: {ex}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to reject engineering plan.")
