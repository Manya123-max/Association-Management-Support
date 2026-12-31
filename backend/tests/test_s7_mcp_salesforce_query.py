"""
Regression tests for S7 (/mcp/execute Salesforce queries):
1. Viewer role receives HTTP 403 on Salesforce query tools (salesforce_query_records, soql_query, report_aggregate).
2. Operator+ is allowed only on allow-listed Salesforce objects and fields.
3. Disallowed objects (e.g. AuthSession, Organization, Attachment), disallowed fields
   (e.g. ApexClass.Body, Contact.SSN__c), SELECT *, FIELDS(), and subqueries are rejected.
"""

from fastapi.testclient import TestClient
from app.main import app
from app.core.auth import get_current_user
from app.services.salesforce_service import salesforce_service


def test_mcp_execute_salesforce_queries_require_operator_and_allowlist(monkeypatch):
    queries_seen = []

    def _fake_query(soql):
        queries_seen.append(soql)
        return {"records": [{"Id": "001xx000003DGbY", "Name": "Acme"}], "totalSize": 1}

    monkeypatch.setattr(salesforce_service, "query", _fake_query)
    client = TestClient(app)

    try:
        # 1. Viewer cannot call Salesforce query tools
        app.dependency_overrides[get_current_user] = lambda: {
            "id": "usr_viewer",
            "username": "viewer",
            "email": "viewer@ams.internal",
            "role": "viewer",
            "tenant_id": "tenant_default",
        }
        for tool_name, args in [
            ("salesforce_query_records", {"soql": "SELECT Id, Name FROM Account LIMIT 5"}),
            ("soql_query", {"query": "SELECT Id, Name FROM Account LIMIT 5"}),
            ("report_aggregate", {"report_type": "active_users"}),
        ]:
            r = client.post("/api/v1/mcp/execute", json={"tool_name": tool_name, "arguments": args})
            assert r.status_code == 403

        # 2. Operator allowed for allow-listed objects and fields
        app.dependency_overrides[get_current_user] = lambda: {
            "id": "usr_op",
            "username": "operator",
            "email": "operator@ams.internal",
            "role": "operator",
            "tenant_id": "tenant_default",
        }
        r_ok = client.post(
            "/api/v1/mcp/execute",
            json={
                "tool_name": "salesforce_query_records",
                "arguments": {"soql": "SELECT Id, Name, Industry FROM Account WHERE Name = 'Acme' LIMIT 5"},
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json().get("success") is True

        # 3. Disallowed object / field / wildcard / subquery / non-allowlisted WHERE field must fail
        blocked_queries = [
            "SELECT Id FROM AuthSession LIMIT 5",
            "SELECT Id, SecretKey__c FROM Account LIMIT 5",
            "SELECT FIELDS(ALL) FROM Account LIMIT 5",
            "SELECT * FROM Account LIMIT 5",
            "SELECT Id, Body FROM ApexClass LIMIT 1",
            "SELECT Id, Name FROM Account WHERE SecretToken__c = 'x' LIMIT 1",
            "SELECT Id FROM Account WHERE Id IN (SELECT ParentId FROM Attachment)",
        ]
        for bad_soql in blocked_queries:
            r_bad = client.post(
                "/api/v1/mcp/execute",
                json={"tool_name": "soql_query", "arguments": {"query": bad_soql}},
            )
            assert r_bad.status_code == 403 or r_bad.json().get("success") is False
            assert bad_soql not in queries_seen
    finally:
        app.dependency_overrides.clear()
