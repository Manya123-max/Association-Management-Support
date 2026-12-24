"""
External Platform Connectors Router
Manages OAuth 2.0 Web Server redirections, API token fallback, connection health probes,
and encrypted connector persistence for Salesforce, Jira Cloud, and GitHub.
"""

import logging
import secrets
from typing import Any, Awaitable, Callable, Dict, Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import settings
from app.core import oauth_state
from app.core.auth import get_current_user, get_current_tenant_id, require_role
from app.core.blocking import run_blocking
from app.db.session import AsyncSessionLocal
from app.models.db_models import PlatformConnection, GitHubInstallation, utc_now
from app.services import connector_oauth_service
from app.services.connector_oauth_service import ConnectorError, NewConnection
from app.services.github_auth_service import github_auth_service
from app.services.jira_service import jira_service
from app.services.job_queue_service import job_queue_service
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("nexusops.connectors_api")
router = APIRouter(prefix="/connectors", tags=["Platform Connectors"])


def _sf_redirect_uri() -> str:
    configured = (getattr(settings, "sf_redirect_uri", "") or "").strip()
    if configured:
        return configured
    return f"{settings.ams_public_url.rstrip('/')}/api/v1/connectors/salesforce/callback"


def _jira_redirect_uri() -> str:
    configured = (getattr(settings, "jira_redirect_uri", "") or "").strip()
    if configured:
        return configured
    return f"{settings.ams_public_url.rstrip('/')}/api/v1/connectors/jira/callback"


def _profile_redirect(provider: str, status_str: str, message: Optional[str] = None) -> RedirectResponse:
    params = {"connected": provider, "status": status_str}
    if message:
        params["message"] = message[:240]
    target = f"{settings.ams_public_url.rstrip('/')}/profile?{urlencode(params)}"
    return RedirectResponse(url=target, status_code=302)


class JiraTokenConnectRequest(BaseModel):
    site_url: str = Field(..., description="Jira Cloud site URL e.g. https://your-team.atlassian.net")
    email: str = Field(..., description="Atlassian account email")
    api_token: str = Field(..., min_length=4, description="Jira Cloud API token")


@router.get("", response_model=Dict[str, Any])
async def list_platform_connectors(
    current_user: Dict[str, Any] = Depends(get_current_user),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Returns safe status metadata (without secrets) for Salesforce, Jira Cloud, and GitHub connectors."""
    async with AsyncSessionLocal() as session:
        stmt = select(PlatformConnection).where(PlatformConnection.tenant_id == tenant_id)
        res = await session.execute(stmt)
        db_conns = {row.provider: row for row in res.scalars().all()}

        gh_stmt = select(GitHubInstallation).where(
            GitHubInstallation.tenant_id == tenant_id,
            GitHubInstallation.is_active == True,  # noqa: E712
        )
        gh_res = await session.execute(gh_stmt)
        gh_installations = gh_res.scalars().all()

    # 1. Salesforce summary
    sf_row = db_conns.get("salesforce")
    sf_oauth_ready = connector_oauth_service.salesforce_ready()
    if sf_row and sf_row.status != "disconnected":
        sf_card = {
            "provider": "salesforce",
            "display_name": "Salesforce CRM",
            "status": sf_row.status,
            "connected": sf_row.status == "connected",
            "needs_reconnect": sf_row.status != "connected",
            "last_error": sf_row.last_error,
            "source": "oauth_connection",
            "auth_method": sf_row.auth_method,
            "environment": sf_row.environment,
            "instance_url": sf_row.site_url or sf_row.instance_url,
            "external_org_id": sf_row.external_org_id,
            "external_org_name": sf_row.external_org_name,
            "external_account_email": sf_row.external_account_email,
            "scopes": sf_row.scopes or [],
            "last_verified_at": sf_row.last_verified_at.isoformat() if sf_row.last_verified_at else None,
            "oauth_ready": sf_oauth_ready,
            "redirect_uri": _sf_redirect_uri(),
        }
    else:
        env_configured = salesforce_service.is_configured()
        sf_card = {
            "provider": "salesforce",
            "display_name": "Salesforce CRM",
            "status": "connected_env" if env_configured else "disconnected",
            "connected": env_configured,
            "source": "environment_config" if env_configured else "none",
            "auth_method": "env_credentials" if env_configured else "oauth2",
            "environment": "sandbox" if "test" in (settings.sf_domain or "").lower() else "cloud",
            "instance_url": salesforce_service.base_lightning_url if env_configured else None,
            "external_org_id": None,
            "external_org_name": "Default Configured Org" if env_configured else None,
            "external_account_email": (settings.sf_username or None) if env_configured else None,
            "scopes": ["api", "refresh_token", "id"] if env_configured else [],
            "last_verified_at": None,
            "oauth_ready": sf_oauth_ready,
            "redirect_uri": _sf_redirect_uri(),
        }

    # 2. Jira Cloud summary
    jira_row = db_conns.get("jira")
    jira_oauth_ready = connector_oauth_service.jira_oauth_ready()
    if jira_row and jira_row.status != "disconnected":
        jira_card = {
            "provider": "jira",
            "display_name": "Jira Cloud (Atlassian)",
            "status": jira_row.status,
            "connected": jira_row.status == "connected",
            "needs_reconnect": jira_row.status != "connected",
            "last_error": jira_row.last_error,
            "source": f"{jira_row.auth_method}_connection",
            "auth_method": jira_row.auth_method,
            "environment": jira_row.environment,
            "instance_url": jira_row.site_url or jira_row.instance_url,
            "external_org_id": jira_row.external_org_id,
            "external_org_name": jira_row.external_org_name,
            "external_account_email": jira_row.external_account_email,
            "scopes": jira_row.scopes or [],
            "last_verified_at": jira_row.last_verified_at.isoformat() if jira_row.last_verified_at else None,
            "oauth_ready": jira_oauth_ready,
            "redirect_uri": _jira_redirect_uri(),
        }
    else:
        jira_env_ready = jira_service.is_configured()
        jira_card = {
            "provider": "jira",
            "display_name": "Jira Cloud (Atlassian)",
            "status": "connected_env" if jira_env_ready else "disconnected",
            "connected": jira_env_ready,
            "source": "environment_config" if jira_env_ready else "none",
            "auth_method": "api_token" if jira_env_ready else "oauth2",
            "environment": "cloud",
            "instance_url": jira_service.base_url if jira_env_ready else None,
            "external_org_id": None,
            "external_org_name": jira_service.project_key if jira_env_ready else None,
            "external_account_email": jira_service.user_email if jira_env_ready else None,
            "scopes": ["read:jira-work", "write:jira-work"] if jira_env_ready else [],
            "last_verified_at": None,
            "oauth_ready": jira_oauth_ready,
            "redirect_uri": _jira_redirect_uri(),
        }

    # 3. GitHub summary (derived from existing GitHubInstallation table)
    gh_connected = len(gh_installations) > 0
    first_gh = gh_installations[0] if gh_installations else None
    gh_slug = getattr(settings, "github_app_slug", "ams-code-engineering")
    gh_card = {
        "provider": "github",
        "display_name": "GitHub App",
        "status": "connected" if gh_connected else "disconnected",
        "connected": gh_connected,
        "source": "github_app" if gh_connected else "none",
        "auth_method": "github_app_jwt",
        "environment": "cloud",
        "instance_url": f"https://github.com/{first_gh.account_login}" if first_gh else None,
        "external_org_id": str(first_gh.installation_id) if first_gh else None,
        "external_org_name": first_gh.account_login if first_gh else None,
        "external_account_email": None,
        "scopes": ["contents:read", "pull_requests:write"] if gh_connected else [],
        "last_verified_at": first_gh.updated_at.isoformat() if first_gh and first_gh.updated_at else None,
        "oauth_ready": github_auth_service.is_configured(),
        "install_url": f"https://github.com/apps/{gh_slug}/installations/new?state={tenant_id}",
    }

    return {
        "tenant_id": tenant_id,
        "connectors": [sf_card, jira_card, gh_card],
    }


async def _start(response: Response, provider: str, tenant_id: str, user: Dict[str, Any], **extra: Any) -> str:
    """
    Remembers this attempt and returns its state value.

    The cookie ties it to this browser. Without that, someone could start connecting their own
    workspace and send the link to another company's admin, whose org would then be attached to it.
    """
    return await oauth_state.begin(
        response, f"connect_{provider}", "/api/v1/connectors",
        {"provider": provider, "tenant_id": tenant_id, "user_id": user["id"], **extra},
    )


async def _attempt(request: Request, provider: str, state: Optional[str]) -> Dict[str, Any]:
    try:
        data = await oauth_state.finish(request, f"connect_{provider}", state)
    except oauth_state.WrongBrowser:
        logger.warning("[Connectors] A %s sign-in came back in a different browser.", provider)
        raise ConnectorError("Please finish connecting in the same browser you started in.")
    if not data:
        raise ConnectorError("This connection attempt has expired or was already used. Please start again.")
    return data


async def _finish(
    request: Request, provider: str, state: Optional[str], code: Optional[str], error: Optional[str],
    connect: Callable[[Dict[str, Any], str], Awaitable[NewConnection]],
) -> RedirectResponse:
    """Always returns to the console, with a message that is safe to put in an address."""
    try:
        attempt = await _attempt(request, provider, state)
        if error or not code:
            logger.info("[Connectors] %s sign-in was not completed: %s", provider, (error or "no code")[:60])
            denied = error == "access_denied"
            raise ConnectorError("Access was not granted, so nothing was connected." if denied
                                 else "The sign-in was not completed. Please try again.")
        new = await connect(attempt, code)
        discarded = await connector_oauth_service.save(attempt["tenant_id"], attempt["user_id"], new)
        message = f"Connected to {new.account_name or new.site_url}."
        if discarded:
            message += f" {discarded} waiting plan(s) made for the previous one were discarded."
        return _profile_redirect(provider, "success", message)
    except ConnectorError as e:
        return _profile_redirect(provider, "error", str(e))
    except Exception as e:
        logger.error("[Connectors] %s callback failed: %s", provider, type(e).__name__, exc_info=True)
        return _profile_redirect(provider, "error", "Something went wrong while connecting. Please try again.")


@router.get("/salesforce/authorize", response_model=Dict[str, Any])
async def get_salesforce_authorize_url(
    response: Response,
    env: str = Query(default="sandbox", description="sandbox or production; not used when my_domain is given"),
    my_domain: Optional[str] = Query(default=None, max_length=255, description="The org's own My Domain address"),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Where to send the admin's browser to connect their Salesforce org."""
    if not connector_oauth_service.salesforce_ready():
        raise HTTPException(status_code=400, detail="Connecting Salesforce is not set up on this server yet.")
    try:
        host = connector_oauth_service.salesforce_login_host(env, my_domain)
    except ConnectorError as e:
        raise HTTPException(status_code=400, detail=str(e))
    verifier = secrets.token_urlsafe(64)
    state = await _start(response, "salesforce", tenant_id, current_user, host=host, verifier=verifier)
    return {
        "provider": "salesforce",
        "authorize_url": connector_oauth_service.salesforce_authorize_url(host, state, verifier, _sf_redirect_uri()),
        "redirect_uri": _sf_redirect_uri(),
    }


@router.get("/salesforce/callback")
async def salesforce_oauth_callback(
    request: Request, code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None
):
    """Salesforce sends the admin's browser back here."""
    return await _finish(
        request, "salesforce", state, code, error,
        lambda attempt, c: connector_oauth_service.finish_salesforce(
            c, attempt["verifier"], attempt["host"], _sf_redirect_uri()
        ),
    )


@router.get("/jira/authorize", response_model=Dict[str, Any])
async def get_jira_authorize_url(
    response: Response,
    site_url: Optional[str] = Query(default=None, max_length=255, description="Which site, if the account has several"),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Where to send the admin's browser to connect their Jira site."""
    if not connector_oauth_service.jira_oauth_ready():
        raise HTTPException(
            status_code=400,
            detail="Signing in to Jira is not set up on this server yet. Connect with an API token instead.",
        )
    try:
        site = connector_oauth_service.jira_site(site_url) if site_url and site_url.strip() else None
    except ConnectorError as e:
        raise HTTPException(status_code=400, detail=str(e))
    state = await _start(response, "jira", tenant_id, current_user, site=site)
    return {
        "provider": "jira",
        "authorize_url": connector_oauth_service.jira_authorize_url(state, _jira_redirect_uri()),
        "redirect_uri": _jira_redirect_uri(),
    }


@router.get("/jira/callback")
async def jira_oauth_callback(
    request: Request, code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None
):
    """Atlassian sends the admin's browser back here."""
    return await _finish(
        request, "jira", state, code, error,
        lambda attempt, c: connector_oauth_service.finish_jira(c, attempt.get("site"), _jira_redirect_uri()),
    )


@router.post("/jira/token", response_model=Dict[str, Any])
async def connect_jira_with_token(
    payload: JiraTokenConnectRequest,
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Connects a Jira Cloud site with an account's API token, once Jira has accepted it."""
    try:
        new, me = await connector_oauth_service.check_jira_token(payload.site_url, payload.email, payload.api_token)
        discarded = await connector_oauth_service.save(tenant_id, current_user["id"], new)
    except ConnectorError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Jira could not be reached. Please try again.")
    return {
        "success": True,
        "provider": "jira",
        "instance_url": new.site_url,
        "account_name": me.get("displayName"),
        "email": new.account_email,
        "discarded_plans": discarded,
    }


@router.post("/{provider}/test", response_model=Dict[str, Any])
async def test_platform_connector(
    provider: str,
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Makes one live read-only call and records the result."""
    prov = provider.lower().strip()
    if prov == "github":
        async with AsyncSessionLocal() as session:
            installs = (await session.execute(select(GitHubInstallation).where(
                GitHubInstallation.tenant_id == tenant_id,
                GitHubInstallation.is_active == True,  # noqa: E712
            ))).scalars().all()
        ok = len(installs) > 0 and github_auth_service.is_configured()
        return {"provider": prov, "connected": ok, "error": None if ok else "The GitHub App is not installed."}
    if prov == "salesforce":
        result = await run_blocking(salesforce_service.test_connection)
    elif prov == "jira":
        result = await jira_service.test_connection()
    else:
        raise HTTPException(status_code=404, detail=f"Unknown connector provider '{provider}'.")

    ok = bool(result.get("connected"))
    problem = None if ok else f"{'Salesforce' if prov == 'salesforce' else 'Jira'} did not accept the connection."
    async with AsyncSessionLocal() as session:
        conn = (await session.execute(select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant_id,
            PlatformConnection.provider == prov,
            PlatformConnection.status != "disconnected",
        ))).scalar_one_or_none()
        if conn and ok:
            conn.status, conn.last_error, conn.last_verified_at = "connected", None, utc_now()
        elif conn and conn.status == "expired":
            problem = conn.last_error  # already known to need a new sign-in
        elif conn:
            conn.status, conn.last_error = "error", problem
        elif not ok and not (salesforce_service if prov == "salesforce" else jira_service).is_configured():
            problem = "Not connected yet."
        await session.commit()
    if not ok:
        logger.warning("[Connectors] %s check failed for %s: %s", prov, tenant_id,
                       result.get("sf_error") or result.get("status_code") or result.get("status"))
    return {"provider": prov, "connected": ok, "error": problem}


@router.delete("/{provider}", response_model=Dict[str, Any])
async def disconnect_platform_connector(
    provider: str,
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Forgets the stored credentials, and withdraws them at Salesforce."""
    prov = provider.lower().strip()
    if prov not in ("salesforce", "jira"):
        raise HTTPException(status_code=400, detail="Use /integrations to manage GitHub App installations.")
    try:
        await connector_oauth_service.disconnect(tenant_id, prov)
    except ConnectorError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"success": True, "provider": prov, "status": "disconnected"}
