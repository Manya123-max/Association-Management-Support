"""
External Platform Connectors Router
Manages OAuth 2.0 Web Server redirections, API token fallback, connection health probes,
and encrypted connector persistence for Salesforce, Jira Cloud, and GitHub.
"""

import base64
from datetime import datetime
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Dict, Any, List, Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import settings
from app.core.auth import get_current_user, get_current_tenant_id, require_role
from app.core.crypto import encrypt_secret, decrypt_secret
from app.core.tenant_context import is_default_tenant, set_current_tenant
from app.db.session import AsyncSessionLocal
from app.models.db_models import PlatformConnection, PlatformOAuthGrant, GitHubInstallation, utc_now
from app.services.approval_store import approval_store
from app.services.github_auth_service import github_auth_service
from app.services.jira_service import jira_service
from app.services.job_queue_service import job_queue_service
from app.services.platform_connection_service import (
    expected_salesforce_org,
    expiry_from,
    platform_connection_service,
    same_salesforce_org,
    site_host,
)
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("nexusops.connectors_api")
router = APIRouter(prefix="/connectors", tags=["Platform Connectors"])

# In-memory fallback CSRF OAuth state store when Redis is unavailable
_MEM_OAUTH_STATES: Dict[str, Dict[str, Any]] = {}
OAUTH_STATE_TTL_SECONDS = 600
CONNECTOR_STATE_COOKIE = "oauth_connector_state"


def _set_connector_state_cookie(response: Response, state: str) -> None:
    response.set_cookie(
        key=CONNECTOR_STATE_COOKIE,
        value=state,
        max_age=OAUTH_STATE_TTL_SECONDS,
        httponly=True,
        secure=settings.cookie_is_secure,
        samesite="lax",
        path="/",
    )


def _matches_connector_state_cookie(request: Request, state: Optional[str]) -> bool:
    cookie_val = (request.cookies.get(CONNECTOR_STATE_COOKIE) or "").strip() if request else ""
    return bool(cookie_val and state and hmac.compare_digest(cookie_val, state))


async def _store_oauth_state(state: str, payload: Dict[str, Any]) -> None:
    serialized = json.dumps(payload)
    redis_client = await job_queue_service._get_redis()
    if redis_client:
        try:
            await redis_client.set(f"oauth:state:{state}", serialized, ex=OAUTH_STATE_TTL_SECONDS)
            return
        except Exception as e:
            logger.warning(f"[Connectors] Redis state store fallback triggered: {e}")

    _MEM_OAUTH_STATES[state] = {
        "payload": payload,
        "expires_at": time.time() + OAUTH_STATE_TTL_SECONDS,
    }


async def _read_oauth_state(state: str, *, consume: bool) -> Optional[Dict[str, Any]]:
    if not state:
        return None
    redis_client = await job_queue_service._get_redis()
    if redis_client:
        try:
            key = f"oauth:state:{state}"
            # GETDEL so two requests cannot both spend the same state.
            raw = await (redis_client.getdel(key) if consume else redis_client.get(key))
            if raw:
                return json.loads(raw)
        except Exception as e:
            logger.warning(f"[Connectors] Redis state read warning: {e}")

    entry = _MEM_OAUTH_STATES.pop(state, None) if consume else _MEM_OAUTH_STATES.get(state)
    if not entry:
        return None
    if entry["expires_at"] < time.time():
        return None
    return entry["payload"]


async def _consume_oauth_state(state: str) -> Optional[Dict[str, Any]]:
    return await _read_oauth_state(state, consume=True)


def _sf_redirect_uri() -> str:
    return settings.resolved_sf_redirect_uri


def _jira_redirect_uri() -> str:
    return settings.resolved_jira_redirect_uri


def _profile_redirect(
    provider: str, status_str: str, message: Optional[str] = None, **extra: str
) -> RedirectResponse:
    params = {"connected": provider, "status": status_str, **extra}
    if message:
        params["message"] = message[:240]
    target = f"{settings.ams_public_url.rstrip('/')}/profile?{urlencode(params)}"
    resp = RedirectResponse(url=target, status_code=302)
    resp.delete_cookie(CONNECTOR_STATE_COOKIE, path="/")
    return resp


def _connection_name(conn: PlatformConnection) -> str:
    return conn.label or conn.external_org_name or site_host(conn.site_url or conn.instance_url) or conn.provider


def _connection_view(conn: PlatformConnection) -> Dict[str, Any]:
    """Safe metadata for one saved connection. Never includes tokens."""
    return {
        "id": conn.id,
        "provider": conn.provider,
        "name": _connection_name(conn),
        "label": conn.label,
        "status": conn.status,
        "connected": conn.status == "connected",
        "is_default": bool(conn.is_default),
        "auth_method": conn.auth_method,
        "environment": conn.environment,
        "instance_url": conn.site_url or conn.instance_url,
        "external_org_id": conn.external_org_id,
        "external_org_name": conn.external_org_name,
        "external_account_email": conn.external_account_email,
        "last_error": conn.last_error,
        "last_verified_at": conn.last_verified_at.isoformat() if conn.last_verified_at else None,
    }


async def _require_idle() -> None:
    """Changing the org under a running ticket could finish its work in the wrong org."""
    busy = await platform_connection_service.tickets_in_progress()
    if busy:
        noun = "ticket is" if busy == 1 else "tickets are"
        raise HTTPException(status_code=409, detail=f"{busy} {noun} being processed. Try again when the work finishes.")


def _require_provider_role(provider: str, current_user: Dict[str, Any]) -> None:
    if provider == "salesforce" and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only administrators may change Salesforce connections.")


def _env_available(provider: str) -> bool:
    if not is_default_tenant():
        return False
    if provider == "salesforce":
        return bool(
            (settings.sf_client_id and settings.sf_client_secret) or (settings.sf_username and settings.sf_password)
        )
    return bool(settings.jira_base_url and settings.jira_user_email and settings.jira_api_token)


class JiraSitesRequest(BaseModel):
    cloud_ids: List[str] = Field(..., min_length=1, max_length=50)


class DefaultConnectionRequest(BaseModel):
    connection_id: Optional[str] = Field(default=None, description="Saved connection to use, or null for .env")


class ConnectionLabelRequest(BaseModel):
    label: str = Field(default="", max_length=120)


class JiraTokenConnectRequest(BaseModel):
    site_url: str = Field(..., description="Jira Cloud site URL e.g. https://your-team.atlassian.net")
    email: str = Field(..., description="Atlassian account email")
    api_token: str = Field(..., min_length=4, description="Jira Cloud API token")


class SalesforceOrgChangeRequest(BaseModel):
    new_org_id: str = Field(..., min_length=15, max_length=32, description="Target Salesforce 15/18-char Organization ID")
    reason: Optional[str] = Field(default=None, description="Justification for changing the pinned Salesforce org")


class SalesforceOrgChangeApproveRequest(BaseModel):
    new_org_id: str = Field(..., min_length=15, max_length=32)
    plan_hash: str = Field(..., min_length=32)


@router.get("", response_model=Dict[str, Any])
async def list_platform_connectors(
    current_user: Dict[str, Any] = Depends(get_current_user),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Returns safe status metadata (without secrets) for Salesforce, Jira Cloud, and GitHub connectors."""
    async with AsyncSessionLocal() as session:
        saved = await platform_connection_service.list_for(session, tenant_id)
        db_conns = {row.provider: row for row in saved if row.is_default}

        gh_stmt = select(GitHubInstallation).where(
            GitHubInstallation.tenant_id == tenant_id,
            GitHubInstallation.is_active == True,  # noqa: E712
        )
        gh_res = await session.execute(gh_stmt)
        gh_installations = gh_res.scalars().all()

    # 1. Salesforce summary
    sf_row = db_conns.get("salesforce")
    sf_oauth_ready = bool((settings.sf_client_id or "").strip() and (settings.sf_client_secret or "").strip())
    if sf_row:
        sf_card = {
            "provider": "salesforce",
            "display_name": "Salesforce CRM",
            "status": sf_row.status,
            "connected": sf_row.status == "connected",
            "source": "oauth_connection",
            "auth_method": sf_row.auth_method,
            "environment": sf_row.environment,
            "instance_url": sf_row.instance_url,
            "external_org_id": sf_row.external_org_id,
            "external_org_name": _connection_name(sf_row),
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
            "environment": "sandbox" if env_configured and "test" in (settings.sf_domain or "").lower() else "cloud",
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
    jira_oauth_ready = bool(
        (getattr(settings, "atlassian_client_id", "") or "").strip()
        and (getattr(settings, "atlassian_client_secret", "") or "").strip()
    )
    if jira_row:
        jira_card = {
            "provider": "jira",
            "display_name": "Jira Cloud (Atlassian)",
            "status": jira_row.status,
            "connected": jira_row.status == "connected",
            "source": f"{jira_row.auth_method}_connection",
            "auth_method": jira_row.auth_method,
            "environment": jira_row.environment,
            "instance_url": jira_row.site_url or jira_row.instance_url,
            "external_org_id": jira_row.external_org_id,
            "external_org_name": _connection_name(jira_row),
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

    for card in (sf_card, jira_card):
        card["connections"] = [_connection_view(row) for row in saved if row.provider == card["provider"]]
        card["env_available"] = _env_available(card["provider"])

    return {
        "tenant_id": tenant_id,
        "connectors": [sf_card, jira_card, gh_card],
    }


def _normalize_salesforce_login_host(org_domain: Optional[str], clean_env: str) -> str:
    """Validates an optional Salesforce My Domain host to prevent open redirects or SSRF."""
    default_host = "test.salesforce.com" if clean_env == "sandbox" else "login.salesforce.com"
    if not org_domain or not org_domain.strip():
        return default_host
    raw = org_domain.strip().lower()
    if raw.startswith("https://"):
        raw = raw[len("https://"):]
    elif raw.startswith("http://"):
        raw = raw[len("http://"):]
    host = raw.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
    if not host or "@" in host or ":" in host:
        raise HTTPException(
            status_code=400,
            detail="Enter a valid Salesforce domain (e.g. yourcompany.my.salesforce.com).",
        )
    import re
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
        raise HTTPException(
            status_code=400,
            detail="Enter a valid Salesforce domain (e.g. yourcompany.my.salesforce.com).",
        )
    allowed_suffixes = (".salesforce.com", ".force.com")
    if not any(host.endswith(suffix) for suffix in allowed_suffixes):
        raise HTTPException(
            status_code=400,
            detail="Org address must be a Salesforce domain (*.my.salesforce.com or *.salesforce.com).",
        )
    return host


@router.get("/salesforce/authorize", response_model=Dict[str, Any])
async def get_salesforce_authorize_url(
    response: Response,
    env: str = Query(default="sandbox", description="Target Salesforce org environment: sandbox or production"),
    connection_id: Optional[str] = Query(default=None, description="Saved org to sign in to again"),
    org_domain: Optional[str] = Query(default=None, description="Optional custom Salesforce My Domain (e.g. yourcompany.my.salesforce.com)"),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Generates a CSRF-protected Salesforce OAuth 2.0 Web Server authorization URL (admin only)."""
    client_id = (settings.sf_client_id or "").strip()
    client_secret = (settings.sf_client_secret or "").strip()
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=400,
            detail="Salesforce Connected App credentials (SF_CLIENT_ID / SF_CLIENT_SECRET) are not configured on the backend.",
        )

    if connection_id:
        async with AsyncSessionLocal() as session:
            saved = await platform_connection_service.get(session, tenant_id, connection_id)
        if not saved or saved.provider != "salesforce":
            raise HTTPException(status_code=404, detail="Saved Salesforce org not found.")
        env = saved.environment

    clean_env = "production" if env.lower() in ("prod", "production", "live") else "sandbox"
    login_host = _normalize_salesforce_login_host(org_domain, clean_env)
    state = secrets.token_urlsafe(32)
    code_verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).decode().rstrip("=")
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode()).digest()
    ).decode().rstrip("=")
    await _store_oauth_state(
        state,
        {
            "provider": "salesforce",
            "tenant_id": tenant_id,
            "user_id": current_user.get("id") or "usr_admin_01",
            "user_role": current_user.get("role"),
            "env": clean_env,
            "login_host": login_host,
            "connection_id": connection_id,
            "code_verifier": code_verifier,
        },
    )

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": _sf_redirect_uri(),
        "scope": "api refresh_token id",
        "state": state,
        "prompt": "login consent",
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    authorize_url = f"https://{login_host}/services/oauth2/authorize?{urlencode(params)}"
    _set_connector_state_cookie(response, state)
    return {
        "provider": "salesforce",
        "environment": clean_env,
        "authorize_url": authorize_url,
        "redirect_uri": _sf_redirect_uri(),
    }


@router.post("/salesforce/request-org-change", response_model=Dict[str, Any])
async def request_salesforce_org_change(
    payload: SalesforceOrgChangeRequest,
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Stages an approval request to add another Salesforce org. A second admin must approve it."""
    new_org_id = payload.new_org_id.strip()
    async with AsyncSessionLocal() as session:
        default = await platform_connection_service.get_default(session, tenant_id, "salesforce")
        old_org_id = expected_salesforce_org() or (
            default.external_org_id if default else None
        )

    org_change_key = f"SFDC-ORG-CHANGE-{tenant_id.upper()}"
    plan_data = {
        "family": "connector_org_pin",
        "old_org_id": old_org_id,
        "new_org_id": new_org_id,
        "reason": payload.reason or "Add another Salesforce org",
        "requester_id": current_user.get("id"),
        "requester_email": current_user.get("email"),
        "operations": [{"op": "change_salesforce_org", "old_org_id": old_org_id, "new_org_id": new_org_id}],
    }
    plan_hash = approval_store.stage_pending_plan(org_change_key, plan_data)
    return {
        "ticket_id": org_change_key,
        "plan_hash": plan_hash,
        "old_org_id": old_org_id,
        "new_org_id": new_org_id,
        "status": "PENDING_APPROVAL",
    }


@router.get("/salesforce/org-request", response_model=Dict[str, Any])
async def get_salesforce_org_request(
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """The request to add a Salesforce org that is waiting for approval or sign-in, if any."""
    key = f"SFDC-ORG-CHANGE-{tenant_id.upper()}"
    staged = approval_store.get_pending_plan(key)
    if not staged:
        return {"request": None}
    approval = approval_store.get_approval(key, staged.get("plan_hash"))
    approved = bool(approval and not approval.get("used") and float(approval.get("expires_at") or 0) > time.time())
    mine = current_user.get("id") == staged.get("requester_id") or (
        (current_user.get("email") or "").lower() == (staged.get("requester_email") or "").lower()
    )
    return {
        "request": {
            "new_org_id": staged.get("new_org_id"),
            "reason": staged.get("reason"),
            "requester_email": staged.get("requester_email"),
            "plan_hash": staged.get("plan_hash"),
            "approved": approved,
            "can_approve": not approved and not mine,
        }
    }


@router.post("/salesforce/approve-org-change", response_model=Dict[str, Any])
async def approve_salesforce_org_change(
    payload: SalesforceOrgChangeApproveRequest,
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Approves a pending Salesforce org change request (requires a different admin from the requester)."""
    org_change_key = f"SFDC-ORG-CHANGE-{tenant_id.upper()}"
    staged = approval_store.get_pending_plan(org_change_key)
    if not staged or staged.get("new_org_id") != payload.new_org_id.strip():
        raise HTTPException(status_code=404, detail="No matching pending Salesforce org-change request found.")

    appr = approval_store.record_approval(
        issue_key=org_change_key,
        reviewer_id=current_user.get("id") or "",
        reviewer_email=current_user.get("email") or "",
        client_plan_hash=payload.plan_hash,
        ttl_seconds=3600,
    )
    return {
        "status": "APPROVED",
        "ticket_id": org_change_key,
        "new_org_id": payload.new_org_id.strip(),
        "approval_id": appr.get("approval_id"),
        "plan_hash": appr.get("plan_hash"),
    }


@router.get("/salesforce/callback")
async def salesforce_oauth_callback(
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    error_description: Optional[str] = Query(default=None),
):
    """Handles Salesforce OAuth 2.0 redirect callback, validates admin/org pin, and stores encrypted connection."""
    if error:
        resp = _profile_redirect("salesforce", "error", error_description or error)
        resp.delete_cookie(CONNECTOR_STATE_COOKIE, path="/")
        return resp

    if not _matches_connector_state_cookie(request, state):
        resp = _profile_redirect("salesforce", "error", "OAuth browser session state mismatch. Please retry from the same browser.")
        resp.delete_cookie(CONNECTOR_STATE_COOKIE, path="/")
        return resp

    state_data = await _consume_oauth_state(state or "")
    if not state_data or state_data.get("provider") != "salesforce":
        return _profile_redirect("salesforce", "error", "Invalid or expired OAuth state token.")
    # The company that started the sign-in, from the server's own record of it.
    set_current_tenant(state_data["tenant_id"])
    if state_data.get("user_role") != "admin":
        return _profile_redirect("salesforce", "error", "Only administrators may connect or replace Salesforce.")
    if not code:
        return _profile_redirect("salesforce", "error", "Missing Salesforce authorization code.")

    env_name = state_data.get("env", "sandbox")
    token_host = state_data.get("login_host") or ("test.salesforce.com" if env_name == "sandbox" else "login.salesforce.com")
    token_url = f"https://{token_host}/services/oauth2/token"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            token_payload = {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": settings.sf_client_id.strip(),
                "client_secret": settings.sf_client_secret.strip(),
                "redirect_uri": _sf_redirect_uri(),
            }
            if state_data.get("code_verifier"):
                token_payload["code_verifier"] = state_data["code_verifier"]
            token_res = await client.post(
                token_url,
                data=token_payload,
            )
            if token_res.status_code != 200:
                detail = token_res.json().get("error_description") or token_res.text
                return _profile_redirect("salesforce", "error", f"Token exchange failed: {detail}")

            token_body = token_res.json()
            access_token = token_body.get("access_token")
            refresh_token = token_body.get("refresh_token")
            instance_url = token_body.get("instance_url")
            identity_url = token_body.get("id")
            scopes = (token_body.get("scope") or "api refresh_token id").split()

            org_id = None
            ext_email = None
            org_name = None
            if identity_url and access_token:
                id_res = await client.get(
                    identity_url,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if id_res.status_code == 200:
                    id_json = id_res.json()
                    org_id = id_json.get("organization_id")
                    ext_email = id_json.get("email") or id_json.get("username")

                # The identity's display_name is the person, so the org's own name is read separately.
                if instance_url:
                    org_res = await client.get(
                        f"{instance_url}/services/data/v60.0/query?{urlencode({'q': 'SELECT Name FROM Organization'})}",
                        headers={"Authorization": f"Bearer {access_token}"},
                    )
                    if org_res.status_code == 200:
                        records = org_res.json().get("records") or []
                        org_name = records[0].get("Name") if records else None

        if not org_id:
            return _profile_redirect("salesforce", "error", "Could not verify Salesforce Organization ID.")

        tenant_id = state_data["tenant_id"]
        user_id = state_data["user_id"]
        org_change_key = f"SFDC-ORG-CHANGE-{tenant_id.upper()}"
        consumed_org_change = False

        async with AsyncSessionLocal() as session:
            saved = await platform_connection_service.list_for(session, tenant_id, "salesforce")
            conn = next((c for c in saved if same_salesforce_org(c.external_org_id, org_id)), None)

            wanted_id = state_data.get("connection_id")
            if wanted_id and (conn is None or conn.id != wanted_id):
                return _profile_redirect(
                    "salesforce", "error", f"You signed in to a different org ({org_id}). Nothing was changed."
                )

            env_pin = expected_salesforce_org()
            if env_pin and not same_salesforce_org(org_id, env_pin):
                return _profile_redirect(
                    "salesforce", "error", f"SF_EXPECTED_ORG_ID only allows org {env_pin}; got {org_id}."
                )

            # The first org is accepted. Any further one needs a second admin's approval.
            if saved and conn is None:
                staged = approval_store.get_pending_plan(org_change_key)
                appr = approval_store.get_approval(org_change_key, staged.get("plan_hash") if staged else None)
                is_approved = bool(
                    staged
                    and appr
                    and appr.get("status") == "APPROVED"
                    and not appr.get("used")
                    and float(appr.get("expires_at") or 0) > time.time()
                    and staged.get("plan_hash")
                    and appr.get("plan_hash") == staged.get("plan_hash")
                    and (org_change_key, staged.get("plan_hash")) not in approval_store._used_hashes
                    and same_salesforce_org(staged.get("new_org_id"), org_id)
                )
                if not is_approved:
                    logger.warning(f"[Connectors] Blocked unapproved Salesforce org {org_id} for {tenant_id}.")
                    return _profile_redirect(
                        "salesforce", "error", f"Org {org_id} is new here. Another admin must approve it first."
                    )
                consumed_org_change = True

            values = {
                "auth_method": "oauth2",
                "environment": env_name,
                "instance_url": instance_url,
                "external_org_id": org_id,
                "external_account_email": ext_email,
                "encrypted_access_token": encrypt_secret(access_token),
                "scopes": scopes,
            }
            if org_name:
                values["external_org_name"] = org_name
            if refresh_token:
                values["encrypted_refresh_token"] = encrypt_secret(refresh_token)
            conn = await platform_connection_service.upsert(
                session,
                tenant_id=tenant_id,
                user_id=user_id,
                provider="salesforce",
                existing=conn,
                values=values,
            )
            await session.commit()
            if conn.is_default:
                await platform_connection_service.activate(session, conn)
            message = _saved_message([conn])

        if consumed_org_change:
            approval_store.mark_execution_result(
                org_change_key,
                verified=True,
                exec_result={"new_org_id": org_id},
            )

        return _profile_redirect("salesforce", "success", message)
    except Exception as e:
        logger.error(f"[Connectors] Salesforce OAuth callback failed: {e}")
        return _profile_redirect("salesforce", "error", str(e))


def _saved_message(conns: List[PlatformConnection]) -> str:
    names = ", ".join(_connection_name(c) for c in conns)
    default = next((c for c in conns if c.is_default), None)
    if default:
        return f"Saved {names}. Tickets use {_connection_name(default)}."
    return f"Saved {names}. Tickets still use the current default."


def _jira_api_base(cloud_id: str) -> str:
    return f"https://api.atlassian.com/ex/jira/{cloud_id}"


def _jira_sites(resources: Any) -> List[Dict[str, Any]]:
    """Unique Jira sites from Atlassian's list, which can also hold other products on the same site."""
    sites: Dict[str, Dict[str, Any]] = {}
    for item in resources if isinstance(resources, list) else []:
        scopes = item.get("scopes") or []
        if not item.get("id") or (scopes and not any("jira" in scope for scope in scopes)):
            continue
        url = (item.get("url") or "").rstrip("/")
        sites[item["id"]] = {"id": item["id"], "url": url, "name": item.get("name") or site_host(url) or "Jira Cloud"}
    return list(sites.values())


def _is_site(conn: PlatformConnection, site: Dict[str, Any]) -> bool:
    if conn.external_org_id == site["id"]:
        return True
    return bool(site["url"]) and site_host(conn.site_url) == site_host(site["url"])


async def _save_jira_sites(pending: Dict[str, Any], chosen: List[Dict[str, Any]]) -> List[PlatformConnection]:
    """Saves the chosen sites of one Atlassian sign-in, sharing a single stored token pair."""
    tenant_id = pending["tenant_id"]
    async with AsyncSessionLocal() as session:
        grant = await platform_connection_service.save_grant(
            session,
            tenant_id=tenant_id,
            provider="jira",
            account_id=pending["account_id"],
            access_token=decrypt_secret(pending["access_token"]) or "",
            refresh_token=decrypt_secret(pending["refresh_token"]),
            expires_at=datetime.fromisoformat(pending["expires_at"]) if pending["expires_at"] else None,
        )
        saved = await platform_connection_service.list_for(session, tenant_id, "jira")
        result = []
        for site in chosen:
            conn = await platform_connection_service.upsert(
                session,
                tenant_id=tenant_id,
                user_id=pending["user_id"],
                provider="jira",
                existing=next((c for c in saved if _is_site(c, site)), None),
                values={
                    "auth_method": "oauth2",
                    "environment": "cloud",
                    "instance_url": _jira_api_base(site["id"]),
                    "site_url": site["url"] or None,
                    "external_org_id": site["id"],
                    "external_org_name": site["name"],
                    "external_account_email": pending["email"],
                    "oauth_grant_id": grant.id,
                    "encrypted_access_token": None,
                    "encrypted_refresh_token": None,
                    "token_expires_at": None,
                    "scopes": pending["scopes"],
                },
            )
            result.append(conn)
        await session.commit()
        default = next((c for c in result if c.is_default), None) or await platform_connection_service.get_default(
            session, tenant_id, "jira"
        )
        if default:
            await platform_connection_service.activate(session, default)
        return result


async def _pending_jira_sites(selection: str, current_user: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
    pending = await _read_oauth_state(selection, consume=False)
    if (
        not pending
        or pending.get("provider") != "jira_sites"
        or pending.get("tenant_id") != tenant_id
        or pending.get("user_id") != (current_user.get("id") or "usr_admin_01")
    ):
        raise HTTPException(status_code=404, detail="This Jira sign-in has expired. Connect again.")
    return pending


@router.get("/jira/sites/{selection}", response_model=Dict[str, Any])
async def list_jira_sites_to_save(
    selection: str,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """The sites a finished Atlassian sign-in can save."""
    pending = await _pending_jira_sites(selection, current_user, tenant_id)
    async with AsyncSessionLocal() as session:
        saved = await platform_connection_service.list_for(session, tenant_id, "jira")
    return {
        "email": pending["email"],
        "sites": [{**site, "already_saved": any(_is_site(c, site) for c in saved)} for site in pending["sites"]],
    }


@router.post("/jira/sites/{selection}", response_model=Dict[str, Any])
async def save_jira_sites(
    selection: str,
    payload: JiraSitesRequest,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Saves the sites the user picked after signing in to Atlassian."""
    pending = await _pending_jira_sites(selection, current_user, tenant_id)
    chosen = [site for site in pending["sites"] if site["id"] in payload.cloud_ids]
    if len(chosen) != len(set(payload.cloud_ids)):
        raise HTTPException(status_code=400, detail="Choose only sites from this sign-in.")
    if not await _consume_oauth_state(selection):
        raise HTTPException(status_code=404, detail="This Jira sign-in has expired. Connect again.")
    conns = await _save_jira_sites(pending, chosen)
    return {"message": _saved_message(conns), "connections": [_connection_view(c) for c in conns]}


@router.get("/jira/authorize", response_model=Dict[str, Any])
async def get_jira_authorize_url(
    response: Response,
    connection_id: Optional[str] = Query(default=None, description="Saved site to sign in to again"),
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Generates a CSRF-protected Atlassian OAuth 2.0 (3LO) authorization URL for browser redirection."""
    client_id = (getattr(settings, "atlassian_client_id", "") or "").strip()
    client_secret = (getattr(settings, "atlassian_client_secret", "") or "").strip()
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=400,
            detail="Atlassian OAuth 2.0 credentials (ATLASSIAN_CLIENT_ID / ATLASSIAN_CLIENT_SECRET) are not configured. Use the API Token connector or configure Atlassian OAuth in .env.",
        )

    if connection_id:
        async with AsyncSessionLocal() as session:
            saved = await platform_connection_service.get(session, tenant_id, connection_id)
        if not saved or saved.provider != "jira":
            raise HTTPException(status_code=404, detail="Saved Jira site not found.")

    state = secrets.token_urlsafe(32)
    await _store_oauth_state(
        state,
        {
            "provider": "jira",
            "tenant_id": tenant_id,
            "user_id": current_user.get("id") or "usr_admin_01",
            "connection_id": connection_id,
        },
    )

    params = {
        "audience": "api.atlassian.com",
        "client_id": client_id,
        "scope": "read:jira-work write:jira-work read:jira-user offline_access",
        "redirect_uri": _jira_redirect_uri(),
        "state": state,
        "response_type": "code",
        "prompt": "consent",
    }
    authorize_url = f"https://auth.atlassian.com/authorize?{urlencode(params)}"
    _set_connector_state_cookie(response, state)
    return {
        "provider": "jira",
        "authorize_url": authorize_url,
        "redirect_uri": _jira_redirect_uri(),
    }


@router.get("/jira/callback")
async def jira_oauth_callback(
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
    error_description: Optional[str] = Query(default=None),
):
    """Handles Atlassian 3LO OAuth callback, resolves Jira cloud site, and saves encrypted tokens."""
    if error:
        resp = _profile_redirect("jira", "error", error_description or error)
        resp.delete_cookie(CONNECTOR_STATE_COOKIE, path="/")
        return resp

    if not _matches_connector_state_cookie(request, state):
        resp = _profile_redirect("jira", "error", "OAuth browser session state mismatch. Please retry from the same browser.")
        resp.delete_cookie(CONNECTOR_STATE_COOKIE, path="/")
        return resp

    state_data = await _consume_oauth_state(state or "")
    if not state_data or state_data.get("provider") != "jira":
        return _profile_redirect("jira", "error", "Invalid or expired OAuth state token.")
    # The company that started the sign-in, from the server's own record of it.
    set_current_tenant(state_data["tenant_id"])
    if not code:
        return _profile_redirect("jira", "error", "Missing Atlassian authorization code.")

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            token_res = await client.post(
                "https://auth.atlassian.com/oauth/token",
                json={
                    "grant_type": "authorization_code",
                    "client_id": settings.atlassian_client_id.strip(),
                    "client_secret": settings.atlassian_client_secret.strip(),
                    "code": code,
                    "redirect_uri": _jira_redirect_uri(),
                },
            )
            if token_res.status_code != 200:
                return _profile_redirect("jira", "error", f"Atlassian token exchange failed: {token_res.text}")

            token_body = token_res.json()
            access_token = token_body.get("access_token")
            refresh_token = token_body.get("refresh_token")
            scopes = (token_body.get("scope") or "").split()

            res_list = await client.get(
                "https://api.atlassian.com/oauth/token/accessible-resources",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            resources = res_list.json() if res_list.status_code == 200 else []
            sites = _jira_sites(resources)
            if not sites:
                return _profile_redirect("jira", "error", "This Atlassian account gave access to no Jira site.")

            account: Dict[str, Any] = {}
            for site in sites:
                me_res = await client.get(
                    f"{_jira_api_base(site['id'])}/rest/api/3/myself",
                    headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                )
                if me_res.status_code == 200:
                    account = me_res.json()
                    break
            if not account.get("accountId"):
                return _profile_redirect("jira", "error", "Could not read the Atlassian account for this sign-in.")

        expires_at = expiry_from(token_body)
        pending = {
            "provider": "jira_sites",
            "tenant_id": state_data["tenant_id"],
            "user_id": state_data["user_id"],
            "account_id": account["accountId"],
            "email": account.get("emailAddress"),
            "sites": sites,
            "scopes": scopes,
            "access_token": encrypt_secret(access_token),
            "refresh_token": encrypt_secret(refresh_token),
            "expires_at": expires_at.isoformat() if expires_at else None,
        }

        wanted_id = state_data.get("connection_id")
        if wanted_id:
            async with AsyncSessionLocal() as session:
                wanted = await platform_connection_service.get(session, state_data["tenant_id"], wanted_id)
            chosen = [site for site in sites if wanted and _is_site(wanted, site)]
            if not chosen:
                return _profile_redirect(
                    "jira", "error", "This sign-in has no access to the site you are reconnecting. Nothing was changed."
                )
        elif len(sites) == 1:
            chosen = sites
        else:
            # Atlassian lists every site this account has granted, so the user says which to save.
            selection = secrets.token_urlsafe(32)
            await _store_oauth_state(selection, pending)
            return _profile_redirect("jira", "select_site", selection=selection)

        saved_sites = await _save_jira_sites(pending, chosen)
        return _profile_redirect("jira", "success", _saved_message(saved_sites))
    except Exception as e:
        logger.error(f"[Connectors] Jira OAuth callback failed: {e}")
        return _profile_redirect("jira", "error", str(e))


@router.post("/jira/token", response_model=Dict[str, Any])
async def connect_jira_with_token(
    payload: JiraTokenConnectRequest,
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Validates and saves a Jira Cloud site URL + email + API token connection encrypted at rest."""
    site_url = payload.site_url.strip().rstrip("/")
    if not site_url.startswith("https://"):
        raise HTTPException(status_code=400, detail="Jira Site URL must begin with https://")

    auth_str = f"{payload.email.strip()}:{payload.api_token.strip()}"
    encoded = base64.b64encode(auth_str.encode("utf-8")).decode("utf-8")

    async with httpx.AsyncClient(timeout=12.0) as client:
        me_res = await client.get(
            f"{site_url}/rest/api/3/myself",
            headers={
                "Authorization": f"Basic {encoded}",
                "Accept": "application/json",
            },
        )
    if me_res.status_code != 200:
        raise HTTPException(
            status_code=400,
            detail=f"Jira authentication check failed (HTTP {me_res.status_code}). Verify Site URL, email, and API token.",
        )

    me_data = me_res.json()
    host = site_host(site_url)
    async with AsyncSessionLocal() as session:
        saved = await platform_connection_service.list_for(session, tenant_id, "jira")
        existing = next((c for c in saved if host in (site_host(c.site_url), c.external_org_id)), None)
        conn = await platform_connection_service.upsert(
            session,
            tenant_id=tenant_id,
            user_id=current_user.get("id") or "usr_admin_01",
            provider="jira",
            existing=existing,
            values={
                "auth_method": "api_token",
                "environment": "cloud",
                "instance_url": site_url,
                "site_url": site_url,
                "external_org_id": (existing.external_org_id if existing else None) or host,
                "external_org_name": (existing.external_org_name if existing else None) or host,
                # Basic auth needs the address that was typed; Jira may hide or change the profile one.
                "external_account_email": payload.email.strip(),
                "oauth_grant_id": None,
                "encrypted_access_token": encrypt_secret(payload.api_token.strip()),
                "encrypted_refresh_token": None,
                "token_expires_at": None,
                "scopes": ["read:jira-work", "write:jira-work"],
            },
        )
        await session.commit()
        if conn.is_default:
            await platform_connection_service.activate(session, conn)
        message = _saved_message([conn])

    return {
        "success": True,
        "provider": "jira",
        "message": message,
        "instance_url": site_url,
        "account_name": me_data.get("displayName"),
        "email": me_data.get("emailAddress") or payload.email.strip(),
    }


def _record_health(conn: PlatformConnection, result: Dict[str, Any]) -> None:
    ok = bool(result.get("connected"))
    if ok:
        conn.last_verified_at = utc_now()
    conn.status = "connected" if ok else "error"
    conn.last_error = None if ok else str(result.get("error") or result.get("error_detail") or "Check failed")[:500]


async def _saved_connection(session, tenant_id: str, connection_id: str) -> PlatformConnection:
    conn = await platform_connection_service.get(session, tenant_id, connection_id)
    if not conn:
        raise HTTPException(status_code=404, detail="Saved connection not found.")
    return conn


@router.post("/connections/{connection_id}/test", response_model=Dict[str, Any])
async def test_saved_connection(
    connection_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Checks one saved org or site without changing which one tickets use."""
    async with AsyncSessionLocal() as session:
        conn = await _saved_connection(session, tenant_id, connection_id)
        if conn.status == "disconnected":
            raise HTTPException(status_code=409, detail="This connection is signed out. Reconnect it first.")
        result = await platform_connection_service.probe(session, conn)
    # A new session: the check may have renewed and saved the tokens itself.
    async with AsyncSessionLocal() as session:
        conn = await _saved_connection(session, tenant_id, connection_id)
        _record_health(conn, result)
        await session.commit()
        return {"provider": conn.provider, "connected": bool(result.get("connected")), "health": result}


@router.patch("/connections/{connection_id}", response_model=Dict[str, Any])
async def rename_saved_connection(
    connection_id: str,
    payload: ConnectionLabelRequest,
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Sets the name shown for a saved connection. An empty name goes back to the org or site name."""
    async with AsyncSessionLocal() as session:
        conn = await _saved_connection(session, tenant_id, connection_id)
        _require_provider_role(conn.provider, current_user)
        conn.label = payload.label.strip() or None
        await session.commit()
        return _connection_view(conn)


@router.delete("/connections/{connection_id}", response_model=Dict[str, Any])
async def disconnect_saved_connection(
    connection_id: str,
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Deletes the stored credentials of one saved connection."""
    async with AsyncSessionLocal() as session:
        conn = await _saved_connection(session, tenant_id, connection_id)
        _require_provider_role(conn.provider, current_user)
        return await _disconnect(session, conn)


async def _disconnect(session, conn: PlatformConnection) -> Dict[str, Any]:
    provider, was_default, grant_id = conn.provider, conn.is_default, conn.oauth_grant_id
    if was_default:
        await _require_idle()
    if provider == "salesforce":
        # The row stays so this org can return without approval, and a different one still needs it.
        conn.status = "disconnected"
        conn.is_default = False
        conn.encrypted_access_token = None
        conn.encrypted_refresh_token = None
        conn.updated_at = utc_now()
    else:
        await session.delete(conn)
    await session.flush()
    if grant_id:
        still_used = (
            await session.execute(select(PlatformConnection.id).where(PlatformConnection.oauth_grant_id == grant_id))
        ).first()
        grant = None if still_used else await session.get(PlatformOAuthGrant, grant_id)
        if grant:
            await session.delete(grant)
    await session.commit()
    if was_default:
        platform_connection_service.deactivate(provider)
    return {"success": True, "provider": provider, "status": "disconnected"}


@router.post("/{provider}/default", response_model=Dict[str, Any])
async def set_default_connection(
    provider: str,
    payload: DefaultConnectionRequest,
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Chooses the org or site that every ticket uses."""
    prov = provider.lower().strip()
    if prov not in ("salesforce", "jira"):
        raise HTTPException(status_code=404, detail=f"Unknown connector provider '{provider}'.")
    _require_provider_role(prov, current_user)

    async with AsyncSessionLocal() as session:
        conn = None
        if payload.connection_id:
            conn = await _saved_connection(session, tenant_id, payload.connection_id)
            if conn.provider != prov:
                raise HTTPException(status_code=404, detail="Saved connection not found.")
            if conn.status != "connected":
                raise HTTPException(status_code=409, detail="Reconnect this connection before making it the default.")
        elif not _env_available(prov):
            raise HTTPException(status_code=409, detail="No .env credentials are configured to fall back to.")

        await _require_idle()
        await platform_connection_service.set_default(session, tenant_id, prov, conn)
        if conn is None:
            await session.commit()
            platform_connection_service.deactivate(prov)
        else:
            if not await platform_connection_service.activate(session, conn):
                await session.rollback()
                raise HTTPException(status_code=409, detail="This connection could not be loaded. Reconnect it.")
            await session.commit()
        # A site that was idle may hold an expired token; renew it before the next ticket.
        await platform_connection_service.sync_runtime()
        logger.info(f"[Connectors] {current_user.get('email')} set the default {prov} connection to {payload.connection_id or '.env'}.")
        return {"success": True, "provider": prov, "connection_id": payload.connection_id}


@router.post("/{provider}/test", response_model=Dict[str, Any])
async def test_platform_connector(
    provider: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Tests live connectivity for salesforce, jira, or github and updates last_verified_at if persisted."""
    prov = provider.lower().strip()
    if prov == "salesforce":
        import asyncio
        result = await asyncio.to_thread(salesforce_service.test_connection)
        ok = bool(result.get("connected"))
    elif prov == "jira":
        result = await jira_service.test_connection()
        ok = bool(result.get("connected"))
    elif prov == "github":
        async with AsyncSessionLocal() as session:
            stmt = select(GitHubInstallation).where(
                GitHubInstallation.tenant_id == tenant_id,
                GitHubInstallation.is_active == True,  # noqa: E712
            )
            res = await session.execute(stmt)
            installs = res.scalars().all()
        ok = len(installs) > 0 and github_auth_service.is_configured()
        result = {
            "connected": ok,
            "status": "connected" if ok else "disconnected",
            "installations_count": len(installs),
        }
    else:
        raise HTTPException(status_code=404, detail=f"Unknown connector provider '{provider}'.")

    async with AsyncSessionLocal() as session:
        conn = await platform_connection_service.get_default(session, tenant_id, prov)
        if conn:
            _record_health(conn, result)
            await session.commit()

    return {"provider": prov, "connected": ok, "health": result}


@router.delete("/{provider}", response_model=Dict[str, Any])
async def disconnect_platform_connector(
    provider: str,
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"])),
    tenant_id: str = Depends(get_current_tenant_id),
):
    """Disconnects a persisted OAuth/token connector and clears stored credentials."""
    prov = provider.lower().strip()
    if prov not in ("salesforce", "jira"):
        raise HTTPException(status_code=400, detail="Use /integrations to manage GitHub App installations.")
    if prov == "salesforce" and current_user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only administrators may disconnect Salesforce.")

    async with AsyncSessionLocal() as session:
        conn = await platform_connection_service.get_default(session, tenant_id, prov)
        if conn:
            return await _disconnect(session, conn)
    return {"success": True, "provider": prov, "status": "disconnected"}
