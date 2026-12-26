"""Ambiguous requests: ask the requester first; make no plan, approval or write."""
import asyncio

import pytest

from app.config import settings
from app.models.access_request import AccessRequest
from app.services.access_extractor_service import access_extractor_service as ax
import importlib

ca = importlib.import_module("app.services.agents.coordinator_agent")  # the package re-exports the instance under the same name
coordinator_agent = ca.coordinator_agent


def test_clarification_reasons_from_model_ambiguities():
    req = AccessRequest(family="field_access", confidence=0.9, ambiguities=["Contacts or Account?"])
    assert ax.clarification_reasons(req) == ["Contacts or Account?"]


def test_low_confidence_without_questions_still_asks(monkeypatch):
    monkeypatch.setattr(settings, "access_min_confidence", 0.6)
    reasons = ax.clarification_reasons(AccessRequest(family="add_permission_set", confidence=0.3))
    assert len(reasons) == 1


def test_clear_request_asks_nothing(monkeypatch):
    monkeypatch.setattr(settings, "access_min_confidence", 0.6)
    assert ax.clarification_reasons(AccessRequest(family="field_access", confidence=0.95)) == []


def test_threshold_is_configurable(monkeypatch):
    monkeypatch.setattr(settings, "access_min_confidence", 0.2)
    assert ax.clarification_reasons(AccessRequest(family="field_access", confidence=0.3)) == []


def test_coordinator_asks_instead_of_acting(monkeypatch):
    comments, transitions = [], []

    async def add_comment(key, text, *a, **k):
        comments.append((key, text))

    async def transition(key, name, *a, **k):
        transitions.append((key, name))

    monkeypatch.setattr(ca.jira_service, "add_comment", add_comment)
    monkeypatch.setattr(ca.jira_service, "transition_issue", transition)
    result = asyncio.run(coordinator_agent._request_clarification("AMB-1", ["Contacts or Account?"], "field_access"))

    assert result["status"] == "needs_info" and result["ambiguities"] == ["Contacts or Account?"]
    assert comments and "Contacts or Account?" in comments[0][1] and "Zero writes" in comments[0][1]
    assert transitions == [("AMB-1", "Needs Info")]
