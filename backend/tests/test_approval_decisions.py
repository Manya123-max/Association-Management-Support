"""
Approval decisions: only a recorded recipient may decide, never the requester, and never
against a plan that has changed since the request was sent.
"""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db.session import AsyncSessionLocal, Base, async_engine
from app.models.db_models import ApprovalRecipient, ApprovalRequest
from app.models.approver_models import Approver, ApproverDirectory, ConnectionIdentity
from app.services import approval_request_service as ars
from app.services.approval_request_service import approval_request_service

TENANT = "tenant_default"


@pytest.fixture(autouse=True)
def _stub_directory(monkeypatch):
    """
    The decision re-checks the approver against the connected systems. These tests are about the
    decision rules, so stand in a directory that contains the test approver.
    """
    async def _resolve(project_key, requester_email=None, force_refresh=False):
        return ApproverDirectory(
            identity=ConnectionIdentity(fingerprint="test"),
            approvers=[Approver(
                name="The Approver", email="approver@example.com", level=1,
                source="salesforce_administrator", is_contactable=True,
            )],
        )
    monkeypatch.setattr(ars.approver_directory_service, "resolve", _resolve)


def run(coro):
    async def _wrapped():
        try:
            return await coro
        finally:
            await async_engine.dispose()
    return asyncio.run(_wrapped())


async def _ensure_tables():
    async with async_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[ApprovalRequest.__table__, ApprovalRecipient.__table__])


async def _seed(requester="requester@example.com", approver="approver@example.com",
                plan_hash="hash-1", expires_in_hours=24, status="PENDING"):
    await _ensure_tables()
    request_id = f"appr_test_{uuid.uuid4().hex[:10]}"
    async with AsyncSessionLocal() as session:
        session.add(ApprovalRequest(
            id=request_id, tenant_id=TENANT, ticket_id="TEST-APPR-1", jira_project_key="TEST",
            plan_hash=plan_hash, requested_by=requester, title="Give edit access",
            required_level=1, status=status,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=expires_in_hours),
            audit_events=[],
        ))
        session.add(ApprovalRecipient(
            id=f"arcp_test_{uuid.uuid4().hex[:10]}", request_id=request_id,
            name="The Approver", email=approver, level=1, source="salesforce_administrator",
        ))
        await session.commit()
    return request_id


async def _cleanup(request_id):
    async with AsyncSessionLocal() as session:
        row = await session.get(ApprovalRequest, request_id)
        if row:
            await session.delete(row)
            await session.commit()


def _decide(request_id, **kw):
    async def _go():
        try:
            return await approval_request_service.record_decision(request_id=request_id, tenant_id=TENANT, **kw)
        finally:
            await _cleanup(request_id)
    return run(_go())


def test_a_recorded_approver_can_approve():
    request_id = run(_seed())
    result = _decide(request_id, decision="APPROVED", approver_email="approver@example.com")
    assert result["status"] == "APPROVED" and result["plan_hash"] == "hash-1"


def test_the_requester_cannot_approve_their_own_request():
    request_id = run(_seed(requester="same@example.com", approver="same@example.com"))
    with pytest.raises(PermissionError, match="your own request"):
        _decide(request_id, decision="APPROVED", approver_email="same@example.com")


def test_someone_who_was_not_asked_cannot_approve():
    request_id = run(_seed())
    with pytest.raises(PermissionError, match="not one of the approvers"):
        _decide(request_id, decision="APPROVED", approver_email="stranger@example.com")


def test_approval_is_refused_when_the_plan_changed():
    request_id = run(_seed(plan_hash="hash-1"))
    with pytest.raises(ValueError, match="plan has changed"):
        _decide(request_id, decision="APPROVED", approver_email="approver@example.com",
                expected_plan_hash="hash-2")


def test_an_expired_request_cannot_be_approved():
    request_id = run(_seed(expires_in_hours=-1))
    with pytest.raises(ValueError, match="expired"):
        _decide(request_id, decision="APPROVED", approver_email="approver@example.com")


def test_an_already_decided_request_cannot_be_decided_again():
    request_id = run(_seed(status="APPROVED"))
    with pytest.raises(ValueError, match="already"):
        _decide(request_id, decision="REJECTED", approver_email="approver@example.com")


def test_an_unknown_decision_is_rejected():
    request_id = run(_seed())
    with pytest.raises(ValueError, match="APPROVED or REJECTED"):
        _decide(request_id, decision="MAYBE", approver_email="approver@example.com")


def test_an_anonymous_caller_cannot_approve():
    request_id = run(_seed())
    with pytest.raises(PermissionError, match="authenticated approver"):
        _decide(request_id, decision="APPROVED", approver_email="")


def test_an_approver_who_lost_access_in_the_org_cannot_approve(monkeypatch):
    """Access removed between the request being raised and the decision being made."""
    async def _empty_directory(project_key, requester_email=None, force_refresh=False):
        from app.models.approver_models import ApproverDirectory, ConnectionIdentity
        return ApproverDirectory(
            identity=ConnectionIdentity(fingerprint="test"),
            approvers=[Approver(name="Someone Else", email="other@example.com", level=1,
                                source="salesforce_administrator", is_contactable=True)],
        )
    monkeypatch.setattr(ars.approver_directory_service, "resolve", _empty_directory)

    request_id = run(_seed())
    with pytest.raises(PermissionError, match="has been removed"):
        _decide(request_id, decision="APPROVED", approver_email="approver@example.com")


def test_an_outage_falls_back_to_the_recorded_recipients(monkeypatch):
    """If the connected systems cannot be read, approvals must not stop entirely."""
    async def _down(project_key, requester_email=None, force_refresh=False):
        raise RuntimeError("Salesforce unavailable")
    monkeypatch.setattr(ars.approver_directory_service, "resolve", _down)

    request_id = run(_seed())
    result = _decide(request_id, decision="APPROVED", approver_email="approver@example.com")
    assert result["status"] == "APPROVED"
