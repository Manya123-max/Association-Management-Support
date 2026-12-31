"""
Which user licences can hold which permission set licences, in this org.

Salesforce publishes no link between the two: PermissionSetLicense has no field naming the user
licences that may hold it. So nothing can predict compatibility from metadata, and a built-in
table of rules would be guesswork that goes stale with every Salesforce release.

Instead this records what the org itself demonstrates. A refusal proves incompatibility, a
successful assignment proves the opposite, and both are kept per org. The first request of a
kind still has to be attempted; every later one is answered from the org's own evidence.
"""
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.db_models import LicenseCompatibilityNote
from app.core.tenant_context import current_tenant

logger = logging.getLogger("license_compatibility")

# How Salesforce words a licence refusal. Matching this decides whether a failure is evidence
# about licences or just an unrelated error.
LICENSE_REFUSAL_PATTERNS = (
    re.compile(r"user licen[cs]e doesn'?t support", re.IGNORECASE),
    re.compile(r"can'?t be assigned .*permission set licen[cs]e", re.IGNORECASE),
)
LICENSE_ERROR_CODES = ("FIELD_INTEGRITY_EXCEPTION",)


def looks_like_a_licence_refusal(message: str) -> bool:
    text = str(message or "")
    if not any(code in text for code in LICENSE_ERROR_CODES):
        return False
    return any(p.search(text) for p in LICENSE_REFUSAL_PATTERNS)


class LicenseCompatibilityService:

    async def known_note(
        self, salesforce_org_id: str, user_license_name: str, permission_set_license: str
    ) -> Optional[LicenseCompatibilityNote]:
        if not (salesforce_org_id and user_license_name and permission_set_license):
            return None
        try:
            async with AsyncSessionLocal() as session:
                stmt = select(LicenseCompatibilityNote).where(
                    LicenseCompatibilityNote.salesforce_org_id == salesforce_org_id[:15],
                    LicenseCompatibilityNote.user_license_name == user_license_name,
                    LicenseCompatibilityNote.permission_set_license == permission_set_license,
                )
                return (await session.execute(stmt)).scalars().first()
        except Exception as e:
            logger.warning(f"Could not read licence notes: {e}")
            return None

    async def blocking_reason(
        self, salesforce_org_id: str, user_license_name: str, permission_set_license: str, person: str = "This user"
    ) -> Optional[str]:
        """A plain sentence when the org has already refused this pairing, otherwise None."""
        note = await self.known_note(salesforce_org_id, user_license_name, permission_set_license)
        if note and not note.is_compatible:
            return (
                f"{person} has a {user_license_name} licence, which cannot hold the "
                f"{permission_set_license} permission set licence. Salesforce refused this exact "
                f"combination before, so it would fail again."
            )
        return None

    async def record(
        self,
        *,
        salesforce_org_id: str,
        user_license_name: str,
        permission_set_license: str,
        is_compatible: bool,
        evidence: str = "",
        ticket_id: Optional[str] = None,
        tenant_id: Optional[str] = None,
    ) -> None:
        """Remembers what the org demonstrated. Never raises."""
        tenant_id = tenant_id or current_tenant()
        if not (salesforce_org_id and user_license_name and permission_set_license):
            return
        try:
            async with AsyncSessionLocal() as session:
                stmt = select(LicenseCompatibilityNote).where(
                    LicenseCompatibilityNote.salesforce_org_id == salesforce_org_id[:15],
                    LicenseCompatibilityNote.user_license_name == user_license_name,
                    LicenseCompatibilityNote.permission_set_license == permission_set_license,
                )
                note = (await session.execute(stmt)).scalars().first()
                if note:
                    # The newest evidence wins: an org can buy a licence that changes the answer.
                    note.is_compatible = is_compatible
                    note.evidence = evidence[:2000] or note.evidence
                    note.observations = (note.observations or 1) + 1
                    note.learned_from_ticket = ticket_id or note.learned_from_ticket
                else:
                    session.add(LicenseCompatibilityNote(
                        tenant_id=tenant_id,
                        salesforce_org_id=salesforce_org_id[:15],
                        user_license_name=user_license_name,
                        permission_set_license=permission_set_license,
                        is_compatible=is_compatible,
                        evidence=evidence[:2000],
                        learned_from_ticket=ticket_id,
                    ))
                await session.commit()
            logger.info(
                "[LicenceNotes] %s + %s -> %s (from %s)",
                user_license_name, permission_set_license,
                "compatible" if is_compatible else "refused", ticket_id or "an assignment",
            )
        except Exception as e:
            logger.warning(f"Could not record a licence note: {e}")

    async def notes_for_org(self, salesforce_org_id: str) -> List[Dict[str, Any]]:
        try:
            async with AsyncSessionLocal() as session:
                stmt = select(LicenseCompatibilityNote).where(
                    LicenseCompatibilityNote.salesforce_org_id == (salesforce_org_id or "")[:15]
                ).order_by(LicenseCompatibilityNote.user_license_name)
                return [
                    {
                        "user_license": n.user_license_name,
                        "permission_set_license": n.permission_set_license,
                        "compatible": n.is_compatible,
                        "observations": n.observations,
                        "evidence": n.evidence,
                        "learned_from_ticket": n.learned_from_ticket,
                    }
                    for n in (await session.execute(stmt)).scalars().all()
                ]
        except Exception as e:
            logger.warning(f"Could not list licence notes: {e}")
            return []


license_compatibility_service = LicenseCompatibilityService()
