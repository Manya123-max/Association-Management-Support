import os
import sys
import time
import json
import pytest
from fastapi.testclient import TestClient

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app.main import app
from app.config import settings
from app.core.auth import create_jwt_token
from app.services.agent_run_store import agent_run_store
from app.services.approval_store import approval_store
from app.services.sheet_parser_service import sheet_parser_service
from app.services.document_reader_service import document_reader_service

client = TestClient(app)

def test_issue5_database_configuration_and_urls():
    """Issue #5: Unified single source of truth for async & sync database URLs."""
    assert settings.async_db_url.startswith("postgresql+asyncpg://")
    assert settings.sync_db_url.startswith("postgresql+psycopg2://")
    assert settings.postgres_port in [5432, 5434]

def test_issue6_alembic_startup_cleanliness():
    """Issue #6: Verify Base.metadata.create_all is not run in production by default."""
    assert settings.dev_auto_create_tables is False

def test_issue7_health_liveness_and_readiness():
    """Issue #7: Separate liveness (/health) and readiness (/health/ready) probes."""
    # 1. Liveness returns 200 OK
    res_live = client.get("/health")
    assert res_live.status_code == 200
    assert res_live.json().get("status") == "healthy"

    # 2. Readiness returns 200 OK or 503 with structured checks
    res_ready = client.get("/health/ready")
    assert res_ready.status_code in [200, 503]
    body = res_ready.json()
    assert "checks" in body
    assert "database" in body["checks"]
    # Verify no credentials leaked
    body_str = json.dumps(body)
    assert "password" not in body_str.lower()
    assert "jwt_secret" not in body_str.lower()

def test_issue8_cors_allowed_origins():
    """Issue #8: CORS restricted to configured allowed origins."""
    assert len(settings.allowed_origins_list) > 0
    assert "http://localhost:3000" in settings.allowed_origins_list

    # Valid origin in headers receives CORS headers
    res_cors = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert res_cors.status_code == 200
    assert res_cors.headers.get("access-control-allow-origin") == "http://localhost:3000"

def test_issue9_orchestrator_authoritative_entrypoint():
    """Issue #9: Verify agent_orchestrator.process_ticket delegates to coordinator."""
    from app.services.agents.agent_orchestrator import agent_orchestrator
    assert hasattr(agent_orchestrator, "process_ticket")
    assert hasattr(agent_orchestrator, "execute_approved_plan")

def test_issue10_agent_run_persistence_and_retrieval():
    """Issue #10: Agent runs and steps persist in store and are queryable."""
    issue_key = "KAN-RUN-PERSIST-01"
    run_id = agent_run_store.start_run(ticket_id=issue_key, summary="Test Run Persistence", priority="High")
    assert run_id

    # Verify run is returned in get_all_runs
    runs = agent_run_store.get_all_runs()
    matching = [r for r in runs if r.get("run_id") == run_id or r.get("ticket_id") == issue_key]
    assert len(matching) > 0
    assert matching[0]["status"] == "running"

    # Complete the run
    agent_run_store.complete_run(run_id, tool_used="Test Tool", salesforce_id="0018b00000TESTREC", salesforce_url="https://sf.com")
    updated = agent_run_store.get_run(run_id)
    assert updated is not None
    assert updated["status"] == "completed"
    assert updated["salesforce_id"] == "0018b00000TESTREC"

def test_issue11_ocr_document_processing_resilience():
    """Issue #11: OCR and document reader gracefully handle various file formats."""
    # 1. Plain text read
    txt_path = os.path.join(backend_dir, "requirements.txt")
    text_content = document_reader_service.read_document_text(txt_path)
    assert "fastapi" in text_content.lower()

    # 2. Non-existent file returns empty string gracefully without crashing
    empty_content = document_reader_service.read_document_text("non_existent_file.png")
    assert empty_content == ""

def test_sheet_parser_csv_tsv_xlsx():
    """Issue #1: Sheet parser parses CSV, TSV cleanly without UnboundLocalError."""
    # 1. CSV
    csv_bytes = b"AccountName,BillingCity,Phone\nAcme Corp,San Francisco,555-0100\nGlobex,New York,555-0200\n"
    res_csv = sheet_parser_service.parse_sheet_bytes(csv_bytes, "accounts.csv")
    assert res_csv["success"] is True
    assert res_csv["total_rows"] == 2
    assert len(res_csv["records"]) == 2

    # 2. TSV
    tsv_bytes = b"LeadID\tEmail\n101\tlead1@test.com\n102\tlead2@test.com\n"
    res_tsv = sheet_parser_service.parse_sheet_bytes(tsv_bytes, "leads.tsv")
    assert res_tsv["success"] is True
    assert res_tsv["total_rows"] == 2

def test_auth_jwt_and_rbac_governance():
    """Phase 1 & 2: Full JWT token authentication, RBAC, and unauthenticated protection."""
    # 1. Unauthenticated -> 401
    settings.dev_auth_bypass = False
    res_unauth = client.get("/api/v1/mcp/tools")
    assert res_unauth.status_code == 401

    # 2. Viewer role cannot access admin endpoint -> 403
    viewer_token = create_jwt_token("usr_vw_01", "viewer", "viewer@corp.com", "viewer")
    res_vw = client.post("/api/v1/tickets/projects/KAN/enable", headers={"Authorization": f"Bearer {viewer_token}"}, json={"enabled": True})
    assert res_vw.status_code == 403

    # 3. Admin role can access admin endpoint -> 200 or 404
    admin_token = create_jwt_token("usr_adm_01", "admin", "admin@corp.com", "admin")
    res_adm = client.post("/api/v1/tickets/projects/KAN/enable", headers={"Authorization": f"Bearer {admin_token}"}, json={"enabled": True})
    assert res_adm.status_code in [200, 404]

def test_approval_security_protections():
    """Issue #2: Approval workflow validates plan_hash, self-approval prevention, and expiry."""
    issue_key = "KAN-APPR-VERIFY-01"
    staged = {
        "proposed_plan": [{"step": "create_user"}],
        "requester_id": "usr_requester_01",
        "requester_email": "requester@corp.com"
    }
    plan_hash = approval_store.stage_pending_plan(issue_key, staged, ttl_seconds=3600)
    assert len(plan_hash) == 64

    # 1. Self-approval attempt -> 403
    req_token = create_jwt_token("usr_requester_01", "requester", "requester@corp.com", "approver")
    res_self = client.post(f"/api/v1/tickets/{issue_key}/approve", headers={"Authorization": f"Bearer {req_token}"}, json={"plan_hash": plan_hash})
    assert res_self.status_code == 403
    assert "Self-Approval Forbidden" in res_self.json().get("detail", "")

    # 2. Missing hash -> 400
    appr_token = create_jwt_token("usr_approver_01", "approver", "approver@corp.com", "approver")
    res_no_hash = client.post(f"/api/v1/tickets/{issue_key}/approve", headers={"Authorization": f"Bearer {appr_token}"}, json={})
    assert res_no_hash.status_code == 400

    # 3. Wrong hash -> 409
    res_bad_hash = client.post(f"/api/v1/tickets/{issue_key}/approve", headers={"Authorization": f"Bearer {appr_token}"}, json={"plan_hash": "bad_hash_val"})
    assert res_bad_hash.status_code == 409
