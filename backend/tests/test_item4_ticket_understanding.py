import pytest
from app.services.access_extractor_service import access_extractor_service
from app.config import settings

def test_four_free_text_phrasings_extract_user_and_permset():
    test_cases = [
        "Add permission set 'Sales Console User' – Alex Johnson",
        "Please grant Sales Console User access to Alex Johnson",
        "Assign Alex Johnson the Sales Console User permission set",
        "Alex Johnson needs Sales Console User permission set added"
    ]

    for tc in test_cases:
        ticket = {"fields": {"summary": tc, "description": ""}}
        req = access_extractor_service.extract(ticket)
        assert req is not None
        assert req.family == "add_permission_set", f"Expected add_permission_set for '{tc}', got {req.family}"
        assert req.first_name == "Alex" and req.last_name == "Johnson", f"Expected Alex Johnson for '{tc}', got {req.first_name} {req.last_name}"
        assert "Sales Console User" in req.permission_sets_add, f"Expected Sales Console User for '{tc}', got {req.permission_sets_add}"
        assert not req.missing_fields, f"Expected no missing fields for '{tc}', got {req.missing_fields}"

@pytest.mark.asyncio
async def test_missing_anthropic_key_returns_clear_error_or_needs_info(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    ticket = {"fields": {"summary": "Please process complex custom unstructured access request", "description": ""}}
    req = access_extractor_service.extract(ticket)
    # When missing key and free text extraction fails structured template, family is returned as 'other' or missing_fields present
    assert req.family == "other" or bool(req.missing_fields)
