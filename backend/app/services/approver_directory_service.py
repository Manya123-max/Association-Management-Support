"""
Approver directory.

Who may approve a change is never written in code and never read from ticket text. It is resolved
at request time from the Salesforce org and the Jira account that are connected right now:

  * Jira    - the project lead and the members of the project's administrator roles
  * Salesforce - active System Administrator users, and the requester's manager / role parent

Every result is cached against a fingerprint of those two connections, so pointing the system at a
different org or a different Jira account produces a different approver list with no code change and
no stale entries. A short TTL means people added or deactivated upstream appear or disappear on their own.
"""
import asyncio
import hashlib
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.models.approver_models import Approver, ApproverDirectory, ConnectionIdentity
from app.core.tenant_context import current_tenant_id
from app.services.jira_service import jira_service
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("approver_directory")

# Jira grants every installed app a project role; those actors are software, not approvers.
ADDON_ROLE_MARKERS = ("atlassian-addons", "addons-project-access")
ADDON_NAME_MARKERS = ("addon", "automation for jira", "jira service", "bot")

IDENTITY_TTL_SECONDS = 120.0
DIRECTORY_TTL_SECONDS = 300.0
# Jira exposes no bulk user lookup, so emails are fetched per person. Do it concurrently and bounded.
EMAIL_LOOKUP_CONCURRENCY = 8


def soql_escape(value: str) -> str:
    """Escapes a value for safe inclusion in a SOQL string literal."""
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _looks_like_app_account(display_name: str, account_type: str = "") -> bool:
    if (account_type or "").lower() in {"app", "addon", "customer"}:
        return True
    low = (display_name or "").lower()
    return any(marker in low for marker in ADDON_NAME_MARKERS)


def _valid_email(email: Optional[str]) -> bool:
    """A usable mailbox. Sandbox-masked (.invalid) and malformed addresses are not contactable."""
    if not email or "@" not in email:
        return False
    low = email.strip().lower()
    if low.endswith(".invalid"):
        return False
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$", low))


class ApproverDirectoryService:
    def __init__(self) -> None:
        # Both keyed by tenant: each one is connected to its own org and Jira site.
        self._identities: Dict[str, Tuple[float, ConnectionIdentity]] = {}
        self._directories: Dict[str, Dict[str, Tuple[float, ApproverDirectory]]] = {}

    # ------------------------------------------------------------------ identity

    def forget(self, tenant_id: str) -> None:
        """Drops what is cached for a tenant whose connections have just changed."""
        self._identities.pop(tenant_id, None)
        self._directories.pop(tenant_id, None)

    def _salesforce_identity(self) -> Dict[str, Any]:
        return self.salesforce_identity_of(salesforce_service)

    @staticmethod
    def salesforce_identity_of(salesforce_service: Any) -> Dict[str, Any]:
        """Blocking: asks the org that this client is connected to who it is."""
        if not salesforce_service.is_configured():
            return {}
        try:
            if not salesforce_service._connected:
                salesforce_service.connect()
            res = salesforce_service.query("SELECT Id, Name, IsSandbox FROM Organization")
            rec = (res.get("records") or [{}])[0]
            if not rec.get("Id"):
                return {}
            return {
                "org_id": rec.get("Id"),
                "org_name": rec.get("Name"),
                "is_sandbox": rec.get("IsSandbox"),
                "instance": salesforce_service.instance_url,
            }
        except Exception as e:
            logger.warning(f"Could not identify connected Salesforce org: {e}")
            return {}

    async def _jira_identity(self) -> Dict[str, Any]:
        """
        The site comes from configuration, so it is known whenever Jira is configured at all.
        The account id is best effort: losing it must not make a connected site look disconnected,
        or the fingerprint would stop reflecting which Jira is in use.
        """
        if not jira_service.is_configured():
            return {}
        site = urlparse(jira_service.site_url).netloc or jira_service.site_url
        account_id = None
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.get(f"{jira_service.base_url}/rest/api/3/myself", headers=jira_service._get_headers())
            if res.status_code == 200:
                account_id = res.json().get("accountId")
            else:
                logger.warning(f"Jira identity check returned HTTP {res.status_code}; using the configured site.")
        except Exception as e:
            logger.warning(f"Could not read the connected Jira account id ({e}); using the configured site.")
        return {"site": site, "account_id": account_id}

    async def get_connection_identity(self, force: bool = False) -> ConnectionIdentity:
        """Which org and Jira account are connected now. Cached briefly; changes invalidate every directory."""
        tenant_id = current_tenant_id()
        now = time.monotonic()
        known = self._identities.get(tenant_id)
        if not force and known and now - known[0] < IDENTITY_TTL_SECONDS:
            return known[1]

        sf_raw, jira_raw = await asyncio.gather(
            asyncio.to_thread(self._salesforce_identity),
            self._jira_identity(),
        )
        parts = [
            sf_raw.get("org_id") or "-",
            sf_raw.get("instance") or "-",
            jira_raw.get("site") or "-",
            jira_raw.get("account_id") or "-",
        ]
        identity = ConnectionIdentity(
            salesforce_org_id=sf_raw.get("org_id"),
            salesforce_instance=sf_raw.get("instance"),
            jira_site=jira_raw.get("site"),
            jira_account_id=jira_raw.get("account_id"),
            fingerprint=hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16],
            salesforce_connected=bool(sf_raw.get("org_id")),
            jira_connected=bool(jira_raw.get("site")),
        )
        if known and known[1].fingerprint != identity.fingerprint:
            logger.info(
                "[ApproverDirectory] Connected systems changed (%s -> %s); discarding cached approver lists.",
                known[1].fingerprint, identity.fingerprint,
            )
            self._directories.pop(tenant_id, None)
        self._identities[tenant_id] = (now, identity)
        return identity

    # ------------------------------------------------------------------ Jira sources

    async def _jira_project_approvers(self, project_key: str) -> Tuple[List[Approver], List[str]]:
        approvers: List[Approver] = []
        warnings: List[str] = []
        if not project_key or not jira_service.is_configured():
            return approvers, warnings

        base, headers = jira_service.base_url, jira_service._get_headers()
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                proj = await client.get(f"{base}/rest/api/3/project/{project_key}", headers=headers)
                if proj.status_code != 200:
                    warnings.append(f"Jira project '{project_key}' could not be read (HTTP {proj.status_code}).")
                    return approvers, warnings

                lead = proj.json().get("lead") or {}
                if lead.get("accountId") and not _looks_like_app_account(lead.get("displayName", ""), lead.get("accountType", "")):
                    approvers.append(Approver(
                        name=lead.get("displayName") or "Jira project lead",
                        level=2,
                        source="jira_project_lead",
                        source_detail=f"Lead of Jira project {project_key}",
                        jira_account_id=lead["accountId"],
                    ))

                roles = await client.get(f"{base}/rest/api/3/project/{project_key}/role", headers=headers)
                if roles.status_code != 200:
                    warnings.append("Jira project roles could not be read; relying on Salesforce administrators.")
                    return approvers, warnings

                for role_name, role_url in (roles.json() or {}).items():
                    if any(marker in role_name.lower() for marker in ADDON_ROLE_MARKERS):
                        continue
                    if "admin" not in role_name.lower():
                        continue
                    detail = await client.get(role_url, headers=headers)
                    if detail.status_code != 200:
                        continue
                    for actor in detail.json().get("actors") or []:
                        user = actor.get("actorUser") or {}
                        account_id = user.get("accountId")
                        display = actor.get("displayName") or ""
                        if not account_id or _looks_like_app_account(display, actor.get("type", "")):
                            continue
                        approvers.append(Approver(
                            name=display or "Jira administrator",
                            level=1,
                            source="jira_project_admin",
                            source_detail=f"{role_name} of Jira project {project_key}",
                            jira_account_id=account_id,
                        ))

                await self._attach_jira_emails(client, base, headers, approvers)
        except Exception as e:
            warnings.append(f"Jira approver lookup failed: {e}")
            logger.warning(f"Jira approver lookup failed for {project_key}: {e}")
        return approvers, warnings

    async def _attach_jira_emails(
        self, client: httpx.AsyncClient, base: str, headers: Dict[str, str], approvers: List[Approver]
    ) -> None:
        """
        Looks up each person's email concurrently. Jira Cloud hides this whenever the person's
        profile privacy hides it, so a missing address is normal and never an error.
        """
        targets = [a for a in approvers if a.jira_account_id and not a.email]
        if not targets:
            return
        gate = asyncio.Semaphore(EMAIL_LOOKUP_CONCURRENCY)

        async def _one(approver: Approver) -> None:
            async with gate:
                try:
                    res = await client.get(
                        f"{base}/rest/api/3/user",
                        params={"accountId": approver.jira_account_id},
                        headers=headers,
                    )
                    if res.status_code == 200:
                        approver.email = res.json().get("emailAddress")
                except Exception:
                    pass

        await asyncio.gather(*(_one(a) for a in targets))

    # ------------------------------------------------------------------ Salesforce sources

    def _salesforce_administrators(self) -> List[Approver]:
        """Blocking. Active administrators of the connected org."""
        try:
            res = salesforce_service.query(
                "SELECT Id, Name, Email, Profile.Name FROM User "
                "WHERE IsActive = true AND UserType = 'Standard' "
                "AND Profile.PermissionsModifyAllData = true"
            )
            records = res.get("records") or []
            if not records:
                res = salesforce_service.query(
                    "SELECT Id, Name, Email, Profile.Name FROM User "
                    "WHERE IsActive = true AND UserType = 'Standard' "
                    "AND Profile.Name = 'System Administrator'"
                )
                records = res.get("records") or []
            return [
                Approver(
                    name=r.get("Name") or "Salesforce administrator",
                    email=r.get("Email"),
                    level=1,
                    source="salesforce_administrator",
                    source_detail=(r.get("Profile") or {}).get("Name") or "System Administrator",
                    salesforce_user_id=r.get("Id"),
                )
                for r in records
            ]
        except Exception as e:
            logger.warning(f"Could not read Salesforce administrators: {e}")
            return []

    def _salesforce_hierarchy(self, requester_email: Optional[str]) -> Tuple[List[Approver], List[str]]:
        """Blocking. The requester's manager, else the parent of their role, from the connected org."""
        if not requester_email:
            return [], []
        warnings: List[str] = []
        try:
            res = salesforce_service.query(
                "SELECT Id, Name, ManagerId, Manager.Name, Manager.Email, Manager.IsActive, "
                "UserRoleId, UserRole.Name, UserRole.ParentRoleId FROM User "
                f"WHERE IsActive = true AND (Email = '{soql_escape(requester_email)}' "
                f"OR Username = '{soql_escape(requester_email)}') LIMIT 1"
            )
            records = res.get("records") or []
            if not records:
                return [], [f"The requester ({requester_email}) was not found in the connected Salesforce org."]

            user = records[0]
            manager = user.get("Manager") or {}
            if user.get("ManagerId") and manager.get("IsActive"):
                return [Approver(
                    name=manager.get("Name") or "Manager",
                    email=manager.get("Email"),
                    level=2,
                    source="salesforce_manager",
                    source_detail=f"Manager of {user.get('Name')}",
                    salesforce_user_id=user.get("ManagerId"),
                )], warnings

            role = user.get("UserRole") or {}
            parent_role_id = role.get("ParentRoleId")
            if parent_role_id:
                peers = salesforce_service.query(
                    "SELECT Id, Name, Email FROM User WHERE IsActive = true "
                    f"AND UserRoleId = '{soql_escape(parent_role_id)}'"
                )
                found = [
                    Approver(
                        name=p.get("Name") or "Role owner",
                        email=p.get("Email"),
                        level=2,
                        source="salesforce_role_parent",
                        source_detail=f"Holds the role above {role.get('Name')}",
                        salesforce_user_id=p.get("Id"),
                    )
                    for p in (peers.get("records") or [])
                ]
                if found:
                    return found, warnings

            warnings.append(
                f"No manager or parent role is recorded in Salesforce for {requester_email}, "
                "so no higher authority could be derived from the org."
            )
        except Exception as e:
            warnings.append(f"Salesforce hierarchy lookup failed: {e}")
            logger.warning(f"Salesforce hierarchy lookup failed for {requester_email}: {e}")
        return [], warnings

    def _backfill_emails(self, approvers: List[Approver]) -> None:
        """Blocking. Jira usually hides emails, so match those people to Salesforce users by name."""
        missing = [a for a in approvers if not _valid_email(a.email) and a.name]
        if not missing:
            return
        try:
            names = ", ".join(f"'{soql_escape(a.name)}'" for a in missing[:50])
            res = salesforce_service.query(
                f"SELECT Id, Name, Email FROM User WHERE IsActive = true AND Name IN ({names})"
            )
            by_name = {(r.get("Name") or "").strip().lower(): r for r in (res.get("records") or [])}
            for approver in missing:
                match = by_name.get(approver.name.strip().lower())
                if match and _valid_email(match.get("Email")):
                    approver.email = match["Email"]
                    approver.salesforce_user_id = approver.salesforce_user_id or match.get("Id")
                    approver.source_detail = f"{approver.source_detail} (email from Salesforce)"
        except Exception as e:
            logger.warning(f"Email backfill from Salesforce failed: {e}")

    # ------------------------------------------------------------------ public API

    async def resolve(
        self,
        jira_project_key: Optional[str],
        requester_email: Optional[str] = None,
        force_refresh: bool = False,
    ) -> ApproverDirectory:
        """Builds the approver list for a project from whichever systems are connected right now."""
        identity = await self.get_connection_identity(force=force_refresh)
        cache_key = f"{identity.fingerprint}:{(jira_project_key or '-').upper()}:{(requester_email or '-').lower()}"
        now = time.monotonic()
        if not force_refresh:
            cached = self._directories.get(current_tenant_id(), {}).get(cache_key)
            if cached and now - cached[0] < DIRECTORY_TTL_SECONDS:
                return cached[1]

        warnings: List[str] = []
        if not identity.salesforce_connected:
            warnings.append("No Salesforce org is connected, so org administrators could not be read.")
        if not identity.jira_connected:
            warnings.append("No Jira account is connected, so project administrators could not be read.")

        async def _gather_sources():
            jira_task = self._jira_project_approvers((jira_project_key or "").upper())
            sf_task = asyncio.to_thread(self._salesforce_administrators)
            hier_task = asyncio.to_thread(self._salesforce_hierarchy, requester_email)
            return await asyncio.gather(jira_task, sf_task, hier_task)

        try:
            (jira_found, jira_warnings), sf_admins, (hierarchy, hierarchy_warnings) = await asyncio.wait_for(
                _gather_sources(), timeout=settings.approver_directory_timeout_seconds
            )
        except asyncio.TimeoutError:
            jira_found, jira_warnings, sf_admins, hierarchy, hierarchy_warnings = [], [], [], [], []
            warnings.append(
                "Reading approvers from Salesforce and Jira took too long, so this list may be incomplete. "
                "Try again in a moment."
            )
            logger.error("[ApproverDirectory] Lookup timed out after %ss", settings.approver_directory_timeout_seconds)
        warnings.extend(jira_warnings)
        warnings.extend(hierarchy_warnings)

        merged: Dict[str, Approver] = {}
        for approver in [*jira_found, *sf_admins, *hierarchy]:
            existing = merged.get(approver.key)
            if existing is None:
                merged[approver.key] = approver
                continue
            # Same person from two systems: keep the higher authority and the richer record.
            existing.level = max(existing.level, approver.level)
            existing.email = existing.email or approver.email
            existing.salesforce_user_id = existing.salesforce_user_id or approver.salesforce_user_id
            existing.jira_account_id = existing.jira_account_id or approver.jira_account_id
            existing.source_detail = f"{existing.source_detail}; {approver.source_detail}"

        approvers = list(merged.values())
        await asyncio.to_thread(self._backfill_emails, approvers)

        # Re-key after backfill so people matched by email from two systems collapse into one.
        deduped: Dict[str, Approver] = {}
        for approver in approvers:
            approver.is_contactable = _valid_email(approver.email)
            existing = deduped.get(approver.key)
            if existing is None:
                deduped[approver.key] = approver
            else:
                existing.level = max(existing.level, approver.level)
                existing.is_contactable = existing.is_contactable or approver.is_contactable

        final = sorted(deduped.values(), key=lambda a: (-a.level, not a.is_contactable, a.name.lower()))
        if not final:
            warnings.append("No approver could be found in the connected Salesforce org or Jira project.")
        elif not any(a.is_contactable for a in final):
            warnings.append("Approvers were found but none has a usable email address recorded.")

        directory = ApproverDirectory(
            jira_project_key=(jira_project_key or "").upper() or None,
            identity=identity,
            approvers=final,
            warnings=warnings,
            resolved_at=time.time(),
        )
        if not any("took too long" in w for w in warnings):
            self._directories.setdefault(current_tenant_id(), {})[cache_key] = (now, directory)
        return directory

    def invalidate(self) -> None:
        """Drops this tenant's cached lists; the next lookup re-reads the connected systems."""
        tenant_id = current_tenant_id()
        self._identities.pop(tenant_id, None)
        self._directories.pop(tenant_id, None)


approver_directory_service = ApproverDirectoryService()
