"""
Connecting a customer's own Salesforce org and Jira site.

A connection is stored only after a read-only call with the new credentials has succeeded, and it
is the only thing the tenant's clients use from then on. ConnectorError messages are written for
the person connecting; provider responses can contain codes and tokens, so they stay in the log.
"""
import base64
import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urlsplit

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.core.blocking import run_blocking
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.tenant_context import DEFAULT_TENANT_ID, tenant_scope
from app.db.session import AsyncSessionLocal, SyncSessionLocal
from app.models.db_models import ApprovalRequest, PlatformConnection, User, utc_now

logger = logging.getLogger("connector_oauth")
logger.setLevel(logging.INFO)

SALESFORCE_SCOPES = "api refresh_token id"
JIRA_SCOPES = "read:jira-work write:jira-work read:jira-user offline_access"
ATLASSIAN_TOKEN_URL = "https://auth.atlassian.com/oauth/token"
TIMEOUT = 15.0

_SALESFORCE_HOST = re.compile(r"^([a-z0-9-]+\.)+salesforce\.com$")
_JIRA_HOST = re.compile(r"^[a-z0-9-]+\.atlassian\.net$")


class ConnectorError(Exception):
    """The connection could not be made. The message is safe to show."""


@dataclass
class NewConnection:
    provider: str
    auth_method: str
    environment: str
    instance_url: str               # where API calls go
    site_url: str                   # what a person opens in a browser
    account_id: Optional[str]       # Salesforce organization id, or Atlassian cloud id
    account_name: Optional[str]
    account_email: Optional[str]
    access_token: str
    refresh_token: Optional[str] = None
    expires_in: Optional[int] = None
    scopes: List[str] = field(default_factory=list)


def _host(url: Optional[str]) -> str:
    text = (url or "").strip().lower()
    return (urlsplit(text if "://" in text else f"https://{text}").hostname or "") if text else ""


def code_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def same_account(provider: str, a: Optional[str], b: Optional[str]) -> bool:
    """Salesforce ids come as 15 or 18 characters; the first 15 identify the org."""
    if not a or not b:
        return False
    return a[:15] == b[:15] if provider == "salesforce" else a == b


# -------------------------------------------------------------------- Salesforce

def salesforce_login_host(env: str, my_domain: Optional[str]) -> str:
    """Where the customer signs in: their own My Domain if given, else the shared login page."""
    if my_domain and my_domain.strip():
        host = _host(my_domain).replace(".lightning.force.com", ".my.salesforce.com")
        if not host.endswith(".my.salesforce.com") or not _SALESFORCE_HOST.match(host):
            raise ConnectorError(
                "That is not a Salesforce My Domain address. It looks like https://your-company.my.salesforce.com."
            )
        return host
    production = env.strip().lower() in ("prod", "production", "live")
    return "login.salesforce.com" if production else "test.salesforce.com"


def salesforce_ready() -> bool:
    return bool(settings.salesforce_oauth_client_id.strip() and settings.salesforce_oauth_client_secret.strip())


def salesforce_authorize_url(host: str, state: str, verifier: str, redirect_uri: str) -> str:
    query = urlencode({
        "response_type": "code",
        "client_id": settings.salesforce_oauth_client_id.strip(),
        "redirect_uri": redirect_uri,
        "scope": SALESFORCE_SCOPES,
        "state": state,
        "prompt": "login consent",
        "code_challenge": code_challenge(verifier),
        "code_challenge_method": "S256",
    })
    return f"https://{host}/services/oauth2/authorize?{query}"


async def finish_salesforce(code: str, verifier: str, host: str, redirect_uri: str) -> NewConnection:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        res = await client.post(f"https://{host}/services/oauth2/token", data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": settings.salesforce_oauth_client_id.strip(),
            "client_secret": settings.salesforce_oauth_client_secret.strip(),
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        })
        if res.status_code != 200:
            logger.warning("Salesforce token exchange failed: HTTP %s %s", res.status_code, _error_code(res))
            raise ConnectorError("Salesforce did not accept the sign-in. Please try again.")
        token = res.json()
        access, instance = token.get("access_token"), (token.get("instance_url") or "").rstrip("/")
        if not access or not _SALESFORCE_HOST.match(_host(instance)):
            raise ConnectorError("Salesforce returned an incomplete sign-in. Please try again.")
        if not token.get("refresh_token"):
            raise ConnectorError(
                "Salesforce did not grant lasting access, so the connection would stop within hours. "
                "Allow the 'Perform requests at any time (refresh_token, offline_access)' scope on the "
                "connected app, then connect again."
            )

        headers = {"Authorization": f"Bearer {access}"}
        org_res = await client.get(
            f"{instance}/services/data/v60.0/query?{urlencode({'q': 'SELECT Id, Name, IsSandbox FROM Organization'})}",
            headers=headers,
        )
        records = org_res.json().get("records") if org_res.status_code == 200 else None
        if not records or not records[0].get("Id"):
            logger.warning("Salesforce check failed: HTTP %s %s", org_res.status_code, _error_code(org_res))
            raise ConnectorError(
                "Signed in, but this Salesforce user could not read the org through the API. "
                "Connect with a user that has the 'API Enabled' permission."
            )
        org = records[0]

        email = None
        identity_url = token.get("id") or ""
        if identity_url.startswith("https://") and _SALESFORCE_HOST.match(_host(identity_url)):
            who = await client.get(identity_url, headers=headers)
            if who.status_code == 200:
                email = who.json().get("email") or who.json().get("username")

    return NewConnection(
        provider="salesforce", auth_method="oauth2",
        environment="sandbox" if org.get("IsSandbox") else "production",
        instance_url=instance, site_url=instance,
        account_id=org["Id"], account_name=org.get("Name"), account_email=email,
        access_token=access, refresh_token=token["refresh_token"],
        scopes=(token.get("scope") or SALESFORCE_SCOPES).split(),
    )


# -------------------------------------------------------------------- Jira

def jira_site(value: str) -> str:
    """The address of a Jira Cloud site, as https://name.atlassian.net."""
    host = _host(value)
    if not _JIRA_HOST.match(host):
        raise ConnectorError("That is not a Jira Cloud address. It looks like https://your-company.atlassian.net.")
    return f"https://{host}"


def jira_oauth_ready() -> bool:
    return bool(settings.atlassian_client_id.strip() and settings.atlassian_client_secret.strip())


def jira_authorize_url(state: str, redirect_uri: str) -> str:
    query = urlencode({
        "audience": "api.atlassian.com",
        "client_id": settings.atlassian_client_id.strip(),
        "scope": JIRA_SCOPES,
        "redirect_uri": redirect_uri,
        "state": state,
        "response_type": "code",
        "prompt": "consent",
    })
    return f"https://auth.atlassian.com/authorize?{query}"


async def _check_jira(client: httpx.AsyncClient, api_base: str, headers: Dict[str, str]) -> Dict[str, Any]:
    res = await client.get(f"{api_base}/rest/api/3/myself", headers={**headers, "Accept": "application/json"})
    if res.status_code != 200:
        logger.warning("Jira check failed: HTTP %s", res.status_code)
        raise ConnectorError("Jira did not accept these credentials. Check the site, the account and its access to Jira.")
    return res.json()


async def finish_jira(code: str, wanted_site: Optional[str], redirect_uri: str) -> NewConnection:
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        res = await client.post(ATLASSIAN_TOKEN_URL, json={
            "grant_type": "authorization_code",
            "client_id": settings.atlassian_client_id.strip(),
            "client_secret": settings.atlassian_client_secret.strip(),
            "code": code,
            "redirect_uri": redirect_uri,
        })
        if res.status_code != 200:
            logger.warning("Atlassian token exchange failed: HTTP %s %s", res.status_code, _error_code(res))
            raise ConnectorError("Atlassian did not accept the sign-in. Please try again.")
        token = res.json()
        access = token.get("access_token")
        if not access or not token.get("refresh_token"):
            raise ConnectorError(
                "Atlassian did not grant lasting access, so the connection would stop within an hour. "
                "Allow the offline_access scope on the Atlassian app, then connect again."
            )

        headers = {"Authorization": f"Bearer {access}"}
        sites_res = await client.get(
            "https://api.atlassian.com/oauth/token/accessible-resources",
            headers={**headers, "Accept": "application/json"},
        )
        # One sign-in can reach several sites, including ones granted earlier. Never guess.
        sites = {_host(s.get("url")): s for s in (sites_res.json() if sites_res.status_code == 200 else [])}
        if wanted_site:
            site = sites.get(_host(wanted_site))
            if not site:
                raise ConnectorError(f"This Atlassian account did not grant access to {wanted_site}.")
        elif len(sites) == 1:
            site = next(iter(sites.values()))
        elif sites:
            raise ConnectorError(
                f"This account can reach {len(sites)} Jira sites. Enter the address of the one to connect, then try again."
            )
        else:
            raise ConnectorError("This Atlassian account did not grant access to any Jira site.")

        api_base = f"https://api.atlassian.com/ex/jira/{site['id']}"
        me = await _check_jira(client, api_base, headers)

    return NewConnection(
        provider="jira", auth_method="oauth2", environment="cloud",
        instance_url=api_base, site_url=site["url"].rstrip("/"),
        account_id=site["id"], account_name=site.get("name"), account_email=me.get("emailAddress"),
        access_token=access, refresh_token=token["refresh_token"], expires_in=token.get("expires_in") or 3600,
        scopes=(token.get("scope") or "").split(),
    )


async def check_jira_token(site_url: str, email: str, api_token: str) -> Tuple[NewConnection, Dict[str, Any]]:
    site, email, api_token = jira_site(site_url), email.strip(), api_token.strip()
    basic = base64.b64encode(f"{email}:{api_token}".encode()).decode()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        me = await _check_jira(client, site, {"Authorization": f"Basic {basic}"})
    return NewConnection(
        provider="jira", auth_method="api_token", environment="cloud",
        instance_url=site, site_url=site, account_id=None, account_name=_host(site),
        account_email=email,  # what the token signs in with, which Jira may report differently
        access_token=api_token, scopes=["read:jira-work", "write:jira-work"],
    ), me


# -------------------------------------------------------------------- storing

def _account(provider: str, account_id: Optional[str], site_url: Optional[str]) -> Optional[str]:
    """What identifies the connected system: the Salesforce org, or the Jira site."""
    return account_id if provider == "salesforce" else (_host(site_url) or None)


async def _env_account(provider: str) -> Optional[str]:
    """The org or site in .env, which the default tenant uses until it connects its own."""
    from app.services.approver_directory_service import approver_directory_service
    from app.services.salesforce_service import SalesforceService

    if provider == "jira":
        return _host(settings.jira_base_url) if settings.jira_api_token else None
    client = SalesforceService(DEFAULT_TENANT_ID)  # not the shared one, which may hold a connected org
    return (await run_blocking(approver_directory_service.salesforce_identity_of, client)).get("org_id")


async def env_salesforce_org() -> Tuple[bool, Optional[str]]:
    """(is an org set in .env, its id). The id is None when that org cannot be reached."""
    from app.services.salesforce_service import SalesforceService

    if not SalesforceService(DEFAULT_TENANT_ID).is_configured():
        return False, None
    return True, await _env_account("salesforce")


async def _account_in_use(tenant_id: str, provider: str, row: Optional[PlatformConnection]) -> Optional[str]:
    if tenant_id == DEFAULT_TENANT_ID and (row is None or row.status == "disconnected"):
        return await _env_account(provider)
    return _account(provider, row.external_org_id, row.site_url or row.instance_url) if row else None


async def _find(session, tenant_id: str, provider: str) -> Optional[PlatformConnection]:
    return (await session.execute(select(PlatformConnection).where(
        PlatformConnection.tenant_id == tenant_id, PlatformConnection.provider == provider
    ))).scalar_one_or_none()


async def _refuse_if_taken(session, tenant_id: str, org_id: str) -> None:
    """Sign-in finds the customer by their org, so an org can belong to only one."""
    taken = (await session.execute(select(PlatformConnection.id).where(
        PlatformConnection.provider == "salesforce",
        PlatformConnection.tenant_id != tenant_id,
        PlatformConnection.status != "disconnected",
        func.left(PlatformConnection.external_org_id, 15) == org_id[:15],
    ))).first()
    if not taken and tenant_id != DEFAULT_TENANT_ID:
        default = await _find(session, DEFAULT_TENANT_ID, "salesforce")
        taken = same_account("salesforce", await _account_in_use(DEFAULT_TENANT_ID, "salesforce", default), org_id)
    if taken:
        raise ConnectorError("This Salesforce org is already connected to another workspace.")


def _refuse_if_busy(tenant_id: str) -> None:
    from app.services.job_queue_service import job_queue_service
    with tenant_scope(tenant_id):
        busy = job_queue_service.get_queue_metrics().get("active_tickets") or []
    if busy:
        raise ConnectorError(
            f"{', '.join(busy[:3])} is being worked on in the current one. Wait for it to finish, then try again."
        )


async def _discard_waiting_plans(tenant_id: str, provider: str) -> int:
    """A plan was written, and maybe approved, for the previous org. It must not run in the new one."""
    from app.services import agent_run_store as run_store
    from app.services.approval_store import approval_store

    name = "Salesforce org" if provider == "salesforce" else "Jira site"
    reason = f"The connected {name} changed after this plan was made. Run the ticket again."
    with tenant_scope(tenant_id):
        tickets = set(await run_blocking(approval_store.pending_tickets))
        for run in await run_blocking(run_store.get_all_runs):
            if run.get("status") in (*run_store.AWAITING, "APPROVED", "APPROVED_EXECUTING"):
                tickets.add((run.get("ticket_id") or "").strip().upper())
        for ticket in tickets - {""}:
            await run_blocking(approval_store.reject_plan, ticket, "system", reason)
            await run_store.mark_plan_rejected(ticket, reason)
    async with AsyncSessionLocal() as session:
        await session.execute(update(ApprovalRequest).where(
            ApprovalRequest.tenant_id == tenant_id, ApprovalRequest.status == "PENDING"
        ).values(status="SUPERSEDED"))
        await session.commit()
    return len(tickets - {""})


async def _reload(tenant_id: str) -> None:
    from app.services.approver_directory_service import approver_directory_service
    from app.services.tenant_connection_service import tenant_connection_service

    tenant_connection_service.mark_stale(tenant_id)
    approver_directory_service.forget(tenant_id)
    await tenant_connection_service.ensure_loaded(tenant_id)


async def save(tenant_id: str, user_id: str, new: NewConnection) -> int:
    """Stores a connection that has been checked. Returns how many waiting plans were discarded."""
    async with AsyncSessionLocal() as session:
        if new.provider == "salesforce":
            await _refuse_if_taken(session, tenant_id, new.account_id)
        row = await _find(session, tenant_id, new.provider)
        before = await _account_in_use(tenant_id, new.provider, row)
        changed = not same_account(new.provider, before, _account(new.provider, new.account_id, new.site_url))
        discarded = 0
        if changed:
            _refuse_if_busy(tenant_id)
            # Before the switch: if this fails, nothing has moved yet.
            discarded = await _discard_waiting_plans(tenant_id, new.provider)
        if not row:
            row = PlatformConnection(tenant_id=tenant_id, user_id=user_id, provider=new.provider)
            session.add(row)
        row.user_id = user_id
        row.auth_method = new.auth_method
        row.environment = new.environment
        row.instance_url = new.instance_url
        row.site_url = new.site_url
        row.external_org_id = new.account_id
        row.external_org_name = new.account_name
        row.external_account_email = new.account_email
        row.encrypted_access_token = encrypt_secret(new.access_token)
        row.encrypted_refresh_token = encrypt_secret(new.refresh_token)
        row.token_expires_at = utc_now() + timedelta(seconds=new.expires_in) if new.expires_in else None
        row.scopes = new.scopes
        row.status = "connected"
        row.last_error = None
        row.last_verified_at = utc_now()
        try:
            await session.commit()
        except IntegrityError:  # another workspace connected the same org at the same moment
            raise ConnectorError("This connection was changed at the same moment. Please try again.")
    await _reload(tenant_id)
    logger.info("Connected %s for %s.", new.provider, tenant_id)
    return discarded


async def _refuse_if_locked_out(session, tenant_id: str) -> None:
    """Without an org nobody can sign in through Salesforce, so an administrator needs a password."""
    admins = (await session.execute(select(User).where(
        User.tenant_id == tenant_id, User.is_active.is_(True), User.password_hash.is_not(None)))).scalars()
    if not any(u.role == "admin" for u in admins):
        raise ConnectorError(
            "Everyone here signs in with Salesforce, so disconnecting it would lock you all out. "
            "Add an administrator account with a password first."
        )


async def disconnect(tenant_id: str, provider: str) -> None:
    async with AsyncSessionLocal() as session:
        row = await _find(session, tenant_id, provider)
        if not row or row.status == "disconnected":
            return
        _refuse_if_busy(tenant_id)
        if provider == "salesforce" and tenant_id != DEFAULT_TENANT_ID:
            await _refuse_if_locked_out(session, tenant_id)
        before = await _account_in_use(tenant_id, provider, row)
        # The default tenant goes back to the org in .env, which may be a different one.
        after = await _env_account(provider) if tenant_id == DEFAULT_TENANT_ID else None
        if tenant_id == DEFAULT_TENANT_ID and not same_account(provider, before, after):
            await _discard_waiting_plans(tenant_id, provider)
        instance, token = row.instance_url, decrypt_secret(row.encrypted_refresh_token)
        row.status = "disconnected"
        row.encrypted_access_token = row.encrypted_refresh_token = None
        row.token_expires_at = row.last_error = None
        await session.commit()
    await _reload(tenant_id)

    if provider == "salesforce" and token and _SALESFORCE_HOST.match(_host(instance)):
        try:  # Atlassian has no equivalent; there the token is simply forgotten.
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                await client.post(f"{instance}/services/oauth2/revoke", data={"token": token})
        except Exception as e:
            logger.warning("Could not revoke the Salesforce token for %s: %s", tenant_id, type(e).__name__)


# -------------------------------------------------------------------- keeping it alive

def _error_code(res: Any) -> str:
    """The provider's short error code. Never the whole body."""
    try:
        body = res.json()
        body = body[0] if isinstance(body, list) and body else body
        return str(body.get("error") or body.get("errorCode") or "")[:60]
    except Exception:
        return ""


def renew(tenant_id: str, provider: str, used_token: Optional[str]) -> Optional[Tuple[str, str]]:
    """
    Swaps the refresh token for a new access token and returns (access token, instance URL).

    Blocking. The row stays locked meanwhile, because Atlassian replaces the refresh token on each
    use: two servers renewing at once would leave one holding a dead token. `used_token` is the
    one that stopped working; if the row already has another, someone else has just renewed it.
    """
    with SyncSessionLocal() as session:
        row = session.execute(select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant_id, PlatformConnection.provider == provider
        ).with_for_update()).scalar_one_or_none()
        if not row or row.status in ("disconnected", "expired"):
            return None
        current = decrypt_secret(row.encrypted_access_token)
        if current and current != used_token:
            return current, row.instance_url

        refresh = decrypt_secret(row.encrypted_refresh_token)
        if not refresh:
            return None
        try:
            if provider == "salesforce":
                if not _SALESFORCE_HOST.match(_host(row.instance_url)):
                    return None
                res = httpx.post(f"{row.instance_url}/services/oauth2/token", timeout=TIMEOUT, data={
                    "grant_type": "refresh_token", "refresh_token": refresh,
                    "client_id": settings.salesforce_oauth_client_id.strip(),
                    "client_secret": settings.salesforce_oauth_client_secret.strip(),
                })
            else:
                res = httpx.post(ATLASSIAN_TOKEN_URL, timeout=TIMEOUT, json={
                    "grant_type": "refresh_token", "refresh_token": refresh,
                    "client_id": settings.atlassian_client_id.strip(),
                    "client_secret": settings.atlassian_client_secret.strip(),
                })
        except httpx.HTTPError as e:
            logger.warning("Could not reach %s to renew the connection for %s: %s", provider, tenant_id, type(e).__name__)
            return None

        body = res.json() if res.status_code == 200 else {}
        if not body.get("access_token"):
            code = _error_code(res)
            logger.warning("%s refused to renew the connection for %s: HTTP %s %s", provider, tenant_id, res.status_code, code)
            if code == "invalid_grant":  # revoked or expired: only signing in again can fix it
                row.status = "expired"
                row.last_error = "Access was revoked or has expired. Connect again to restore it."
                session.commit()
            return None

        instance = row.instance_url
        if provider == "salesforce" and _SALESFORCE_HOST.match(_host(body.get("instance_url"))):
            instance = body["instance_url"].rstrip("/")
        row.instance_url = instance
        row.encrypted_access_token = encrypt_secret(body["access_token"])
        if body.get("refresh_token"):
            row.encrypted_refresh_token = encrypt_secret(body["refresh_token"])
        if body.get("expires_in"):
            row.token_expires_at = utc_now() + timedelta(seconds=int(body["expires_in"]))
        row.status, row.last_error, row.last_verified_at = "connected", None, utc_now()
        session.commit()
        logger.info("Renewed the %s connection for %s.", provider, tenant_id)
        return body["access_token"], instance
