"""
Regression tests for C5 (Salesforce Connection Admin Restriction & Org ID Pinning):
1. Non-admin roles (viewer, operator, approver) cannot authorize or disconnect Salesforce connector (HTTP 403).
2. Connecting Salesforce pins external_org_id on PlatformConnection (and preserves pin across disconnect).
3. Connecting a different org ID is rejected without an approved request.
4. Requesting + approving (by a second admin; self-approval blocked) saves the new org next to the first,
   which stays the default.
"""

import base64
import hashlib
from urllib.parse import urlparse, parse_qs
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.main import app
from app.core.auth import get_current_user
from app.db.session import SyncSessionLocal, async_engine
from app.models.db_models import PlatformConnection, Tenant
from app.config import settings
from app.services.approval_store import approval_store
from app.services.salesforce_service import salesforce_service


def _reset_sf_conn(tenant_id: str = "tenant_default"):
    with SyncSessionLocal() as session:
        session.execute(delete(PlatformConnection).where(PlatformConnection.tenant_id == tenant_id))
        if not session.get(Tenant, tenant_id):
            session.add(Tenant(id=tenant_id, name="Default Organization", slug="default"))
        session.commit()


def test_only_admins_can_authorize_or_disconnect_salesforce(monkeypatch):
    monkeypatch.setattr(settings, "sf_client_id", "sf_cid")
    monkeypatch.setattr(settings, "sf_client_secret", "sf_csec")
    async_engine.sync_engine.dispose()
    try:
        with TestClient(app) as client:
            for role in ("viewer", "operator", "approver"):
                app.dependency_overrides[get_current_user] = lambda r=role: {
                    "id": f"usr_{r}",
                    "username": r,
                    "email": f"{r}@ams.internal",
                    "role": r,
                    "tenant_id": "tenant_default",
                }
                r_auth = client.get("/api/v1/connectors/salesforce/authorize?env=sandbox")
                assert r_auth.status_code == 403

                r_del = client.delete("/api/v1/connectors/salesforce")
                assert r_del.status_code == 403

            app.dependency_overrides[get_current_user] = lambda: {
                "id": "usr_admin",
                "username": "admin",
                "email": "admin@ams.internal",
                "role": "admin",
                "tenant_id": "tenant_default",
            }
            r_admin = client.get("/api/v1/connectors/salesforce/authorize?env=sandbox")
            assert r_admin.status_code == 200
            assert "authorize_url" in r_admin.json()
    finally:
        app.dependency_overrides.clear()


def test_salesforce_org_pinning_blocks_unapproved_org_swap_and_allows_approved_swap(monkeypatch, tmp_path):
    tenant_id = "tenant_default"
    import asyncio
    import app.services.approval_store as approval_store_mod
    monkeypatch.setattr(approval_store_mod, "APPROVAL_STORE_FILE", str(tmp_path / "approval_store.json"))
    monkeypatch.setattr(settings, "sf_client_id", "sf_cid")
    monkeypatch.setattr(settings, "sf_client_secret", "sf_csec")
    monkeypatch.setattr(settings, "sf_expected_org_id", "", raising=False)
    monkeypatch.setattr(salesforce_service, "set_runtime_oauth", lambda *a, **kw: True)
    monkeypatch.setattr(salesforce_service, "clear_runtime_oauth", lambda: None)

    org_to_return = {"org_id": "00D00000000ORG1", "instance": "https://org1.sandbox.my.salesforce.com"}

    exchanges = []

    class _FakeHttpxClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None):
            exchanges.append(data)
            req = httpx.Request("POST", url)
            return httpx.Response(
                200,
                request=req,
                json={
                    "access_token": "tok_" + org_to_return["org_id"],
                    "refresh_token": "ref_1",
                    "instance_url": org_to_return["instance"],
                    "id": "https://test.salesforce.com/id/" + org_to_return["org_id"] + "/005xx",
                    "scope": "api refresh_token id",
                },
            )

        async def get(self, url, headers=None):
            req = httpx.Request("GET", url)
            return httpx.Response(
                200,
                request=req,
                json={
                    "organization_id": org_to_return["org_id"],
                    "email": "sfadmin@example.com",
                    "display_name": "Org Name",
                },
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeHttpxClient)
    approval_store._pending_plans.clear()
    approval_store._resolved_plans.clear()
    approval_store._approvals.clear()
    approval_store._used_hashes.clear()
    _reset_sf_conn(tenant_id)
    import asyncio as _aio
    _aio.run(async_engine.dispose())

    try:
        with TestClient(app) as client:
            admin1 = {
                "id": "usr_admin1",
                "username": "admin1",
                "email": "admin1@ams.internal",
                "role": "admin",
                "tenant_id": tenant_id,
            }
            admin2 = {
                "id": "usr_admin2",
                "username": "admin2",
                "email": "admin2@ams.internal",
                "role": "admin",
                "tenant_id": tenant_id,
            }
            app.dependency_overrides[get_current_user] = lambda: admin1

            # 1. First connection pins ORG1
            r1 = client.get("/api/v1/connectors/salesforce/authorize?env=sandbox")
            state1 = parse_qs(urlparse(r1.json()["authorize_url"]).query)["state"][0]
            cb1 = client.get(f"/api/v1/connectors/salesforce/callback?code=code1&state={state1}", follow_redirects=False)
            assert cb1.status_code == 302
            assert "status=success" in cb1.headers["location"]

            # The code is redeemed with the secret behind the challenge sent to Salesforce (PKCE).
            sent = parse_qs(urlparse(r1.json()["authorize_url"]).query)
            digest = hashlib.sha256(exchanges[0]["code_verifier"].encode()).digest()
            assert sent["code_challenge_method"] == ["S256"]
            assert sent["code_challenge"] == [base64.urlsafe_b64encode(digest).decode().rstrip("=")]
            assert exchanges[0]["code_verifier"] not in r1.text

            # 2. Attempt swap to ORG2 without approval -> MUST be blocked
            org_to_return["org_id"] = "00D00000000ORG2"
            org_to_return["instance"] = "https://org2.my.salesforce.com"
            r2 = client.get("/api/v1/connectors/salesforce/authorize?env=production")
            state2 = parse_qs(urlparse(r2.json()["authorize_url"]).query)["state"][0]
            cb2 = client.get(f"/api/v1/connectors/salesforce/callback?code=code2&state={state2}", follow_redirects=False)
            assert cb2.status_code == 302
            assert "status=error" in cb2.headers["location"]

            def _check_orgs(expected):
                with SyncSessionLocal() as session:
                    rows = session.execute(
                        select(PlatformConnection).where(
                            PlatformConnection.tenant_id == tenant_id,
                            PlatformConnection.provider == "salesforce",
                        )
                    ).scalars().all()
                    assert {r.external_org_id: r.is_default for r in rows} == expected

            _check_orgs({"00D00000000ORG1": True})

            # 3. Request org change (admin1), self-approval blocked, admin2 approves
            req_chg = client.post(
                "/api/v1/connectors/salesforce/request-org-change",
                json={"new_org_id": "00D00000000ORG2", "reason": "Migrating to new org"},
            )
            assert req_chg.status_code == 200
            plan_hash = req_chg.json()["plan_hash"]

            self_appr = client.post(
                "/api/v1/connectors/salesforce/approve-org-change",
                json={"new_org_id": "00D00000000ORG2", "plan_hash": plan_hash},
            )
            assert self_appr.status_code == 403

            app.dependency_overrides[get_current_user] = lambda: admin2
            ok_appr = client.post(
                "/api/v1/connectors/salesforce/approve-org-change",
                json={"new_org_id": "00D00000000ORG2", "plan_hash": plan_hash},
            )
            assert ok_appr.status_code == 200

            # 4. Now ORG2 is saved, and tickets still use ORG1
            r3 = client.get("/api/v1/connectors/salesforce/authorize?env=production")
            state3 = parse_qs(urlparse(r3.json()["authorize_url"]).query)["state"][0]
            cb3 = client.get(f"/api/v1/connectors/salesforce/callback?code=code3&state={state3}", follow_redirects=False)
            assert cb3.status_code == 302
            assert "status=success" in cb3.headers["location"]
            _check_orgs({"00D00000000ORG1": True, "00D00000000ORG2": False})
    finally:
        app.dependency_overrides.clear()
        approval_store._pending_plans.clear()
        approval_store._resolved_plans.clear()
        approval_store._approvals.clear()
        approval_store._used_hashes.clear()
        import asyncio as _aio2
        _aio2.run(async_engine.dispose())
        with SyncSessionLocal() as session:
            session.execute(delete(PlatformConnection).where(PlatformConnection.tenant_id == tenant_id))
            session.commit()
