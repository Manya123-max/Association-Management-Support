"""
Regression tests for S2 (/salesforce/records and /salesforce/create-visit):
1. Calling either endpoint without a stored approval returns HTTP 403 and never invokes Salesforce.
2. Caller identity is never injected into execution_context['approver'].
3. Supplying a valid stored approval in approval_store allows execution using the stored approver.
"""

from fastapi.testclient import TestClient
from app.main import app
from app.core.auth import get_current_user
from app.services.approval_store import approval_store
from app.services.policy import get_execution_context
from app.services.salesforce_service import salesforce_service


def test_salesforce_write_routes_require_stored_approval(monkeypatch):
    approval_store._pending_plans.clear()
    approval_store._resolved_plans.clear()
    approval_store._approvals.clear()
    approval_store._used_hashes.clear()

    observed_approvers = []

    def _fake_create_record(obj_name, data):
        observed_approvers.append(get_execution_context().get("approver"))
        return {"success": True, "id": "a01xx0000000123AAA", "object": obj_name}

    def _fake_create_visit(**kwargs):
        observed_approvers.append(get_execution_context().get("approver"))
        return {"success": True, "id": "a02xx0000000456AAA"}

    monkeypatch.setattr(salesforce_service, "create_generic_record", _fake_create_record)
    monkeypatch.setattr(salesforce_service, "create_drug_demo_visit_record", _fake_create_visit)

    client = TestClient(app)
    try:
        app.dependency_overrides[get_current_user] = lambda: {
            "id": "usr_op",
            "username": "caller_op",
            "email": "caller@ams.internal",
            "role": "admin",
            "tenant_id": "tenant_default",
        }

        # 1. Missing stored approval -> HTTP 403 on both routes
        r1 = client.post(
            "/api/v1/salesforce/records",
            json={"object_name": "Cycle__c", "record_data": {"Name": "Q1 Cycle"}},
        )
        assert r1.status_code == 403

        r2 = client.post(
            "/api/v1/salesforce/create-visit",
            json={"doctor_name": "Dr. Raman", "location": "Mumbai", "drug_product": "Veltorza", "number_of_visits": 2},
        )
        assert r2.status_code == 403
        assert observed_approvers == []

        # 2. Bogus plan_hash -> HTTP 403
        r3 = client.post(
            "/api/v1/salesforce/records",
            json={"object_name": "Cycle__c", "record_data": {"Name": "Q1 Cycle"}, "ticket_id": "KAN-S2", "plan_hash": "deadbeef" * 8},
        )
        assert r3.status_code == 403
        assert observed_approvers == []

        # 3. Real stored approval by independent reviewer succeeds and passes stored approver (not caller)
        plan_hash = approval_store.stage_pending_plan(
            "KAN-S2",
            {
                "requester_id": "usr_req",
                "requester_email": "requester@ams.internal",
                "operations": [{"op": "create_generic_record", "object_name": "Cycle__c"}],
            },
        )
        approval_store.record_approval(
            issue_key="KAN-S2",
            reviewer_id="usr_reviewer",
            reviewer_email="independent.approver@ams.internal",
            client_plan_hash=plan_hash,
        )

        r_ok = client.post(
            "/api/v1/salesforce/records",
            json={
                "object_name": "Cycle__c",
                "record_data": {"Name": "Q1 Cycle"},
                "ticket_id": "KAN-S2",
                "plan_hash": plan_hash,
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json().get("success") is True
        assert observed_approvers == ["independent.approver@ams.internal"]
        assert "caller@ams.internal" not in observed_approvers
    finally:
        app.dependency_overrides.clear()
        approval_store._pending_plans.clear()
        approval_store._resolved_plans.clear()
        approval_store._approvals.clear()
        approval_store._used_hashes.clear()
