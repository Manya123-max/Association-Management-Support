"""Companies on the platform. Only administrators of the first company, who run the platform, may use this."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.auth import require_role
from app.core.tenant_context import DEFAULT_TENANT
from app.services.company_service import CompanyError, company_service
from app.services.identity.password import WeakPasswordError
from app.services.identity.user_service import RegistrationError

router = APIRouter(prefix="/companies", tags=["Companies"])


async def require_platform_admin(current_user: Dict[str, Any] = Depends(require_role(["admin"]))) -> Dict[str, Any]:
    if current_user.get("tenant_id") != DEFAULT_TENANT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only platform administrators can do this.")
    return current_user


class CreateCompanyRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    admin_email: str
    admin_name: Optional[str] = Field(default=None, max_length=255)
    admin_password: str = Field(..., description="Starting password; it must be changed at first sign-in")


@router.get("", response_model=List[Dict[str, Any]])
async def list_companies(_admin: Dict[str, Any] = Depends(require_platform_admin)):
    return await company_service.list_companies()


@router.post("", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
async def create_company(payload: CreateCompanyRequest, admin: Dict[str, Any] = Depends(require_platform_admin)):
    try:
        return await company_service.create(
            payload.name,
            admin_email=payload.admin_email,
            admin_password=payload.admin_password,
            admin_name=payload.admin_name,
            invited_by=admin.get("id"),
        )
    except (CompanyError, RegistrationError, WeakPasswordError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.patch("/{tenant_id}/active", response_model=Dict[str, Any])
async def set_company_active(
    tenant_id: str,
    payload: Dict[str, Any] = Body(...),
    _admin: Dict[str, Any] = Depends(require_platform_admin),
):
    try:
        return await company_service.set_active(tenant_id, bool(payload.get("is_active", True)))
    except CompanyError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
