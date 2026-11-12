import logging
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.db.session import AsyncSessionLocal
from app.core.auth import get_current_tenant_id, require_role, get_current_user
from app.config import settings
from app.services.github_auth_service import (
    github_auth_service,
    GitHubCredentialsError,
    GitHubInstallationError
)
from app.services.github_service import github_service
from app.services.tenant_repository_service import (
    tenant_repository_service,
    CrossTenantAccessError,
    TenantNotFoundError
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
    setup_instructions: Optional[str] = None


class GitHubSetupUrlResponse(BaseModel):
    install_url: str
    app_slug: str
    tenant_id: str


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

    return GitHubStatusResponse(
        configured=is_ready,
        app_id_configured=has_app_id,
        private_key_configured=has_private_key,
        webhook_secret_configured=has_webhook_secret,
        app_slug=slug,
        ams_public_url=public_url,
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

