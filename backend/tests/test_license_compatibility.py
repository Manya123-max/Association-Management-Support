"""
Licence compatibility, learned from the org rather than hardcoded.

Salesforce exposes no link between a user licence and the permission set licences it may hold,
so the only trustworthy source is what the org itself demonstrates: a refusal proves it cannot
work, a successful assignment proves it can.
"""
import asyncio
import uuid

import pytest
from sqlalchemy import select

from app.db.session import AsyncSessionLocal, Base, async_engine
from app.models.db_models import LicenseCompatibilityNote
from app.services.license_compatibility_service import (
    license_compatibility_service as notes,
    looks_like_a_licence_refusal,
)

REAL_REFUSAL = (
    "[{'message': \"Bello can't be assigned the Sales Console User permission set license, "
    "because Bello's user license doesn't support it.: User ID\", "
    "'errorCode': 'FIELD_INTEGRITY_EXCEPTION', 'fields': ['AssigneeId']}]"
)


def run(coro):
    async def _wrapped():
        try:
            return await coro
        finally:
            await async_engine.dispose()
    return asyncio.run(_wrapped())


@pytest.fixture
def org():
    async def _create():
        async with async_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=[LicenseCompatibilityNote.__table__])
    run(_create())
    org_id = f"00DTEST{uuid.uuid4().hex[:8].upper()}"
    yield org_id

    async def _clean():
        async with AsyncSessionLocal() as s:
            rows = (await s.execute(
                select(LicenseCompatibilityNote).where(
                    LicenseCompatibilityNote.salesforce_org_id == org_id[:15])
            )).scalars().all()
            for r in rows:
                await s.delete(r)
            await s.commit()
    run(_clean())


# ---------------------------------------------------------------- reading the refusal

def test_a_licence_refusal_is_recognised():
    assert looks_like_a_licence_refusal(REAL_REFUSAL) is True


@pytest.mark.parametrize("other", [
    "[{'message': 'Storage limit exceeded', 'errorCode': 'STORAGE_LIMIT_EXCEEDED'}]",
    "[{'message': 'duplicate value found', 'errorCode': 'DUPLICATE_VALUE'}]",
    "Connection timed out",
    "",
])
def test_unrelated_failures_teach_nothing_about_licences(other):
    """A failure for another reason must not be recorded as a licence fact."""
    assert looks_like_a_licence_refusal(other) is False


# ---------------------------------------------------------------- learning and using it

def test_nothing_is_blocked_before_the_org_has_shown_anything(org):
    assert run(notes.blocking_reason(org, "Salesforce Platform", "SalesConsoleUser")) is None


def test_a_refusal_blocks_the_same_pairing_next_time(org):
    run(notes.record(
        salesforce_org_id=org, user_license_name="Salesforce Platform",
        permission_set_license="SalesConsoleUser", is_compatible=False,
        evidence=REAL_REFUSAL, ticket_id="CRAFT-18",
    ))
    reason = run(notes.blocking_reason(org, "Salesforce Platform", "SalesConsoleUser", person="Bello"))
    assert reason and "Bello" in reason and "Salesforce Platform" in reason and "SalesConsoleUser" in reason


def test_a_different_user_licence_is_not_blocked(org):
    run(notes.record(
        salesforce_org_id=org, user_license_name="Salesforce Platform",
        permission_set_license="SalesConsoleUser", is_compatible=False, evidence=REAL_REFUSAL,
    ))
    assert run(notes.blocking_reason(org, "Salesforce", "SalesConsoleUser")) is None


def test_a_successful_assignment_is_not_treated_as_a_block(org):
    run(notes.record(
        salesforce_org_id=org, user_license_name="Salesforce",
        permission_set_license="SalesConsoleUser", is_compatible=True, evidence="Assigned successfully.",
    ))
    assert run(notes.blocking_reason(org, "Salesforce", "SalesConsoleUser")) is None


def test_newer_evidence_overrides_an_earlier_refusal(org):
    """Buying the right licence changes the answer, so the org's latest word wins."""
    run(notes.record(salesforce_org_id=org, user_license_name="Salesforce Platform",
                     permission_set_license="SalesConsoleUser", is_compatible=False, evidence=REAL_REFUSAL))
    assert run(notes.blocking_reason(org, "Salesforce Platform", "SalesConsoleUser")) is not None

    run(notes.record(salesforce_org_id=org, user_license_name="Salesforce Platform",
                     permission_set_license="SalesConsoleUser", is_compatible=True, evidence="Assigned successfully."))
    assert run(notes.blocking_reason(org, "Salesforce Platform", "SalesConsoleUser")) is None


def test_what_one_org_learns_does_not_apply_to_another(org):
    run(notes.record(salesforce_org_id=org, user_license_name="Salesforce Platform",
                     permission_set_license="SalesConsoleUser", is_compatible=False, evidence=REAL_REFUSAL))
    other_org = f"00DOTHER{uuid.uuid4().hex[:7].upper()}"
    assert run(notes.blocking_reason(other_org, "Salesforce Platform", "SalesConsoleUser")) is None


def test_repeat_observations_are_counted_not_duplicated(org):
    for _ in range(3):
        run(notes.record(salesforce_org_id=org, user_license_name="Salesforce Platform",
                         permission_set_license="SalesConsoleUser", is_compatible=False, evidence=REAL_REFUSAL))
    listed = run(notes.notes_for_org(org))
    assert len(listed) == 1 and listed[0]["observations"] == 3
