"""
Creating an issue needs one project key; the ticket queue searches several. A single setting
holding "KAN, DEEP, CRAFT" was being used for both, and Jira rejects that as a project.
"""
import pytest

from app.config import settings
from app.services.jira_service import jira_service


@pytest.fixture
def keys(monkeypatch):
    def _set(single="", many=""):
        monkeypatch.setattr(settings, "jira_project_key", single)
        monkeypatch.setattr(settings, "jira_project_keys", many)
    return _set


def test_a_comma_list_still_searches_every_project(keys):
    """The existing setting keeps working without anyone editing their environment."""
    keys(single="KAN, DEEP, CRAFT")
    assert settings.jira_project_keys_list == ["KAN", "DEEP", "CRAFT"]


def test_a_comma_list_creates_issues_in_one_project(keys):
    keys(single="KAN, DEEP, CRAFT")
    assert settings.jira_default_project_key == "KAN"
    assert "," not in jira_service.project_key


def test_an_explicit_search_list_is_used_for_the_queue(keys):
    keys(single="CRAFT", many="KAN,DEEP,CRAFT,NRUC")
    assert settings.jira_default_project_key == "CRAFT"
    assert settings.jira_project_keys_list == ["KAN", "DEEP", "CRAFT", "NRUC"]


def test_a_single_key_serves_both(keys):
    keys(single="CRAFT")
    assert settings.jira_default_project_key == "CRAFT"
    assert settings.jira_project_keys_list == ["CRAFT"]


def test_keys_are_normalised(keys):
    keys(single=" craft ", many=" kan , deep ")
    assert settings.jira_default_project_key == "CRAFT"
    assert settings.jira_project_keys_list == ["KAN", "DEEP"]


def test_the_search_list_can_supply_the_default(keys):
    keys(single="", many="CRAFT,KAN")
    assert settings.jira_default_project_key == "CRAFT"


def test_the_service_exposes_the_search_list(keys):
    keys(single="KAN, DEEP, CRAFT")
    assert jira_service.search_project_keys == ["KAN", "DEEP", "CRAFT"]
