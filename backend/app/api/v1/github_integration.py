import logging
import secrets
from typing import Dict, Any, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.db.session import AsyncSessionLocal
from app.core.auth import get_current_tenant_id, require_role
from app.core.tenant_context import set_current_tenant
from app.api.v1.connectors import (
    CONNECTOR_STATE_COOKIE,
    _consume_oauth_state,
    _matches_connector_state_cookie,
    _read_oauth_state,
    _set_connector_state_cookie,
    _store_oauth_state,
)
from app.services.github_link_service import GitHubLinkError, github_link_service
from app.config import settings
from app.services.github_auth_service import (
    github_auth_service,
    GitHubCredentialsError,
    GitHubInstallationError
)
from app.services.github_service import github_service
from app.services.tenant_repository_service import (
    tenant_repository_service,
    CrossTenantAccessError
)

logger = logging.getLogger("github_integration_api")
router = APIRouter(prefix="/github", tags=["GitHub App Integration"])


# --- Schemas ---

class GitHubStatusResponse(BaseModel):
    configured: bool
    app_id_configured: bool
    private_key_configured: bool
    webhook_secret_configured: bool
    app_slug: str
    ams_public_url: str
    setup_url: str
    user_auth_ready: bool = False
    may_link_by_number: bool = False
    setup_instructions: Optional[str] = None


class GitHubSetupUrlResponse(BaseModel):
    install_url: str
    app_slug: str
    tenant_id: str


class GitHubInstallationCallbackRequest(BaseModel):
    installation_id: int = Field(..., description="GitHub App numeric installation ID")
    setup_action: Optional[str] = Field("install", description="'install', 'update', or 'request'")
    state: Optional[str] = Field(None, description="Tenant ID passed during setup")


# --- Endpoints ---

@router.get("/status", response_model=GitHubStatusResponse)
async def get_github_integration_status(
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Returns the operational configuration status of the GitHub App integration.
    Safe endpoint: Never exposes secrets or private key material.
    """
    has_app_id = bool(getattr(settings, "github_app_id", "").strip())
    has_webhook_secret = bool(getattr(settings, "github_webhook_secret", "").strip())
    has_private_key = False

    try:
        has_private_key = bool(github_auth_service.get_private_key_pem())
    except Exception:
        has_private_key = False

    is_ready = has_app_id and has_private_key
    slug = getattr(settings, "github_app_slug", "ams-code-engineering")
    public_url = getattr(settings, "ams_public_url", "http://localhost:3001")

    instructions = None
    if not is_ready:
        instructions = (
            "GitHub App integration is unconfigured. Set GITHUB_APP_ID and provide either "
            "GITHUB_APP_PRIVATE_KEY or GITHUB_APP_PRIVATE_KEY_PATH (pointing to a valid .pem file) in .env."
        )

    setup_url = f"{public_url.rstrip('/')}/integrations"

    return GitHubStatusResponse(
        configured=is_ready,
        app_id_configured=has_app_id,
        private_key_configured=has_private_key,
        webhook_secret_configured=has_webhook_secret,
        app_slug=slug,
        ams_public_url=public_url,
        setup_url=setup_url,
        user_auth_ready=settings.github_user_auth_ready,
        may_link_by_number=await github_link_service.may_link_by_number(),
        setup_instructions=instructions
    )


@router.get("/setup-url", response_model=GitHubSetupUrlResponse)
async def get_github_setup_url(
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Returns the official GitHub App installation URL with state parameter bound to tenant ID.
    Redirecting the user or tenant administrator to this URL initiates the GitHub App installation flow.
    """
    slug = getattr(settings, "github_app_slug", "ams-code-engineering").strip()
    install_url = f"https://github.com/apps/{slug}/installations/new?state={tenant_id}"
    return GitHubSetupUrlResponse(
        install_url=install_url,
        app_slug=slug,
        tenant_id=tenant_id
    )


@router.get("/available-installations")
async def list_available_installations(
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Lists all GitHub installations for this App discovered directly from GitHub via App JWT.
    Compares against tenant's database to indicate which are already connected.
    """
    if not github_auth_service.is_configured():
        return {"configured": False, "installations": []}

    try:
        remote_installations = await github_service.list_app_installations()
    except Exception as e:
        logger.warning(f"[AvailableInstallations] Failed to query GitHub: {e}")
        return {"configured": True, "installations": [], "error": str(e)}

    if not await github_link_service.may_link_by_number():
        # GitHub lists every customer's installation, so a company is shown only what it has linked.
        async with AsyncSessionLocal() as session:
            linked = {i.installation_id for i in await tenant_repository_service.list_installations(session, tenant_id)}
        remote_installations = [r for r in remote_installations if r["installation_id"] in linked]

    async with AsyncSessionLocal() as session:
        local_installations = await tenant_repository_service.list_installations(session, tenant_id)
        local_inst_map = {inst.installation_id: inst for inst in local_installations}

        result = []
        for r_inst in remote_installations:
            inst_id = r_inst["installation_id"]
            local = local_inst_map.get(inst_id)
            is_connected = bool(local and local.is_active)
            result.append({
                **r_inst,
                "is_connected": is_connected,
                "local_id": local.id if local else None,
                "tenant_id": tenant_id
            })

        return {
            "configured": True,
            "tenant_id": tenant_id,
            "count": len(result),
            "installations": result
        }


@router.post("/installations/callback")
async def github_installation_callback(
    payload: GitHubInstallationCallbackRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """
    Seamless 1-click installation callback:
    Receives installation_id from GitHub redirect or 1-click connect button.
    Fetches account details directly from GitHub via App JWT, registers/activates
    the installation for the authenticated tenant, and automatically synchronizes
    all authorized repositories into the database in one operation.
    """
    try:
        await github_link_service.require_may_link(payload.installation_id)
    except GitHubLinkError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    return await _link_installation(payload.installation_id, tenant_id, current_user)


async def _link_installation(installation_id: int, tenant_id: str, current_user: Dict[str, Any]) -> Dict[str, Any]:
    """Links an installation the caller has already been allowed to link, and reads its repositories."""
    # 1. Fetch remote installation metadata directly from GitHub using App JWT
    try:
        remote = await github_service.get_installation_remote_details(installation_id)
    except Exception as e:
        logger.error(f"[Callback] Failed to fetch remote installation {installation_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to verify installation {installation_id} on GitHub: {str(e)}"
        )

    account_login = remote.get("account_login") or f"github-inst-{installation_id}"
    account_type = remote.get("account_type") or "User"
    permissions = remote.get("permissions") or {}
    events = remote.get("events") or []
    app_slug = getattr(settings, "github_app_slug", "ams-code-engineering")

    # 2. Register or update the installation in the database
    async with AsyncSessionLocal() as session:
        try:
            installation = await tenant_repository_service.register_installation(
                session=session,
                tenant_id=tenant_id,
                installation_id=installation_id,
                account_login=account_login,
                account_type=account_type,
                app_slug=app_slug,
                installed_by=current_user.get("username", "admin"),
                permissions=permissions,
                events=events
            )
            installation.is_active = True
            await session.commit()
            await session.refresh(installation)
        except Exception as e:
            logger.error(f"[Callback] Failed to register installation: {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Database error registering installation: {str(e)}"
            )

        # 3. Automatically synchronize all authorized repositories
        try:
            synced = await github_service.sync_installation_repositories(session, tenant_id, installation_id)
        except Exception as e:
            logger.warning(f"[Callback] Installation registered but initial repo sync failed: {e}")
            synced = []

        return {
            "status": "success",
            "message": f"Successfully connected {account_login} and synchronized {len(synced)} repositories.",
            "tenant_id": tenant_id,
            "installation": {
                "id": installation.id,
                "installation_id": installation.installation_id,
                "account_login": installation.account_login,
                "account_type": installation.account_type,
                "is_active": installation.is_active
            },
            "synced_count": len(synced),
            "repositories": [
                {
                    "id": r.id,
                    "github_repo_id": r.github_repo_id,
                    "owner": r.owner,
                    "repo_name": r.repo_name,
                    "full_name": r.full_name,
                    "visibility": r.visibility,
                    "default_branch": r.default_branch,
                    "primary_language": r.primary_language,
                    "is_active": r.is_active,
                    "last_synced_at": r.last_synced_at.isoformat() if r.last_synced_at else None
                }
                for r in synced
            ]
        }


@router.get("/link/start", response_model=Dict[str, Any])
async def start_github_link(
    response: Response,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"])),
):
    """Begins a GitHub sign-in that shows which installations this person owns."""
    state = secrets.token_urlsafe(32)
    try:
        authorize_url, verifier = github_link_service.authorize_url(state)
    except GitHubLinkError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    await _store_oauth_state(
        state, {"provider": "github", "tenant_id": tenant_id, "user_id": current_user["id"], "verifier": verifier}
    )
    _set_connector_state_cookie(response, state)
    return {"authorize_url": authorize_url}


def _console_redirect(**params: str) -> RedirectResponse:
    target = f"{settings.ams_public_url.rstrip('/')}/integrations?{urlencode(params)}"
    resp = RedirectResponse(url=target, status_code=302)
    resp.delete_cookie(CONNECTOR_STATE_COOKIE, path="/")
    return resp


@router.get("/link/callback")
async def finish_github_link(
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error_description: Optional[str] = Query(default=None),
):
    """Where GitHub sends the person back. Keeps what they own for them to choose from."""
    if not _matches_connector_state_cookie(request, state):
        return _console_redirect(github_error="This GitHub sign-in was started in another browser. Please try again.")
    started = await _consume_oauth_state(state or "")
    if not started or started.get("provider") != "github":
        return _console_redirect(github_error="This GitHub sign-in has expired. Please try again.")
    # The company that started the sign-in, from the server's own record of it.
    set_current_tenant(started["tenant_id"])
    if not code:
        return _console_redirect(github_error=(error_description or "GitHub sign-in was cancelled.")[:200])
    try:
        found = await github_link_service.owned_installations(code, started["verifier"])
    except GitHubLinkError as e:
        return _console_redirect(github_error=str(e))
    except Exception as e:
        logger.error(f"[GitHubLink] Sign-in failed: {type(e).__name__}")
        return _console_redirect(github_error="GitHub could not be reached. Please try again.")

    selection = secrets.token_urlsafe(32)
    await _store_oauth_state(selection, {
        "provider": "github_installations",
        "tenant_id": started["tenant_id"],
        "user_id": started["user_id"],
        **found,
    })
    return _console_redirect(github_select=selection)


async def _verified_choice(selection: str, tenant_id: str, current_user: Dict[str, Any]) -> Dict[str, Any]:
    found = await _read_oauth_state(selection, consume=False)
    if (
        not found
        or found.get("provider") != "github_installations"
        or found.get("tenant_id") != tenant_id
        or found.get("user_id") != current_user["id"]
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This GitHub sign-in has expired. Connect again.")
    return found


@router.get("/link/choices/{selection}", response_model=Dict[str, Any])
async def list_github_choices(
    selection: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"])),
):
    """The installations a finished GitHub sign-in may link."""
    found = await _verified_choice(selection, tenant_id, current_user)
    choices = []
    for item in found["owned"]:
        owner = await github_link_service.owner_of(item["installation_id"])
        choices.append({**item, "linked_here": owner == tenant_id, "linked_elsewhere": bool(owner) and owner != tenant_id})
    return {
        "github_login": found["github_login"],
        "installations": choices,
        "unconfirmed": found["unconfirmed"],
        "install_url": f"https://github.com/apps/{settings.github_app_slug.strip()}/installations/new",
    }


@router.post("/link/choices/{selection}", response_model=Dict[str, Any])
async def link_github_choice(
    selection: str,
    payload: GitHubInstallationCallbackRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"])),
):
    """Links an installation GitHub has confirmed this person owns."""
    found = await _verified_choice(selection, tenant_id, current_user)
    if payload.installation_id not in {item["installation_id"] for item in found["owned"]}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="GitHub did not confirm that you own that account.")
    return await _link_installation(payload.installation_id, tenant_id, current_user)


@router.get("/installations")
async def list_installations(
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Lists all active GitHub App installations owned by the authenticated tenant."""
    async with AsyncSessionLocal() as session:
        installations = await tenant_repository_service.list_installations(session, tenant_id)
        return {
            "tenant_id": tenant_id,
            "count": len(installations),
            "installations": [
                {
                    "id": inst.id,
                    "installation_id": inst.installation_id,
                    "account_login": inst.account_login,
                    "account_type": inst.account_type,
                    "app_slug": inst.app_slug,
                    "is_active": inst.is_active,
                    "created_at": inst.created_at.isoformat() if inst.created_at else None,
                    "repositories_count": len(inst.repositories) if inst.repositories else 0
                }
                for inst in installations
            ]
        }


@router.get("/installations/{installation_id}")
async def get_installation_details(
    installation_id: int,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Retrieves metadata and stored repositories for a tenant-owned installation."""
    async with AsyncSessionLocal() as session:
        try:
            inst = await github_service.verify_tenant_installation_access(session, tenant_id, installation_id)
            repos = await tenant_repository_service.list_repositories(session, tenant_id, installation_id=inst.id)
            return {
                "tenant_id": tenant_id,
                "installation": {
                    "id": inst.id,
                    "installation_id": inst.installation_id,
                    "account_login": inst.account_login,
                    "account_type": inst.account_type,
                    "app_slug": inst.app_slug,
                    "is_active": inst.is_active,
                    "created_at": inst.created_at.isoformat() if inst.created_at else None,
                    "repositories": [
                        {
                            "id": r.id,
                            "github_repo_id": r.github_repo_id,
                            "repo_name": r.repo_name,
                            "full_name": r.full_name,
                            "is_private": r.is_private,
                            "default_branch": r.default_branch,
                            "archived": r.archived
                        }
                        for r in repos
                    ]
                }
            }
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except GitHubInstallationError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/installations/{installation_id}/sync")
async def sync_installation_repositories(
    installation_id: int,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """
    Pulls live repository access from GitHub and synchronizes repository records for this tenant.
    Requires admin or operator role.
    """
    async with AsyncSessionLocal() as session:
        try:
            synced = await github_service.sync_installation_repositories(session, tenant_id, installation_id)
            return {
                "message": f"Successfully synchronized {len(synced)} repositories for installation {installation_id}.",
                "tenant_id": tenant_id,
                "installation_id": installation_id,
                "synced_count": len(synced),
                "repositories": [
                    {
                        "id": r.id,
                        "github_repo_id": r.github_repo_id,
                        "repo_name": r.repo_name,
                        "full_name": r.full_name,
                        "default_branch": r.default_branch
                    }
                    for r in synced
                ]
            }
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except (GitHubCredentialsError, GitHubInstallationError) as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.delete("/installations/{installation_id}")
async def disconnect_installation(
    installation_id: int,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin"]))
):
    """
    Deactivates an installation and purges cached tokens.
    Requires tenant admin role.
    """
    async with AsyncSessionLocal() as session:
        try:
            inst = await github_service.verify_tenant_installation_access(session, tenant_id, installation_id)
            inst.is_active = False
            await session.commit()
            github_auth_service.invalidate_token_cache(tenant_id, installation_id)
            return {
                "status": "success",
                "message": f"Installation {installation_id} successfully disconnected from tenant {tenant_id}."
            }
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except GitHubInstallationError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/repos/{owner}/{repo}")
async def get_repository_details(
    owner: str,
    repo: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Retrieves repository metadata. Strictly scoped to tenant-owned repositories."""
    async with AsyncSessionLocal() as session:
        try:
            data = await github_service.get_repository_metadata(session, tenant_id, owner, repo)
            return data
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except GitHubInstallationError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/repos/{owner}/{repo}/contents/{path:path}")
async def get_repository_file(
    owner: str,
    repo: str,
    path: str,
    ref: Optional[str] = Query(None, description="Git commit, branch, or tag reference"),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Reads a file or directory tree in a tenant-owned repository (read-only).
    Decodes base64 content safely.
    """
    async with AsyncSessionLocal() as session:
        try:
            res = await github_service.get_file_content(session, tenant_id, owner, repo, path, ref)
            return res
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except GitHubInstallationError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/repos/{owner}/{repo}/branches")
async def list_repository_branches(
    owner: str,
    repo: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Lists repository branches (read-only). Scoped to tenant."""
    async with AsyncSessionLocal() as session:
        try:
            branches = await github_service.list_branches(session, tenant_id, owner, repo)
            return {"branches": branches, "count": len(branches)}
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except GitHubInstallationError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/repos/{owner}/{repo}/pulls")
async def list_repository_pull_requests(
    owner: str,
    repo: str,
    state: str = Query("open", regex="^(open|closed|all)$"),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Lists pull requests for a repository (read-only). Scoped to tenant."""
    async with AsyncSessionLocal() as session:
        try:
            prs = await github_service.list_pull_requests(session, tenant_id, owner, repo, state=state)
            return {"pull_requests": prs, "count": len(prs)}
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except GitHubInstallationError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.get("/repos/{owner}/{repo}/commits/{ref}/status")
async def get_commit_status(
    owner: str,
    repo: str,
    ref: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Retrieves commit status checks and check runs (read-only). Scoped to tenant."""
    async with AsyncSessionLocal() as session:
        try:
            data = await github_service.get_commit_status(session, tenant_id, owner, repo, ref)
            return data
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except GitHubInstallationError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

