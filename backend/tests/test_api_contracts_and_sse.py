import json
import pytest
from unittest.mock import MagicMock
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings
from app.core.auth import create_jwt_token
from app.api.v1.events import sse_event_stream, broadcast_event

client = TestClient(app)

ADMIN_HEADERS = {"X-API-Key": "nexus_admin_key_2026"}
APPROVER_HEADERS = {"X-API-Key": "nexus_approver_key_2026"}
OPERATOR_HEADERS = {"X-API-Key": "nexus_operator_key_2026"}
VIEWER_HEADERS = {"X-API-Key": "nexus_viewer_key_2026"}


# ==============================================================================
# 1. SSE STREAMING AUTHENTICATION & LIFECYCLE
# ==============================================================================

def test_sse_stream_unauthenticated_returns_401():
    """SSE endpoint must reject unauthenticated requests with HTTP 401."""
    res = client.get("/api/v1/events/stream")
    assert res.status_code == 401, f"Expected 401 for unauthenticated SSE, got {res.status_code}"


def test_sse_stream_token_in_query_param_rejected():
    """Security check: access tokens in URL query string must NOT authenticate SSE stream."""
    valid_token = create_jwt_token("usr_admin_01", "admin_user", "admin@company.com", "admin")
    res = client.get(f"/api/v1/events/stream?token={valid_token}")
    assert res.status_code == 401, "Token in query parameter must be rejected"


def test_sse_stream_invalid_token_rejected():
    """Invalid Bearer token rejected with 401."""
    res = client.get("/api/v1/events/stream", headers={"Authorization": "Bearer invalid.jwt.token"})
    assert res.status_code == 401


@pytest.mark.anyio
async def test_sse_stream_generator_authenticated():
    """Directly test sse_event_stream generator with authenticated user context."""
    mock_request = MagicMock()
    mock_user = {"id": "usr_admin_01", "username": "admin_user", "role": "admin"}
    
    resp = await sse_event_stream(mock_request, current_user=mock_user)
    assert resp.media_type == "text/event-stream"
    assert resp.headers["Cache-Control"] == "no-cache"
    assert resp.headers["Connection"] == "keep-alive"
    
    # Retrieve first event
    gen = resp.body_iterator
    first_chunk = await gen.__anext__()
    assert first_chunk.startswith("data:")
    payload = json.loads(first_chunk.replace("data:", "").strip())
    assert payload.get("type") == "connection_established"
    assert payload.get("status") == "connected"
    assert payload.get("user") == "admin_user"
    
    await gen.aclose()


@pytest.mark.anyio
async def test_sse_stream_broadcast_delivery():
    """Verify broadcast_event pushes data into connected subscriber queues."""
    mock_request = MagicMock()
    mock_user = {"id": "usr_admin_01", "username": "admin_user", "role": "admin"}
    
    resp = await sse_event_stream(mock_request, current_user=mock_user)
    gen = resp.body_iterator
    
    # Consume initial connection event
    await gen.__anext__()
    
    # Broadcast an event
    broadcast_event("ticket_updated", {"id": "KAN-1", "status": "In Progress"})
    
    # Next event from stream should be the broadcast payload
    event_chunk = await gen.__anext__()
    assert event_chunk.startswith("data:")
    payload = json.loads(event_chunk.replace("data:", "").strip())
    assert payload.get("type") == "ticket_updated"
    assert payload.get("data", {}).get("id") == "KAN-1"
    
    await gen.aclose()


# ==============================================================================
# 2. TICKET FILTERING, SEARCH, AND PAGINATION
# ==============================================================================

def test_ticket_list_authenticated_baseline():
    """Baseline: list_tickets returns valid schema with total, count, and tickets array."""
    res = client.get("/api/v1/tickets", headers=ADMIN_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert "tickets" in data
    assert "count" in data
    assert "total" in data
    assert isinstance(data["tickets"], list)


def test_ticket_list_status_filter():
    """Tickets filtered by status return only matching tickets."""
    all_res = client.get("/api/v1/tickets", headers=ADMIN_HEADERS)
    assert all_res.status_code == 200
    all_tickets = all_res.json().get("tickets", [])
    
    if all_tickets:
        target_status = all_tickets[0]["status"]
        # Test status query parameter
        res_status = client.get(f"/api/v1/tickets?status={target_status}", headers=ADMIN_HEADERS)
        assert res_status.status_code == 200
        status_tickets = res_status.json().get("tickets", [])
        for t in status_tickets:
            assert t["status"] == target_status, f"Expected status {target_status}, got {t['status']}"

        # Test status_filter alias query parameter
        res_alias = client.get(f"/api/v1/tickets?status_filter={target_status}", headers=ADMIN_HEADERS)
        assert res_alias.status_code == 200
        alias_tickets = res_alias.json().get("tickets", [])
        assert len(alias_tickets) == len(status_tickets)


def test_ticket_list_priority_and_severity_filters():
    """Tickets filtered by priority or severity return only matching tickets."""
    all_res = client.get("/api/v1/tickets", headers=ADMIN_HEADERS)
    all_tickets = all_res.json().get("tickets", [])
    
    if all_tickets:
        target_sev = all_tickets[0]["severity"]
        res_prio = client.get(f"/api/v1/tickets?priority={target_sev}", headers=ADMIN_HEADERS)
        assert res_prio.status_code == 200
        for t in res_prio.json().get("tickets", []):
            assert t["severity"].lower() == target_sev.lower() or target_sev.lower() in t["severity"].lower()

        # Test P1 priority shortcut
        res_p1 = client.get("/api/v1/tickets?priority=P1", headers=ADMIN_HEADERS)
        assert res_p1.status_code == 200
        for t in res_p1.json().get("tickets", []):
            assert t["severity"] in ["Highest", "High"]


def test_ticket_list_search_filter():
    """Tickets search matches summary, ID, or description."""
    all_res = client.get("/api/v1/tickets", headers=ADMIN_HEADERS)
    all_tickets = all_res.json().get("tickets", [])
    
    if all_tickets:
        target_ticket = all_tickets[0]
        # Search by exact ticket ID
        search_res = client.get(f"/api/v1/tickets?search={target_ticket['id']}", headers=ADMIN_HEADERS)
        assert search_res.status_code == 200
        found = [t["id"] for t in search_res.json().get("tickets", [])]
        assert target_ticket["id"] in found


def test_ticket_list_combined_filters():
    """Multiple filters combine conjunctively without overriding each other."""
    all_res = client.get("/api/v1/tickets", headers=ADMIN_HEADERS)
    all_tickets = all_res.json().get("tickets", [])
    
    if all_tickets:
        sample = all_tickets[0]
        proj = sample["projectKey"]
        status = sample["status"]
        
        res_combo = client.get(f"/api/v1/tickets?project_key={proj}&status={status}", headers=ADMIN_HEADERS)
        assert res_combo.status_code == 200
        combo_tickets = res_combo.json().get("tickets", [])
        for t in combo_tickets:
            assert t["projectKey"] == proj
            assert t["status"] == status


def test_ticket_list_pagination():
    """Pagination parameters 'page' and 'limit' operate properly on the result set."""
    res_page = client.get("/api/v1/tickets?page=1&limit=2", headers=ADMIN_HEADERS)
    assert res_page.status_code == 200
    data = res_page.json()
    assert data["page"] == 1
    assert data["limit"] == 2
    assert len(data["tickets"]) <= 2
    assert data["count"] == len(data["tickets"])
    assert data["total"] >= len(data["tickets"])


def test_ticket_list_empty_results_clean():
    """Unmatched filters return empty array cleanly without fabricating tickets."""
    res = client.get("/api/v1/tickets?search=NONEXISTENT_SEARCH_STRING_XYZZY_9999", headers=ADMIN_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert data["count"] == 0
    assert data["total"] == 0
    assert data["tickets"] == []


# ==============================================================================
# 3. TICKET DETAIL AND API CONTRACTS
# ==============================================================================

def test_ticket_detail_existing_ticket():
    """GET /tickets/{issue_key} returns 200 with complete ticket object."""
    all_res = client.get("/api/v1/tickets", headers=ADMIN_HEADERS)
    all_tickets = all_res.json().get("tickets", [])
    
    if all_tickets:
        ticket_id = all_tickets[0]["id"]
        res = client.get(f"/api/v1/tickets/{ticket_id}", headers=ADMIN_HEADERS)
        assert res.status_code == 200
        ticket = res.json()
        assert ticket["id"] == ticket_id
        assert "title" in ticket
        assert "status" in ticket
        assert "projectKey" in ticket
        assert "severity" in ticket


def test_ticket_detail_nonexistent_returns_404():
    """GET /tickets/{issue_key} returns 404 for nonexistent ticket."""
    res = client.get("/api/v1/tickets/NONEXISTENT-999999", headers=ADMIN_HEADERS)
    assert res.status_code == 404
    assert "not found" in res.json().get("detail", "").lower()


def test_ticket_approval_contract_missing_hash_returns_400():
    """POST /tickets/{issue_key}/approve requires plan_hash in request body."""
    res = client.post("/api/v1/tickets/KAN-1/approve", json={}, headers=APPROVER_HEADERS)
    assert res.status_code == 400
    assert "plan_hash" in res.json().get("detail", "").lower()


def test_ticket_reset_forbidden_in_production(monkeypatch):
    """POST /tickets/{issue_key}/reset is forbidden in production environment."""
    monkeypatch.setattr(settings, "environment", "production")
    token = create_jwt_token("usr_admin_01", "admin_user", "admin@company.com", "admin")
    res = client.post("/api/v1/tickets/KAN-1/reset", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 403
    assert "strictly restricted to development" in res.json().get("detail", "").lower()


def test_sync_status_contract():
    """GET /sync/status returns expected health schema."""
    res = client.get("/api/v1/sync/status", headers=ADMIN_HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert "status" in data
    assert "is_connected" in data
    assert "jira_site" in data
