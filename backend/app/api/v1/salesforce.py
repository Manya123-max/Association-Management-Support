import asyncio
import time
from fastapi import APIRouter, HTTPException, Query, Body, Depends
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field
from app.core.auth import get_current_user, require_role, get_current_tenant_id
from app.services.approval_store import approval_store
from app.services.salesforce_service import salesforce_service
from app.services.policy import set_execution_context, PolicyViolationError, PolicyApprovalRequiredError

router = APIRouter(prefix="/salesforce", tags=["Salesforce Integration"], dependencies=[Depends(get_current_user)])

@router.get("/status")
async def get_salesforce_status():
    """
    Check current Salesforce connection status and org details.
    """
    health = await asyncio.to_thread(salesforce_service.test_connection)
    return health

@router.post("/test-connection")
async def test_salesforce_connection(current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))):
    """
    Attempt to connect/reconnect to Salesforce REST API.
    """
    connected = await asyncio.to_thread(salesforce_service.connect)
    health = await asyncio.to_thread(salesforce_service.test_connection)
    return {
        "success": connected,
        "health": health
    }

@router.get("/debug-logs")
async def list_salesforce_debug_logs(
    project_key: str = Query(default="KAN", description="Associated Jira Project Key"),
    operation: Optional[str] = Query(default=None, description="Optional filter by Apex class or trigger name"),
    user_name: Optional[str] = Query(default=None, description="Optional filter by executing user name"),
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """
    Read-only listing of available Salesforce Apex debug logs for an authorized tenant/project.
    """
    from app.services.code_engineering import salesforce_debug_log_service
    logs = await salesforce_debug_log_service.list_debug_logs(
        tenant_id=tenant_id,
        jira_project_key=project_key,
        operation_keyword=operation,
        user_name=user_name
    )
    return [log.model_dump() for log in logs]

class HealthcareDemoVisitRequest(BaseModel):
    doctor_name: str = Field(..., description="Doctor / HCP Name e.g. Dr. Priya Raman")
    location: str = Field(..., description="Practice Location / Clinic")
    drug_product: str = Field(..., description="Therapeutic Drug Product e.g. Veltorza")
    number_of_visits: int = Field(default=1, description="Number of scheduled visits")
    visit_date: Optional[str] = Field(default=None, description="Visit date ISO string e.g. 2026-07-01")
    notes: Optional[str] = Field(default=None, description="Call cycle / visit plan notes")
    ticket_id: Optional[str] = Field(default=None, description="Approved Jira ticket ID")
    plan_hash: Optional[str] = Field(default=None, description="Approved plan SHA-256 hash")


class CreateRecordRequest(BaseModel):
    object_name: str = Field(..., description="Target Salesforce Object API name (e.g. Cycle_Plan_Target__c, Cycle_Plan__c, Cycle__c, Account, Lead)")
    record_data: Dict[str, Any] = Field(..., description="Field API name to value mapping to insert into the target Salesforce object")
    ticket_id: Optional[str] = Field(default=None, description="Approved Jira ticket ID")
    plan_hash: Optional[str] = Field(default=None, description="Approved plan SHA-256 hash")


def _require_stored_approval(ticket_id: Optional[str], plan_hash: Optional[str]) -> tuple[str, str]:
    """Verify an active, unused, non-expired stored approval exists rather than trusting the caller."""
    clean_ticket = (ticket_id or "").upper().strip()
    clean_hash = (plan_hash or "").strip()
    if not clean_ticket or not clean_hash:
        raise HTTPException(
            status_code=403,
            detail="Approval Required: A stored approval (ticket_id and plan_hash) is required for this operation.",
        )

    appr = approval_store.get_approval(clean_ticket, clean_hash)
    if (
        not appr
        or appr.get("status") != "APPROVED"
        or appr.get("used")
        or float(appr.get("expires_at") or 0) <= time.time()
    ):
        raise HTTPException(
            status_code=403,
            detail=f"Approval Required: No valid active approval found for '{clean_ticket}'.",
        )

    stored_approver = str(appr.get("reviewer_email") or "").strip()
    if not stored_approver:
        raise HTTPException(
            status_code=403,
            detail="Approval Required: Stored approval is missing a verified approver identity.",
        )
    return clean_ticket, stored_approver


@router.post("/records")
async def create_salesforce_record(
    request: CreateRecordRequest,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """
    Create a record directly in any targeted Salesforce standard or custom object.
    Requires a stored approval from approval_store; never treats the caller as approver.
    """
    clean_ticket, stored_approver = _require_stored_approval(request.ticket_id, request.plan_hash)
    set_execution_context(actor="coordinator", env=salesforce_service.get_policy_environment(), approver=stored_approver)
    try:
        result = await asyncio.to_thread(salesforce_service.create_generic_record, request.object_name, request.record_data)
        approval_store.mark_execution_result(clean_ticket, verified=bool(result.get("success")), exec_result=result)
        return result
    except PolicyViolationError as pve:
        raise HTTPException(status_code=403, detail=f"Policy Blocked: {pve.reason}")
    except PolicyApprovalRequiredError as pare:
        raise HTTPException(status_code=403, detail=f"Approval Required (Tier {pare.tier}): {pare.reason}")

@router.post("/create-visit")
async def create_healthcare_demo_visit(
    request: HealthcareDemoVisitRequest,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """
    Create a Healthcare Product Demo Visit record directly in targeted Salesforce objects.
    Requires a stored approval from approval_store; never treats the caller as approver.
    """
    clean_ticket, stored_approver = _require_stored_approval(request.ticket_id, request.plan_hash)
    set_execution_context(actor="coordinator", env=salesforce_service.get_policy_environment(), approver=stored_approver)
    try:
        result = await asyncio.to_thread(
            salesforce_service.create_drug_demo_visit_record,
            doctor_name=request.doctor_name,
            location=request.location,
            drug_product=request.drug_product,
            number_of_visits=request.number_of_visits,
            visit_date=request.visit_date,
            notes=request.notes
        )
        approval_store.mark_execution_result(clean_ticket, verified=bool(result.get("success")), exec_result=result)
        return result
    except PolicyViolationError as pve:
        raise HTTPException(status_code=403, detail=f"Policy Blocked: {pve.reason}")
    except PolicyApprovalRequiredError as pare:
        raise HTTPException(status_code=403, detail=f"Approval Required (Tier {pare.tier}): {pare.reason}")
