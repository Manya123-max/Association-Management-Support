"""
Regression tests for S6 (POST /tickets/{key}/process RBAC):
1. viewer receives HTTP 403.
2. operator, approver, and admin can invoke the endpoint.
"""

from fastapi.testclient import TestClient
from app.main import app
from app.core.auth import get_current_user
from app.services.agents.agent_orchestrator import agent_orchestrator


def test_process_ticket_requires_operator_or_above(monkeypatch):
    async def _fake_process(key):
        return {"success": True, "issue_key": key, "status": "resolved"}

    monkeypatch.setattr(agent_orchestrator, "process_ticket", _fake_process)

    client = TestClient(app)
    try:
        app.dependency_overrides[get_current_user] = lambda: {
            "id": "usr_viewer",
            "username": "viewer",
            "email": "viewer@ams.internal",
            "role": "viewer",
            "tenant_id": "tenant_default",
        }
        res_viewer = client.post("/api/v1/tickets/KAN-10/process")
        assert res_viewer.status_code == 403

        for role in ("operator", "approver", "admin"):
            app.dependency_overrides[get_current_user] = lambda r=role: {
                "id": f"usr_{r}",
                "username": r,
                "email": f"{r}@ams.internal",
                "role": r,
                "tenant_id": "tenant_default",
            }
            res_ok = client.post("/api/v1/tickets/KAN-10/process")
            assert res_ok.status_code == 200
    finally:
        app.dependency_overrides.clear()
