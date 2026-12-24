"""
External Platform Connectors Router
Manages OAuth 2.0 Web Server redirections, API token fallback, connection health probes,
and encrypted connector persistence for Salesforce, Jira Cloud, and GitHub.
"""

import base64
import hmac
import json
import logging
import secrets
import time
import uuid
from typing import Dict, Any, Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.config import settings
from app.core.auth import get_current_user, get_current_tenant_id, require_role
from app.core.crypto import encrypt_secret, decrypt_secret
from app.db.session import AsyncSessionLocal
from app.models.db_models import PlatformConnection, GitHubInstallation, utc_now
from app.services.approval_store import approval_store
from app.services.github_auth_service import github_auth_service
from app.services.jira_service import jira_service
from app.services.job_queue_service import job_queue_service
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


async def _consume_oauth_state(state: str) -> Optional[Dict[str, Any]]:
    if not state:
        return None
    redis_client = await job_queue_service._get_redis()
    if redis_client:
        try:
            key = f"oauth:state:{state}"
            raw = await redis_client.get(key)
            if raw:
                await redis_client.delete(key)
                return json.loads(raw)
        except Exception as e:
            logger.warning(f"[Connectors] Redis state read warning: {e}")

    entry = _MEM_OAUTH_STATES.pop(state, None)
    if not entry:
        return None
    if entry["expires_at"] < time.time():
        return None
    return entry["payload"]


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
    resp = RedirectResponse(url=target, status_code=302)
    resp.delete_cookie(CONNECTOR_STATE_COOKIE, path="/")
    return resp


async def restore_active_runtime_connectors(tenant_id: str = "tenant_default") -> None:
    """Loads persisted DB connector tokens into runtime services on backend startup."""
    try:
        async with AsyncSessionLocal() as session:
            stmt = select(PlatformConnection).where(
                PlatformConnection.tenant_id == tenant_id,
                PlatformConnection.status == "connected",
            )
            res = await session.execute(stmt)
            rows = res.scalars().all()
            for row in rows:
                token = decrypt_secret(row.encrypted_access_token)
                refresh_tok = decrypt_secret(row.encrypted_refresh_token)
                if not token:
                    continue
                if row.provider == "salesforce" and row.instance_url:
                    expected_org = (getattr(settings, "sf_expected_org_id", "") or "").strip()
                    if expected_org and row.external_org_id and row.external_org_id != expected_org:
                        logger.warning(
                            f"[Connectors] Refusing Salesforce restore for {tenant_id}: org {row.external_org_id} does not match pinned {expected_org}."
                        )
                        continue
                    try:
                        sf_env = row.environment if row.environment in ("sandbox", "production") else None
                        salesforce_service.set_runtime_oauth(
                            row.instance_url,
                            token,
                            refresh_token=refresh_tok,
                            env=sf_env,
                            tenant_id=tenant_id,
                        )
                        if row.external_org_id:
                            salesforce_service.set_connected_org_metadata(org_id=row.external_org_id)
                        logger.info(f"[Connectors] Restored runtime Salesforce OAuth connection for {tenant_id}.")
                    except Exception as sf_err:
                        logger.warning(f"[Connectors] Could not restore Salesforce runtime session: {sf_err}")
                elif row.provider == "jira" and row.instance_url:
                    auth_type = "bearer" if row.auth_method == "oauth2" else "basic"
                    jira_service.set_runtime_credentials(
                        base_url=row.instance_url,
                        token=token,
                        email=row.external_account_email,
                        auth_type=auth_type,
                        refresh_token=refresh_tok,
                        tenant_id=tenant_id,
                    )
                    logger.info(f"[Connectors] Restored runtime Jira connection ({row.auth_method}) for {tenant_id}.")
    except Exception as e:
        logger.warning(f"[Connectors] Startup runtime connector restore skipped: {e}")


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
    sf_oauth_ready = bool((settings.sf_client_id or "").strip() and (settings.sf_client_secret or "").strip())
    if sf_row and sf_row.status == "connected":
        sf_card = {
            "provider": "salesforce",
            "display_name": "Salesforce CRM",
            "status": "connected",
            "connected": True,
            "source": "oauth_connection",
            "auth_method": sf_row.auth_method,
            "environment": sf_row.environment,
            "instance_url": sf_row.instance_url,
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
            "external_account_email": settings.sf_username or None,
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
    if jira_row and jira_row.status == "connected":
        jira_card = {
            "provider": "jira",
            "display_name": "Jira Cloud (Atlassian)",
            "status": "connected",
            "connected": True,
            "source": f"{jira_row.auth_method}_connection",
            "auth_method": jira_row.auth_method,
            "environment": jira_row.environment,
            "instance_url": jira_row.instance_url,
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


@router.get("/salesforce/authorize", response_model=Dict[str, Any])
async def get_salesforce_authorize_url(
    response: Response,
    env: str = Query(default="sandbox", description="Target Salesforce org environment: sandbox or production"),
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

    clean_env = "production" if env.lower() in ("prod", "production", "live") else "sandbox"
    login_host = "test.salesforce.com" if clean_env == "sandbox" else "login.salesforce.com"
    state = secrets.token_urlsafe(32)
    await _store_oauth_state(
        state,
        {
            "provider": "salesforce",
            "tenant_id": tenant_id,
            "user_id": current_user.get("id") or "usr_admin_01",
            "user_role": current_user.get("role"),
            "env": clean_env,
        },
    )

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": _sf_redirect_uri(),
        "scope": "api refresh_token id",
        "state": state,
        "prompt": "login consent",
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
    """Stages an approval request before replacing the tenant's pinned Salesforce Organization ID."""
    new_org_id = payload.new_org_id.strip()
    async with AsyncSessionLocal() as session:
        stmt = select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant_id,
            PlatformConnection.provider == "salesforce",
        )
        conn = (await session.execute(stmt)).scalar_one_or_none()
        old_org_id = (getattr(settings, "sf_expected_org_id", "") or "").strip() or (
            conn.external_org_id if conn else None
        )

    org_change_key = f"SFDC-ORG-CHANGE-{tenant_id.upper()}"
    plan_data = {
        "family": "connector_org_pin",
        "old_org_id": old_org_id,
        "new_org_id": new_org_id,
        "reason": payload.reason or "Change pinned Salesforce org",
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
    if state_data.get("user_role") != "admin":
        return _profile_redirect("salesforce", "error", "Only administrators may connect or replace Salesforce.")
    if not code:
        return _profile_redirect("salesforce", "error", "Missing Salesforce authorization code.")

    env_name = state_data.get("env", "sandbox")
    token_host = "test.salesforce.com" if env_name == "sandbox" else "login.salesforce.com"
    token_url = f"https://{token_host}/services/oauth2/token"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            token_res = await client.post(
                token_url,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": settings.sf_client_id.strip(),
                    "client_secret": settings.sf_client_secret.strip(),
                    "redirect_uri": _sf_redirect_uri(),
                },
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
                    org_name = id_json.get("display_name")

        if not org_id:
            return _profile_redirect("salesforce", "error", "Could not verify Salesforce Organization ID.")

        tenant_id = state_data["tenant_id"]
        user_id = state_data["user_id"]
        org_change_key = f"SFDC-ORG-CHANGE-{tenant_id.upper()}"
        consumed_org_change = False

        async with AsyncSessionLocal() as session:
            stmt = select(PlatformConnection).where(
                PlatformConnection.tenant_id == tenant_id,
                PlatformConnection.provider == "salesforce",
            )
            res = await session.execute(stmt)
            conn = res.scalar_one_or_none()

            pinned_org_id = (getattr(settings, "sf_expected_org_id", "") or "").strip() or (
                conn.external_org_id if conn else None
            )
            if pinned_org_id and org_id != pinned_org_id:
                staged = approval_store.get_pending_plan(org_change_key)
                appr = approval_store.get_approval(org_change_key, staged.get("plan_hash") if staged else None)
                is_approved_swap = bool(
                    staged
                    and appr
                    and appr.get("status") == "APPROVED"
                    and not appr.get("used")
                    and float(appr.get("expires_at") or 0) > time.time()
                    and staged.get("plan_hash")
                    and appr.get("plan_hash") == staged.get("plan_hash")
                    and (org_change_key, staged.get("plan_hash")) not in approval_store._used_hashes
                    and staged.get("new_org_id") == org_id
                    and (not getattr(settings, "sf_expected_org_id", "").strip())
                )
                if not is_approved_swap:
                    if conn:
                        conn.last_error = f"Blocked unapproved org change from {pinned_org_id} to {org_id}."
                        await session.commit()
                    return _profile_redirect(
                        "salesforce",
                        "error",
                        f"Salesforce org mismatch: pinned org is {pinned_org_id}, got {org_id}. Approval required to change.",
                    )
                consumed_org_change = True

            if not conn:
                conn = PlatformConnection(
                    id=str(uuid.uuid4()),
                    tenant_id=tenant_id,
                    user_id=user_id,
                    provider="salesforce",
                )
                session.add(conn)

            conn.user_id = user_id
            conn.auth_method = "oauth2"
            conn.environment = env_name
            conn.instance_url = instance_url
            conn.external_org_id = org_id
            conn.external_org_name = org_name
            conn.external_account_email = ext_email
            conn.encrypted_access_token = encrypt_secret(access_token)
            if refresh_token:
                conn.encrypted_refresh_token = encrypt_secret(refresh_token)
            conn.scopes = scopes
            conn.status = "connected"
            conn.last_error = None
            conn.last_verified_at = utc_now()
            conn.updated_at = utc_now()
            await session.commit()

        if consumed_org_change:
            approval_store.mark_execution_result(
                org_change_key,
                verified=True,
                exec_result={"new_org_id": org_id},
            )

        if instance_url and access_token:
            salesforce_service.set_runtime_oauth(
                instance_url,
                access_token,
                refresh_token=refresh_token,
                env=env_name,
                tenant_id=tenant_id,
            )
            salesforce_service.set_connected_org_metadata(org_id=org_id)

        return _profile_redirect("salesforce", "success", "Salesforce connected successfully.")
    except Exception as e:
        logger.error(f"[Connectors] Salesforce OAuth callback failed: {e}")
        return _profile_redirect("salesforce", "error", str(e))


@router.get("/jira/authorize", response_model=Dict[str, Any])
async def get_jira_authorize_url(
    response: Response,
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

    state = secrets.token_urlsafe(32)
    await _store_oauth_state(
        state,
        {
            "provider": "jira",
            "tenant_id": tenant_id,
            "user_id": current_user.get("id") or "usr_admin_01",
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
            site = resources[0] if resources else {}
            cloud_id = site.get("id")
            site_url = site.get("url") or f"https://api.atlassian.com/ex/jira/{cloud_id}"
            site_name = site.get("name") or "Atlassian Jira Cloud"

            api_base = f"https://api.atlassian.com/ex/jira/{cloud_id}" if cloud_id else site_url
            me_res = await client.get(
                f"{api_base}/rest/api/3/myself",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            ext_email = me_res.json().get("emailAddress") if me_res.status_code == 200 else None

        tenant_id = state_data["tenant_id"]
        user_id = state_data["user_id"]

        async with AsyncSessionLocal() as session:
            stmt = select(PlatformConnection).where(
                PlatformConnection.tenant_id == tenant_id,
                PlatformConnection.provider == "jira",
            )
            res = await session.execute(stmt)
            conn = res.scalar_one_or_none()
            if not conn:
                conn = PlatformConnection(
                    id=str(uuid.uuid4()),
                    tenant_id=tenant_id,
                    user_id=user_id,
                    provider="jira",
                )
                session.add(conn)

            conn.user_id = user_id
            conn.auth_method = "oauth2"
            conn.environment = "cloud"
            conn.instance_url = api_base
            conn.external_org_id = cloud_id
            conn.external_org_name = site_name
            conn.external_account_email = ext_email
            conn.encrypted_access_token = encrypt_secret(access_token)
            if refresh_token:
                conn.encrypted_refresh_token = encrypt_secret(refresh_token)
            conn.scopes = scopes
            conn.status = "connected"
            conn.last_error = None
            conn.last_verified_at = utc_now()
            conn.updated_at = utc_now()
            await session.commit()

        jira_service.set_runtime_credentials(
            base_url=api_base,
            token=access_token,
            email=ext_email,
            auth_type="bearer",
            refresh_token=refresh_token,
            tenant_id=tenant_id,
        )
        return _profile_redirect("jira", "success", f"Connected to {site_name}.")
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
    async with AsyncSessionLocal() as session:
        stmt = select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant_id,
            PlatformConnection.provider == "jira",
        )
        res = await session.execute(stmt)
        conn = res.scalar_one_or_none()
        if not conn:
            conn = PlatformConnection(
                id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                user_id=current_user.get("id") or "usr_admin_01",
                provider="jira",
            )
            session.add(conn)

        conn.user_id = current_user.get("id") or "usr_admin_01"
        conn.auth_method = "api_token"
        conn.environment = "cloud"
        conn.instance_url = site_url
        conn.external_org_id = me_data.get("accountId")
        conn.external_org_name = site_url.replace("https://", "")
        conn.external_account_email = me_data.get("emailAddress") or payload.email.strip()
        conn.encrypted_access_token = encrypt_secret(payload.api_token.strip())
        conn.encrypted_refresh_token = None
        conn.scopes = ["read:jira-work", "write:jira-work"]
        conn.status = "connected"
        conn.last_error = None
        conn.last_verified_at = utc_now()
        conn.updated_at = utc_now()
        await session.commit()

    jira_service.set_runtime_credentials(
        base_url=site_url,
        token=payload.api_token.strip(),
        email=payload.email.strip(),
        auth_type="basic",
    )
    return {
        "success": True,
        "provider": "jira",
        "instance_url": site_url,
        "account_name": me_data.get("displayName"),
        "email": me_data.get("emailAddress") or payload.email.strip(),
    }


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
        stmt = select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant_id,
            PlatformConnection.provider == prov,
        )
        res = await session.execute(stmt)
        conn = res.scalar_one_or_none()
        if conn:
            conn.last_verified_at = utc_now()
            conn.status = "connected" if ok else "error"
            conn.last_error = None if ok else str(result.get("error") or result.get("error_detail") or "Check failed")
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
        stmt = select(PlatformConnection).where(
            PlatformConnection.tenant_id == tenant_id,
            PlatformConnection.provider == prov,
        )
        res = await session.execute(stmt)
        conn = res.scalar_one_or_none()
        if conn:
            conn.status = "disconnected"
            conn.encrypted_access_token = None
            conn.encrypted_refresh_token = None
            conn.updated_at = utc_now()
            await session.commit()

    if prov == "salesforce":
        salesforce_service.clear_runtime_oauth()
    elif prov == "jira":
        jira_service.clear_runtime_credentials()

    return {"success": True, "provider": prov, "status": "disconnected"}
