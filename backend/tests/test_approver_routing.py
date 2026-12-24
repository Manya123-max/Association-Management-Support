"""
Approver routing: who is asked comes from the connected Salesforce org and Jira account,
changes when those connections change, and cannot be set by ticket text or a request body.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.config import settings
from app.models.approver_models import Approver, ApproverDirectory, ConnectionIdentity
from app.services import approver_directory_service as ads
from app.services.approver_directory_service import approver_directory_service as directory


def run(coro):
    async def _wrapped():
        try:
            return await coro
        finally:
            try:
                from app.db.session import async_engine
                await async_engine.dispose()
            except Exception:
                pass
    return asyncio.run(_wrapped())


@pytest.fixture(autouse=True)
def _clean_directory():
    directory.invalidate()
    yield
    directory.invalidate()


def _fake_org(monkeypatch, org_id, admins, jira_site="site-a.atlassian.net", jira_account="acct-a", jira_admins=None):
    """Pretends a specific Salesforce org and Jira account are connected."""
    monkeypatch.setattr(directory, "_salesforce_identity",
                        lambda: {"org_id": org_id, "instance": f"https://{org_id}.my.salesforce.com"})

    async def _jira_identity():
        return {"site": jira_site, "account_id": jira_account}
    monkeypatch.setattr(directory, "_jira_identity", _jira_identity)
    monkeypatch.setattr(directory, "_salesforce_administrators", lambda: list(admins))
    monkeypatch.setattr(directory, "_salesforce_hierarchy", lambda email: ([], []))
    monkeypatch.setattr(directory, "_backfill_emails", lambda approvers: None)

    async def _jira_project(project_key):
        return list(jira_admins or []), []
    monkeypatch.setattr(directory, "_jira_project_approvers", _jira_project)


def _admin(name, email, source="salesforce_administrator", level=1):
    return Approver(name=name, email=email, level=level, source=source, source_detail=source)


# ---------------------------------------------------------------- the connection drives the list

def test_directory_changes_when_the_connected_salesforce_org_changes(monkeypatch):
    _fake_org(monkeypatch, "ORG_A", [_admin("Admin A", "a@example.com")])
    first = run(directory.resolve("PROJ"))
    assert [a.name for a in first.approvers] == ["Admin A"]
    fingerprint_a = first.identity.fingerprint

    _fake_org(monkeypatch, "ORG_B", [_admin("Admin B", "b@example.com")])
    second = run(directory.resolve("PROJ", force_refresh=True))

    assert second.identity.fingerprint != fingerprint_a
    assert [a.name for a in second.approvers] == ["Admin B"]
    assert "Admin A" not in [a.name for a in second.approvers]


def test_directory_changes_when_the_connected_jira_account_changes(monkeypatch):
    _fake_org(monkeypatch, "ORG_A", [], jira_account="acct-a",
              jira_admins=[_admin("Jira Admin A", "ja@example.com", "jira_project_admin")])
    first = run(directory.resolve("PROJ"))

    _fake_org(monkeypatch, "ORG_A", [], jira_account="acct-b",
              jira_admins=[_admin("Jira Admin B", "jb@example.com", "jira_project_admin")])
    second = run(directory.resolve("PROJ", force_refresh=True))

    assert second.identity.fingerprint != first.identity.fingerprint
    assert [a.name for a in second.approvers] == ["Jira Admin B"]


def test_changed_connection_discards_cached_lists_without_force(monkeypatch):
    _fake_org(monkeypatch, "ORG_A", [_admin("Admin A", "a@example.com")])
    run(directory.resolve("PROJ"))

    # A new identity must flush caches even when the caller did not ask for a refresh.
    _fake_org(monkeypatch, "ORG_B", [_admin("Admin B", "b@example.com")])
    directory._identities.clear()  # identity TTL elapsed
    refreshed = run(directory.resolve("PROJ"))
    assert [a.name for a in refreshed.approvers] == ["Admin B"]


def test_no_connection_means_no_approvers_and_a_clear_warning(monkeypatch):
    monkeypatch.setattr(directory, "_salesforce_identity", lambda: {})

    async def _none():
        return {}
    monkeypatch.setattr(directory, "_jira_identity", _none)
    monkeypatch.setattr(directory, "_salesforce_administrators", list)
    monkeypatch.setattr(directory, "_salesforce_hierarchy", lambda email: ([], []))

    async def _jira_project(project_key):
        return [], []
    monkeypatch.setattr(directory, "_jira_project_approvers", _jira_project)

    result = run(directory.resolve("PROJ"))
    assert result.approvers == []
    assert any("No Salesforce org is connected" in w for w in result.warnings)
    assert any("No Jira account is connected" in w for w in result.warnings)


# ---------------------------------------------------------------- contactability and hygiene

@pytest.mark.parametrize("email,expected", [
    ("person@example.com", True),
    ("sandbox.user@example.com.invalid", False),   # a refreshed sandbox masks addresses
    ("user@no-tld", False),
    ("", False),
    (None, False),
])
def test_only_usable_mailboxes_count_as_contactable(email, expected):
    assert ads._valid_email(email) is expected


def test_jira_app_accounts_are_not_approvers():
    assert ads._looks_like_app_account("Automation for Jira", "") is True
    assert ads._looks_like_app_account("Some Addon", "app") is True
    assert ads._looks_like_app_account("Real Person", "atlassian") is False


def test_soql_values_are_escaped():
    assert ads.soql_escape("O'Brien") == "O\\'Brien"


def test_same_person_from_both_systems_appears_once_at_the_higher_level(monkeypatch):
    shared = "shared@example.com"
    _fake_org(
        monkeypatch, "ORG_A",
        [_admin("Dana Lead", shared, "salesforce_administrator", level=1)],
        jira_admins=[_admin("Dana Lead", shared, "jira_project_lead", level=2)],
    )
    result = run(directory.resolve("PROJ"))
    assert len(result.approvers) == 1
    assert result.approvers[0].level == 2


# ---------------------------------------------------------------- selecting who gets asked

def _directory_of(*approvers):
    return ApproverDirectory(
        identity=ConnectionIdentity(fingerprint="test"),
        approvers=[a.model_copy(update={"is_contactable": ads._valid_email(a.email)}) for a in approvers],
    )


def test_level_two_request_falls_back_to_administrators_with_a_note():
    from app.services.approval_request_service import approval_request_service

    chosen, notes = approval_request_service._select_recipients(
        _directory_of(_admin("Only Admin", "admin@example.com", level=1)), required_level=2
    )
    assert [a.name for a in chosen] == ["Only Admin"]
    assert notes and "level 2 approver" in notes[0]


def test_approvers_without_a_mailbox_are_reported_not_silently_dropped():
    from app.services.approval_request_service import approval_request_service

    chosen, notes = approval_request_service._select_recipients(
        _directory_of(_admin("Unreachable", None, level=1)), required_level=1
    )
    assert chosen == []
    assert notes and "Unreachable" in notes[0]
