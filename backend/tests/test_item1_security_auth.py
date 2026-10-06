import pytest
import os
from fastapi.testclient import TestClient
from app.main import app
from app.config import settings

client = TestClient(app)

def test_unauthenticated_calls_return_401(monkeypatch):
    monkeypatch.setattr(settings, "allow_dev_auth_fallback", False)
    routes_to_check = [
        ("GET", "/api/v1/agents"),
        ("GET", "/api/v1/agents/runs"),
        ("POST", "/api/v1/agents/orchestrate/TEST-1"),
        ("GET", "/api/v1/jira/issues/search"),
        ("GET", "/api/v1/jira/issues/TEST-1"),
        ("POST", "/api/v1/jira/issues"),
        ("GET", "/api/v1/notifications"),
        ("GET", "/api/v1/salesforce/status"),
        ("POST", "/api/v1/salesforce/records"),
        ("GET", "/api/v1/sync/status"),
        ("GET", "/api/v1/tickets"),
        ("GET", "/api/v1/mcp/tools"),
    ]
    for method, path in routes_to_check:
        if method == "GET":
            res = client.get(path)
        else:
            res = client.post(path, json={})
        assert res.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {res.status_code}"

def test_non_approver_gets_403_on_approve():
    # Operator role attempting approve
    res = client.post("/api/v1/tickets/TEST-1/approve", json={}, headers={"X-API-Key": "nexus_operator_key_2026"})
    assert res.status_code == 403, f"Expected 403 for non-approver, got {res.status_code}"

def test_no_second_approve_route_exists():
    res = client.post("/api/v1/jira/issues/TEST-1/approve", json={}, headers={"X-API-Key": "nexus_admin_key_2026"})
    assert res.status_code == 404, f"Expected 404 for deleted legacy approve route, got {res.status_code}"

def test_browser_open_url_route_removed():
    res = client.post("/api/v1/salesforce/open-url", json={"url": "http://example.com"}, headers={"X-API-Key": "nexus_admin_key_2026"})
    assert res.status_code == 404, f"Expected 404 for deleted open-url route, got {res.status_code}"

def test_unsigned_webhook_fails_closed(monkeypatch):
    monkeypatch.setattr(settings, "jira_webhook_secret", "secret_key_123")
    monkeypatch.setattr(settings, "allow_unsigned_webhooks", False)
    monkeypatch.setenv("ALLOW_UNSIGNED_WEBHOOKS", "false")
    res = client.post("/api/v1/webhooks/jira", json={"issue": {"key": "TEST-1"}})
    assert res.status_code == 401, f"Expected 401 for unsigned webhook, got {res.status_code}"
