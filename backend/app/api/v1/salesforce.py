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

@router.post("/create-visit")
async def create_healthcare_demo_visit(
    doctor_name: str = Body(..., embed=True),
    location: str = Body(..., embed=True),
    drug_product: str = Body(..., embed=True),
    number_of_visits: int = Body(1, embed=True),
    visit_date: Optional[str] = Body(None, embed=True),
    notes: Optional[str] = Body(None, embed=True)
):
    """
    Test creation of a Healthcare Product Demo Visit record in Salesforce Case Object.
    """
    result = salesforce_service.create_drug_demo_visit_record(
        doctor_name=doctor_name,
        location=location,
        drug_product=drug_product,
        number_of_visits=number_of_visits,
        visit_date=visit_date,
        notes=notes
    )
    return result

@router.post("/open-url")
async def open_url_in_browser(payload: Dict[str, Any] = Body(...)):
    """
    Launches browser (Microsoft Edge or Chrome) on Windows with the provided URL.
    Ensures Salesforce, Jira, and local web app links open directly in the user's preferred browser.
    """
    import os
    import subprocess
    url = payload.get("url")
    if not url:
        raise HTTPException(status_code=400, detail="URL is required")

    preferred = payload.get("browser", "edge").lower()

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
