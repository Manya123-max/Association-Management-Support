"""Field-level access requests (e.g. 'Grant Account Rating Edit Access') must not be mistaken for a permission set or a record update."""
import asyncio

from app.config import settings
from app.services.access_extractor_service import access_extractor_service
from app.services.agents.ticket_classifier import ticket_classifier
from app.services.plain_guidance_service import plain_guidance_service

TICKET = {
    "key": "CRAFT-17",
    "fields": {
        "summary": "Grant Account Rating Edit Access to Sharma",
        "description": "I am unable to edit the Rating field of an Account record. Email: rahul@example.com",
    },
}


def test_extractor_never_invents_a_permission_set_from_grant_x_access(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")  # no LLM: must not guess
    req = access_extractor_service.extract(TICKET)
    assert req.permission_sets_add == []
    assert req.family != "add_permission_set"


def test_extractor_still_reads_an_explicit_permission_set():
    req = access_extractor_service.extract({"key": "X-1", "fields": {
        "summary": "Assign permission set Sales Reports to John Smith",
        "description": "john.smith@acme.com needs the Sales Reports permission set"}})
    assert req.family == "add_permission_set"
    assert req.permission_sets_add and req.permission_sets_add[0].startswith("Sales Reports")


def test_classifier_never_treats_it_as_record_update():
    res = asyncio.run(ticket_classifier.classify(TICKET, project_id_hint="CRAFT"))
    assert res.tier == "L3"
    assert "record name could not be identified" not in res.complexity_reason


def test_guide_prompt_knowledge_describes_profile_field_permissions():
    text = plain_guidance_service._load_guidance_knowledge()
    assert "Field Permissions" in text and "Object Settings" in text and "Profile" in text
    assert "NOT the name of a permission set" in text
