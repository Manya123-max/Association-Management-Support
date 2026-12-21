"""
What happens after an approval: the plan is carried out, and whoever raised it is told the
outcome — but only told it is done when the result was actually verified.
"""
import asyncio
import importlib
from typing import Any, Dict

import pytest

from app.services import approval_execution_service as aes
from app.services.approval_execution_service import approval_execution_service, describe_changes

PLAN = {
    "issue_key": "KAN-900",
    "plan_summary": "Assign Salesforce Console User to Bello",
    "operations": [
        {"op": "assign_permission_set", "permission_set_label": "Salesforce Console User",
         "username_or_email": "bello@example.com"},
        {"op": "assign_permission_set", "permission_set_label": "Already There",
         "username_or_email": "bello@example.com", "status": "already_done"},
    ],
}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def harness(monkeypatch):
    """Stands in for Salesforce, Jira, the stores and the mail queue."""
    state: Dict[str, Any] = {"emails": [], "jira_status": None, "comments": [], "marked": None}

    class _Store:
        def get_pending_plan(self, key): return dict(PLAN)
        def stage_pending_plan(self, key, plan): return "hash"
        def mark_execution_result(self, key, verified, exec_result): state["marked"] = verified
        def clear_ticket(self, key): state["cleared"] = True
    monkeypatch.setattr(aes, "approval_store", _Store())

    class _Jira:
        async def update_status(self, key, status): state["jira_status"] = status
        async def add_comment(self, key, text): state["comments"].append(text)
    monkeypatch.setattr(aes, "jira_service", _Jira())

    class _Mail:
        async def queue(self, **kw):
            state["emails"].append(kw)
            return {"queued": True}
    monkeypatch.setattr(aes, "email_service", _Mail())

    class _Notifications:
        def add_notification(self, **kw): state.setdefault("notifications", []).append(kw)
    monkeypatch.setattr(aes, "notification_service", _Notifications())

    async def _requester(issue_key, given):
        return given or "requester@example.com"
    monkeypatch.setattr(approval_execution_service, "_requester_for", _requester)
    return state


def _with_result(monkeypatch, result):
    class _Orchestrator:
        async def execute_approved_plan(self, plan): return result

    class _RunStore:
        async def get_pending_plan(self, key): return None
        async def mark_plan_executed(self, key, res): pass
        async def mark_plan_rejected(self, key, reason): pass

    monkeypatch.setattr(importlib.import_module("app.services.agents.agent_orchestrator"), "agent_orchestrator", _Orchestrator())
    monkeypatch.setattr(importlib.import_module("app.services.agent_run_store"), "agent_run_store", _RunStore())


# ---------------------------------------------------------------- the happy path

def test_a_verified_change_resolves_the_ticket_and_tells_the_requester(monkeypatch, harness):
    _with_result(monkeypatch, {"success": True, "verified": True})
    out = run(approval_execution_service.execute_after_approval("KAN-900", "admin@example.com"))

    assert out["executed"] and out["verified"]
    assert harness["jira_status"] == "Resolved"
    assert harness["marked"] is True
    sent = [e for e in harness["emails"] if e["purpose"] == "approval_completed"]
    assert len(sent) == 1 and sent[0]["to_email"] == "requester@example.com"
    assert "Salesforce Console User" in sent[0]["body_text"]


def test_steps_already_done_are_not_reported_as_changes():
    changes = describe_changes(PLAN)
    assert any("Salesforce Console User" in c for c in changes)
    assert not any("Already There" in c for c in changes)


# ---------------------------------------------------------------- when it does not work

@pytest.mark.parametrize("result,expected_reason", [
    ({"success": True, "verified": False, "mismatches": ["permission set missing"]}, "Readback mismatch"),
    ({"success": False, "error": "Salesforce rejected the change"}, "Salesforce rejected the change"),
    ({"success": True, "readback": {"verified": False}}, "could not be verified"),
])
def test_an_unverified_change_is_never_reported_as_done(monkeypatch, harness, result, expected_reason):
    _with_result(monkeypatch, result)
    out = run(approval_execution_service.execute_after_approval("KAN-900", "admin@example.com"))

    assert out["verified"] is False
    assert harness["jira_status"] == "Needs Human"
    assert not [e for e in harness["emails"] if e["purpose"] == "approval_completed"]
    failed = [e for e in harness["emails"] if e["purpose"] == "approval_failed"]
    assert len(failed) == 1 and expected_reason in failed[0]["body_text"]


def test_an_execution_crash_is_reported_not_swallowed(monkeypatch, harness):
    class _Boom:
        async def execute_approved_plan(self, plan): raise RuntimeError("connection lost")
    class _RunStore:
        async def get_pending_plan(self, key): return None
        async def mark_plan_executed(self, key, res): pass
        async def mark_plan_rejected(self, key, reason): pass
    monkeypatch.setattr(importlib.import_module("app.services.agents.agent_orchestrator"), "agent_orchestrator", _Boom())
    monkeypatch.setattr(importlib.import_module("app.services.agent_run_store"), "agent_run_store", _RunStore())

    out = run(approval_execution_service.execute_after_approval("KAN-900", "admin@example.com"))
    assert out["verified"] is False and "connection lost" in out["reason"]
    assert harness["jira_status"] == "Needs Human"


def test_nothing_runs_when_no_plan_is_staged(monkeypatch, harness):
    class _Empty:
        def get_pending_plan(self, key): return None
    monkeypatch.setattr(aes, "approval_store", _Empty())

    class _RunStore:
        async def get_pending_plan(self, key): return None
    monkeypatch.setattr(importlib.import_module("app.services.agent_run_store"), "agent_run_store", _RunStore())

    out = run(approval_execution_service.execute_after_approval("KAN-900", "admin@example.com"))
    assert out["executed"] is False and out["reason"] == "no_staged_plan"
    assert harness["emails"] == []
