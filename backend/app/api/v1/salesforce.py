import asyncio
from fastapi import APIRouter, HTTPException, Query, Body, Depends
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field
from app.core.auth import get_current_user, require_role, get_current_tenant_id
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

class CreateRecordRequest(BaseModel):
    object_name: str = Field(..., description="Target Salesforce Object API name (e.g. Cycle_Plan_Target__c, Cycle_Plan__c, Cycle__c, Account, Lead)")
    record_data: Dict[str, Any] = Field(..., description="Field API name to value mapping to insert into the target Salesforce object")

@router.post("/records")
async def create_salesforce_record(
    request: CreateRecordRequest,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """
    Create a record directly in any targeted Salesforce standard or custom object.
    Enforces mandatory policy engine check under caller execution context.
    """
    actor = current_user.get("role") or "operator"
    caller_email = current_user.get("email") or "operator@company.com"
    set_execution_context(actor=actor, env="sandbox", approver=caller_email)
    try:
        result = await asyncio.to_thread(salesforce_service.create_generic_record, request.object_name, request.record_data)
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
    Enforces mandatory policy engine check under caller execution context.
    """
    actor = current_user.get("role") or "operator"
    caller_email = current_user.get("email") or "operator@company.com"
    set_execution_context(actor=actor, env="sandbox", approver=caller_email)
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
        return result
    except PolicyViolationError as pve:
        raise HTTPException(status_code=403, detail=f"Policy Blocked: {pve.reason}")
    except PolicyApprovalRequiredError as pare:
        raise HTTPException(status_code=403, detail=f"Approval Required (Tier {pare.tier}): {pare.reason}")
