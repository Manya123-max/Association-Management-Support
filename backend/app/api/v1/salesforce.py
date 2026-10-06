from fastapi import APIRouter, HTTPException, Query, Body
from typing import Optional, Dict, Any
from app.services.salesforce_service import salesforce_service

router = APIRouter(prefix="/salesforce", tags=["Salesforce Integration"])

@router.get("/status")
async def get_salesforce_status():
    """
    Check current Salesforce connection status and org details.
    """
    health = salesforce_service.test_connection()
    return health

@router.post("/test-connection")
async def test_salesforce_connection():
    """
    Attempt to connect/reconnect to Salesforce REST API.
    """
    connected = salesforce_service.connect()
    health = salesforce_service.test_connection()
    return {
        "success": connected,
        "health": health
    }

from pydantic import BaseModel, Field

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
async def create_salesforce_record(request: CreateRecordRequest):
    """
    Create a record directly in any targeted Salesforce standard or custom object (e.g. Cycle_Plan_Target__c, Cycle_Plan__c, Account, Lead).
    """
    result = salesforce_service.create_generic_record(request.object_name, request.record_data)
    return result

@router.post("/create-visit")
async def create_healthcare_demo_visit(request: HealthcareDemoVisitRequest):
    """
    Create a Healthcare Product Demo Visit record directly in targeted Salesforce objects (Cycle_Plan_Target__c / Case).
    """
    result = salesforce_service.create_drug_demo_visit_record(
        doctor_name=request.doctor_name,
        location=request.location,
        drug_product=request.drug_product,
        number_of_visits=request.number_of_visits,
        visit_date=request.visit_date,
        notes=request.notes
    )
    return result

class OpenUrlRequest(BaseModel):
    url: str = Field(default="http://localhost:3001", description="Target web URL to launch in browser e.g. Jira, Salesforce, or local app")
    browser: Optional[str] = Field(default="edge", description="Preferred browser: 'edge' or 'chrome'")

@router.post("/open-url")
async def open_url_in_browser(request: OpenUrlRequest):
    """
    Launches browser (Microsoft Edge or Chrome) on Windows with the provided URL.
    Ensures Salesforce, Jira, and local web app links open directly in the user's preferred browser.
    """
    import os
    import subprocess
    url = request.url
    if not url:
        raise HTTPException(status_code=400, detail="URL is required")

    preferred = (request.browser or "edge").lower()

    edge_path = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    chrome_candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    chrome_path = next((c for c in chrome_candidates if os.path.exists(c)), None)

    try:
        if preferred == "edge" and os.path.exists(edge_path):
            subprocess.Popen([edge_path, url])
            return {"success": True, "browser": "edge", "url": url}
        elif chrome_path:
            subprocess.Popen([chrome_path, url])
            return {"success": True, "browser": "chrome", "url": url}
        elif os.path.exists(edge_path):
            subprocess.Popen([edge_path, url])
            return {"success": True, "browser": "edge", "url": url}
        else:
            subprocess.Popen(f'start msedge "{url}"', shell=True)
            return {"success": True, "browser": "edge", "url": url}
    except Exception as e:
        return {"success": False, "error": str(e)}
