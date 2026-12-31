"""
Profile Settings API Router
Provides endpoints to read and update the authenticated user's basic/general profile info,
display role authority matrix, and workspace notification/environment preferences.
"""

import logging
from typing import Dict, Any, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.auth import get_current_user, get_current_tenant_id
from app.db.session import AsyncSessionLocal
from app.models.db_models import UserProfileSetting, utc_now

logger = logging.getLogger("nexusops.profile_api")
router = APIRouter(prefix="/profile", tags=["Profile Settings"])


ROLE_CAPABILITIES = {
    "admin": {
        "label": "System Administrator",
        "description": "Full platform governance, connector management, L1-L3 execution, and approval authority.",
        "default_sf_profile": "System Administrator",
        "approval_tiers": ["L1", "L2", "L3"],
        "permissions": {
            "execute_l1_autonomous": True,
            "approve_l2_l3": True,
            "manage_connectors": True,
            "view_audit_logs": True,
            "manage_repositories": True,
        },
    },
    "approver": {
        "label": "Tier-2 / Release Approver",
        "description": "Authorized to review and approve Tier-2/Tier-3 Salesforce schema, access, and data load plans.",
        "default_sf_profile": "Security & Release Operations",
        "approval_tiers": ["L1", "L2", "L3"],
        "permissions": {
            "execute_l1_autonomous": True,
            "approve_l2_l3": True,
            "manage_connectors": True,
            "view_audit_logs": True,
            "manage_repositories": False,
        },
    },
    "operator": {
        "label": "L1 Support Specialist",
        "description": "Operational triage engineer authorized to run L1 diagnostics and stage L2/L3 approval requests.",
        "default_sf_profile": "Standard Support Engineer",
        "approval_tiers": ["L1"],
        "permissions": {
            "execute_l1_autonomous": True,
            "approve_l2_l3": False,
            "manage_connectors": False,
            "view_audit_logs": True,
            "manage_repositories": False,
        },
    },
    "viewer": {
        "label": "Read-Only Auditor",
        "description": "Read-only governance and compliance observer across ticket traces and benchmark telemetry.",
        "default_sf_profile": "Compliance Auditor (Read-Only)",
        "approval_tiers": [],
        "permissions": {
            "execute_l1_autonomous": False,
            "approve_l2_l3": False,
            "manage_connectors": False,
            "view_audit_logs": True,
            "manage_repositories": False,
        },
    },
}

DEFAULT_PREFERENCES = {
    "email_notifications": True,
    "sse_alerts": True,
    "default_env": "sandbox",
}


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    job_title: Optional[str] = Field(default=None, max_length=128)
    department: Optional[str] = Field(default=None, max_length=128)
    timezone: Optional[str] = Field(default=None, max_length=64)
    avatar_url: Optional[str] = Field(default=None, max_length=2048)
    salesforce_profile_name: Optional[str] = Field(default=None, max_length=128)
    preferences: Optional[Dict[str, Any]] = None


def _build_profile_response(rec: UserProfileSetting, role_override: Optional[str] = None) -> Dict[str, Any]:
    effective_role = (role_override or rec.role or "operator").lower()
    role_meta = ROLE_CAPABILITIES.get(effective_role, ROLE_CAPABILITIES["operator"])
    merged_prefs = dict(DEFAULT_PREFERENCES)
    if isinstance(rec.preferences, dict):
        merged_prefs.update(rec.preferences)

    return {
        "id": rec.id,
        "tenant_id": rec.tenant_id,
        "username": rec.username,
        "email": rec.email,
        "full_name": rec.full_name,
        "job_title": rec.job_title or role_meta["label"],
        "department": rec.department or "Cloud Operations & Support",
        "timezone": rec.timezone or "UTC",
        "avatar_url": rec.avatar_url,
        "role": effective_role,
        "role_label": role_meta["label"],
        "role_description": role_meta["description"],
        "salesforce_profile_name": rec.salesforce_profile_name or role_meta["default_sf_profile"],
        "approval_tiers": role_meta["approval_tiers"],
        "permissions": role_meta["permissions"],
        "preferences": merged_prefs,
        "updated_at": rec.updated_at.isoformat() if rec.updated_at else None,
    }


async def _get_or_create_profile(session, current_user: Dict[str, Any], tenant_id: str) -> UserProfileSetting:
    user_id = current_user.get("id") or "usr_admin_01"
    role = (current_user.get("role") or "operator").lower()
    role_meta = ROLE_CAPABILITIES.get(role, ROLE_CAPABILITIES["operator"])

    stmt = select(UserProfileSetting).where(UserProfileSetting.id == user_id)
    res = await session.execute(stmt)
    rec = res.scalar_one_or_none()
    if rec:
        return rec

    username = current_user.get("username") or "admin_user"
    default_full_name = " ".join(part.capitalize() for part in username.replace("_", " ").split()) or "Alex Chen"
    rec = UserProfileSetting(
        id=user_id,
        tenant_id=tenant_id,
        username=username,
        email=current_user.get("email") or f"{username}@company.com",
        full_name=default_full_name,
        job_title=role_meta["label"],
        department="Cloud Operations & Support",
        timezone="UTC",
        role=role,
        salesforce_profile_name=role_meta["default_sf_profile"],
        preferences=dict(DEFAULT_PREFERENCES),
    )
    session.add(rec)
    try:
        await session.commit()
    except IntegrityError:
        # A page asks for the profile more than once at the same time; another request created it first.
        await session.rollback()
        return (await session.execute(stmt)).scalar_one()
    await session.refresh(rec)
    return rec


@router.get("/me", response_model=Dict[str, Any])
async def get_my_profile(
    current_user: Dict[str, Any] = Depends(get_current_user),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Returns the authenticated user's profile, role capabilities, and workspace preferences."""
    async with AsyncSessionLocal() as session:
        rec = await _get_or_create_profile(session, current_user, tenant_id)
        return _build_profile_response(rec, role_override=current_user.get("role"))


@router.patch("/me", response_model=Dict[str, Any])
async def update_my_profile(
    payload: ProfileUpdateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Updates editable basic/general profile fields and preferences (role/tenant remain server-enforced)."""
    async with AsyncSessionLocal() as session:
        rec = await _get_or_create_profile(session, current_user, tenant_id)

        if payload.full_name is not None:
            cleaned = payload.full_name.strip()
            if not cleaned:
                raise HTTPException(status_code=400, detail="Full name cannot be blank.")
            rec.full_name = cleaned
        if payload.job_title is not None:
            rec.job_title = payload.job_title.strip() or None
        if payload.department is not None:
            rec.department = payload.department.strip() or None
        if payload.timezone is not None:
            rec.timezone = payload.timezone.strip() or "UTC"
        if payload.avatar_url is not None:
            rec.avatar_url = payload.avatar_url.strip() or None
        if payload.salesforce_profile_name is not None:
            rec.salesforce_profile_name = payload.salesforce_profile_name.strip() or None
        if payload.preferences is not None:
            merged = dict(DEFAULT_PREFERENCES)
            if isinstance(rec.preferences, dict):
                merged.update(rec.preferences)
            for k in ("email_notifications", "sse_alerts", "default_env"):
                if k in payload.preferences:
                    if k == "default_env" and str(payload.preferences[k]).lower() not in ("sandbox", "production"):
                        continue
                    merged[k] = payload.preferences[k]
            rec.preferences = merged

        rec.updated_at = utc_now()
        await session.commit()
        await session.refresh(rec)
        return _build_profile_response(rec, role_override=current_user.get("role"))
