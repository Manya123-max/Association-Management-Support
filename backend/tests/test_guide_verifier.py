"""Guide verifier: grounding check, LLM judge (fail-open), and one corrective retry."""
import asyncio
import json
import types

import pytest

from app.config import settings
from app.models.access_request import AccessRequest
from app.services import guide_verifier as gv
from app.services import plain_guidance_service as pgs
from app.services.llm_resilience import LLMUnavailableError

TICKET = {"key": "V-1", "fields": {"summary": "Grant Account Rating Edit Access to Sharma",
                                   "description": "Sharma cannot edit the Rating field on Account records."}}


def _resp(payload):
    return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=payload if isinstance(payload, str) else json.dumps(payload))])


def _guide(step_text):
    return {
        "summary": "Give Sharma edit access", "needs_approval": True,
        "before_you_start": {"access_needed": "Admin", "ask_if_missing": "admin", "have_ready": []},
        "steps": [{"title": "Do it", "instructions": step_text, "source_tickets": []}],
        "if_something_goes_wrong": [], "evidence": {"similar_count": 0}, "no_manual": False,
    }


def test_grounding_flags_missing_entities():
    issues = gv.check_entity_grounding([("object", "Account"), ("field", "Rating")], "Open the Contact page and tick Edit")
    assert len(issues) == 2
    assert gv.check_entity_grounding([("object", "Account"), ("field", "Rating")], "On Account tick Rating") == []


def test_verify_fail_open_when_judge_down(monkeypatch):
    async def down(*a, **k):
        raise LLMUnavailableError("down")
    monkeypatch.setattr(gv, "call_llm", down)
    v = asyncio.run(gv.verify_guide("t", [("object", "Account")], _guide("Edit Account Rating")))
    assert v.status == "unverified" and v.issues == []  # never blocks the guide


def test_verify_flags_judge_issues(monkeypatch):
    async def judge(*a, **k):
        return _resp({"matches": False, "issues": ["Creates a permission set the ticket did not ask for."]})
    monkeypatch.setattr(gv, "call_llm", judge)
    v = asyncio.run(gv.verify_guide("t", [], _guide("Create the permission set")))
    assert v.status == "needs_review" and v.issues


def test_bad_guide_is_regenerated_once_with_feedback(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    monkeypatch.setattr(pgs.access_extractor_service, "extract_async", lambda t: _async(AccessRequest(
        family="field_access", user_email="s@x.com", last_name="Sharma",
        object_name="Account", field_name="Rating", field_access_level="Edit")))
    seen = {"gen": 0, "feedback": None}

    async def fake_llm(step, **kw):
        if step == "execute":
            seen["gen"] += 1
            content = kw["messages"][0]["content"]
            if "reviewer found these problems" in content:
                seen["feedback"] = content
                return _resp(_guide("On the profile open Object Settings, Account, tick Edit on Rating."))
            return _resp(_guide("Create a new permission set called Account Rating Edit and assign it."))
        # judge
        text = kw["messages"][0]["content"]
        if "Create a new permission set" in text:
            return _resp({"matches": False, "issues": ["Creates a new permission set that the ticket did not ask for."]})
        return _resp({"matches": True, "issues": []})

    monkeypatch.setattr(pgs, "call_llm", fake_llm)
    monkeypatch.setattr(gv, "call_llm", fake_llm)
    pgs.plain_guidance_service._cache.clear()
    pgs.plain_guidance_service._short_cache.clear()
    out = asyncio.run(pgs.plain_guidance_service.get_manual_guide("V-1", ticket_data=TICKET))
    assert seen["gen"] == 2 and "permission set that the ticket did not ask for" in seen["feedback"]
    assert out["verification_status"] == "verified"
    assert "Object Settings" in out["steps"][0]["instructions"]


def test_still_bad_after_retry_is_marked_needs_review(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    monkeypatch.setattr(pgs.access_extractor_service, "extract_async", lambda t: _async(AccessRequest(
        family="field_access", user_email="s@x.com", last_name="Sharma",
        object_name="Account", field_name="Rating", field_access_level="Edit")))

    async def fake_llm(step, **kw):
        if step == "execute":
            return _resp(_guide("Update the Contact Phone field."))
        return _resp({"matches": False, "issues": ["Wrong object."]})

    monkeypatch.setattr(pgs, "call_llm", fake_llm)
    monkeypatch.setattr(gv, "call_llm", fake_llm)
    pgs.plain_guidance_service._cache.clear()
    pgs.plain_guidance_service._short_cache.clear()
    out = asyncio.run(pgs.plain_guidance_service.get_manual_guide("V-2", ticket_data={**TICKET, "key": "V-2"}))
    assert out["verification_status"] == "needs_review" and out["verification_issues"]


async def _async(v):
    return v
