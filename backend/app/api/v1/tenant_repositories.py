import logging
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.db.session import AsyncSessionLocal
from app.core.auth import get_current_tenant_id, require_role
from app.services.tenant_repository_service import (
    tenant_repository_service,
    CrossTenantAccessError,
    TenantNotFoundError,
    MultiProjectMappingNotPermittedError,
    ArbitraryRepositorySelectionError
)
from app.services.github_link_service import GitHubLinkError, github_link_service
from app.services.github_service import github_service

logger = logging.getLogger("tenant_repositories_api")
router = APIRouter(prefix="/tenant", tags=["Multi-Tenant GitHub Management"])

# --- Request / Response Schemas ---

class GitHubInstallationCreateRequest(BaseModel):
    installation_id: int = Field(..., description="GitHub App numeric installation ID")
    account_login: str = Field(..., description="GitHub organization or user login")
    account_type: str = Field("Organization", description="'Organization' or 'User'")
    app_slug: Optional[str] = Field(None, description="GitHub App slug identifier")
    permissions: Optional[Dict[str, Any]] = Field(default_factory=dict)
    events: Optional[List[str]] = Field(default_factory=list)

class GitHubRepositoryCreateRequest(BaseModel):
    installation_id: str = Field(..., description="ID of the parent GitHubInstallation record")
    github_repo_id: int = Field(..., description="GitHub numeric repository ID")
    repo_name: str = Field(..., description="Short repository name e.g. 'salesforce-core'")
    full_name: str = Field(..., description="Full repository name e.g. 'org/salesforce-core'")
    owner: Optional[str] = Field(None, description="Repository owner login")
    visibility: Optional[str] = Field("private", description="'private', 'public', or 'internal'")
    is_private: bool = Field(True, description="Whether repository is private")
    default_branch: str = Field("main", description="Default branch name")
    primary_language: Optional[str] = Field(None, description="Primary programming language")
    is_active: bool = Field(True, description="Whether repository is active")
    permissions: Optional[Dict[str, Any]] = Field(default_factory=dict)
    topics: Optional[List[str]] = Field(default_factory=list)

class RepositoryStatusUpdateRequest(BaseModel):
    is_active: bool = Field(..., description="Active or inactive repository status")

class ProjectRepositoryMappingRequest(BaseModel):
    repository_id: str = Field(..., description="ID of the registered GitHubRepository")
    is_primary: bool = Field(False, description="Whether this is the primary codebase for the project")
    priority: int = Field(1, description="Repository priority ranking (higher executed first)")
    branch_mapping_rule: str = Field("feature/{ticket_id}", description="Branch creation template")
    auto_pr_enabled: bool = Field(True, description="Whether autonomous PR generation is enabled")
    allow_multi_project_mapping: bool = Field(False, description="Explicit authorization for mapping to multiple Jira projects")

class ProjectRepositoryMappingUpdateRequest(BaseModel):
    is_primary: Optional[bool] = Field(None, description="Whether this is the primary codebase for the project")
    priority: Optional[int] = Field(None, description="Repository priority ranking")
    branch_mapping_rule: Optional[str] = Field(None, description="Branch creation template")
    auto_pr_enabled: Optional[bool] = Field(None, description="Whether autonomous PR generation is enabled")
    allow_multi_project_mapping: Optional[bool] = Field(None, description="Explicit authorization for multi-project mapping")

class ResolveRepositoryRequest(BaseModel):
    preferred_repo_id: Optional[str] = Field(None, description="Optional preferred repository ID from ticket")


# --- Endpoints ---

@router.get("/installations")
async def list_installations(
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Lists all GitHub App installations authorized for the authenticated user's tenant."""
    async with AsyncSessionLocal() as session:
        items = await tenant_repository_service.list_installations(session, tenant_id)
        return {
            "tenant_id": tenant_id,
            "count": len(items),
            "installations": [
                {
                    "id": item.id,
                    "installation_id": item.installation_id,
                    "account_login": item.account_login,
                    "account_type": item.account_type,
                    "app_slug": item.app_slug,
                    "is_active": item.is_active,
                    "created_at": item.created_at.isoformat() if item.created_at else None,
                    "repositories_count": len(item.repositories) if item.repositories else 0
                }
                for item in items
            ]
        }


@router.post("/installations", status_code=status.HTTP_201_CREATED)
async def register_installation(
    payload: GitHubInstallationCreateRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """Registers a GitHub App installation under the authenticated user's tenant."""
    try:
        await github_link_service.require_may_link(payload.installation_id)
    except GitHubLinkError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    async with AsyncSessionLocal() as session:
        try:
            installation = await tenant_repository_service.register_installation(
                session=session,
                tenant_id=tenant_id,
                installation_id=payload.installation_id,
                account_login=payload.account_login,
                account_type=payload.account_type,
                app_slug=payload.app_slug,
                installed_by=current_user.get("username", "admin"),
                permissions=payload.permissions,
                events=payload.events
            )
            return {
                "message": "GitHub App installation registered successfully.",
                "installation": {
                    "id": installation.id,
                    "tenant_id": installation.tenant_id,
                    "installation_id": installation.installation_id,
                    "account_login": installation.account_login,
                    "is_active": installation.is_active
                }
            }
        except TenantNotFoundError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
        except Exception as e:
            logger.error(f"[RegisterInstallation] Error: {e}")
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to register installation: {str(e)}")


@router.post("/installations/{installation_id}/sync")
async def sync_installation_repositories(
    installation_id: int,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """Synchronizes live repositories from GitHub for an installation owned by the tenant."""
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
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except Exception as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/repositories")
async def list_repositories(
    search: Optional[str] = Query(None, description="Search term matching repository name, full name, owner, or language"),
    installation_id: Optional[str] = Query(None, description="Filter by parent installation ID"),
    is_active: Optional[bool] = Query(None, description="Filter by active status"),
    archived: Optional[bool] = Query(False, description="Filter by archived status"),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Lists all repositories registered under the authenticated user's tenant.
    Includes rich metadata (owner, visibility, primary language, active status, last synced time).
    """
    async with AsyncSessionLocal() as session:
        repos = await tenant_repository_service.list_repositories(
            session=session,
            tenant_id=tenant_id,
            search=search,
            installation_id=installation_id,
            is_active=is_active,
            archived=archived
        )
        return {
            "tenant_id": tenant_id,
            "count": len(repos),
            "repositories": [
                {
                    "id": r.id,
                    "installation_id": r.installation_id,
                    "github_repo_id": r.github_repo_id,
                    "owner": r.owner,
                    "repo_name": r.repo_name,
                    "full_name": r.full_name,
                    "visibility": r.visibility,
                    "is_private": r.is_private,
                    "default_branch": r.default_branch,
                    "primary_language": r.primary_language,
                    "last_synced_at": r.last_synced_at.isoformat() if r.last_synced_at else None,
                    "is_active": r.is_active,
                    "archived": r.archived,
                    "created_at": r.created_at.isoformat() if r.created_at else None
                }
                for r in repos
            ]
        }


@router.post("/repositories", status_code=status.HTTP_201_CREATED)
async def register_repository(
    payload: GitHubRepositoryCreateRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """Registers a repository under an installation belonging strictly to the authenticated tenant."""
    async with AsyncSessionLocal() as session:
        try:
            repo = await tenant_repository_service.register_repository(
                session=session,
                tenant_id=tenant_id,
                installation_id=payload.installation_id,
                github_repo_id=payload.github_repo_id,
                repo_name=payload.repo_name,
                full_name=payload.full_name,
                is_private=payload.is_private,
                default_branch=payload.default_branch,
                owner=payload.owner,
                visibility=payload.visibility,
                primary_language=payload.primary_language,
                is_active=payload.is_active,
                permissions=payload.permissions,
                topics=payload.topics
            )
            return {
                "message": "Repository registered successfully.",
                "repository": {
                    "id": repo.id,
                    "tenant_id": repo.tenant_id,
                    "installation_id": repo.installation_id,
                    "github_repo_id": repo.github_repo_id,
                    "owner": repo.owner,
                    "full_name": repo.full_name,
                    "visibility": repo.visibility,
                    "primary_language": repo.primary_language,
                    "default_branch": repo.default_branch,
                    "is_active": repo.is_active
                }
            }
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.patch("/repositories/{repository_id}/status")
async def update_repository_status(
    repository_id: str,
    payload: RepositoryStatusUpdateRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """Sets a repository as active or inactive. Tenant ownership strictly enforced."""
    async with AsyncSessionLocal() as session:
        try:
            repo = await tenant_repository_service.set_repository_active_status(
                session=session,
                tenant_id=tenant_id,
                repository_id=repository_id,
                is_active=payload.is_active
            )
            return {
                "message": f"Repository '{repo.full_name}' active status set to {repo.is_active}.",
                "repository": {
                    "id": repo.id,
                    "full_name": repo.full_name,
                    "is_active": repo.is_active
                }
            }
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.get("/projects/{project_key}/repositories")
async def list_project_repositories(
    project_key: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Lists repository mappings for a Jira project owned by the authenticated tenant."""
    clean_key = project_key.upper().strip()
    async with AsyncSessionLocal() as session:
        mappings = await tenant_repository_service.list_project_mappings(session, tenant_id, clean_key)
        results = []
        for m in mappings:
            repo_data = None
            if m.repository:
                r = m.repository
                repo_data = {
                    "id": r.id,
                    "github_repo_id": r.github_repo_id,
                    "owner": r.owner,
                    "repo_name": r.repo_name,
                    "full_name": r.full_name,
                    "visibility": r.visibility,
                    "is_private": r.is_private,
                    "default_branch": r.default_branch,
                    "primary_language": r.primary_language,
                    "is_active": r.is_active,
                    "last_synced_at": r.last_synced_at.isoformat() if r.last_synced_at else None
                }
            results.append({
                "id": m.id,
                "repository_id": m.repository_id,
                "is_primary": m.is_primary,
                "priority": m.priority,
                "branch_mapping_rule": m.branch_mapping_rule,
                "auto_pr_enabled": m.auto_pr_enabled,
                "allow_multi_project_mapping": m.allow_multi_project_mapping,
                "created_at": m.created_at.isoformat() if m.created_at else None,
                "repository": repo_data
            })

        return {
            "tenant_id": tenant_id,
            "jira_project_key": clean_key,
            "count": len(mappings),
            "mappings": results
        }


@router.post("/projects/{project_key}/repositories", status_code=status.HTTP_201_CREATED)
async def map_project_repository(
    project_key: str,
    payload: ProjectRepositoryMappingRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """
    Maps a GitHub repository to a Jira project.
    Strictly verifies tenant ownership and multi-project mapping rules.
    """
    clean_key = project_key.upper().strip()
    async with AsyncSessionLocal() as session:
        try:
            mapping = await tenant_repository_service.map_project_to_repository(
                session=session,
                tenant_id=tenant_id,
                jira_project_key=clean_key,
                repository_id=payload.repository_id,
                is_primary=payload.is_primary,
                priority=payload.priority,
                branch_mapping_rule=payload.branch_mapping_rule,
                auto_pr_enabled=payload.auto_pr_enabled,
                allow_multi_project_mapping=payload.allow_multi_project_mapping
            )
            return {
                "message": "Project mapped to repository successfully.",
                "mapping": {
                    "id": mapping.id,
                    "tenant_id": mapping.tenant_id,
                    "jira_project_key": mapping.jira_project_key,
                    "repository_id": mapping.repository_id,
                    "is_primary": mapping.is_primary,
                    "priority": mapping.priority,
                    "branch_mapping_rule": mapping.branch_mapping_rule,
                    "auto_pr_enabled": mapping.auto_pr_enabled,
                    "allow_multi_project_mapping": mapping.allow_multi_project_mapping
                }
            }
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except MultiProjectMappingNotPermittedError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.put("/projects/{project_key}/repositories/{repository_id}")
async def update_project_repository_mapping(
    project_key: str,
    repository_id: str,
    payload: ProjectRepositoryMappingUpdateRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """Updates settings (priority, primary codebase, branch rule, auto-PR) on an existing mapping."""
    clean_key = project_key.upper().strip()
    async with AsyncSessionLocal() as session:
        try:
            mapping = await tenant_repository_service.update_project_repository_mapping(
                session=session,
                tenant_id=tenant_id,
                jira_project_key=clean_key,
                repository_id=repository_id,
                is_primary=payload.is_primary,
                priority=payload.priority,
                branch_mapping_rule=payload.branch_mapping_rule,
                auto_pr_enabled=payload.auto_pr_enabled,
                allow_multi_project_mapping=payload.allow_multi_project_mapping
            )
            return {
                "message": "Project repository mapping updated successfully.",
                "mapping": {
                    "id": mapping.id,
                    "jira_project_key": mapping.jira_project_key,
                    "repository_id": mapping.repository_id,
                    "is_primary": mapping.is_primary,
                    "priority": mapping.priority,
                    "branch_mapping_rule": mapping.branch_mapping_rule,
                    "auto_pr_enabled": mapping.auto_pr_enabled,
                    "allow_multi_project_mapping": mapping.allow_multi_project_mapping
                }
            }
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.delete("/projects/{project_key}/repositories/{repository_id}")
async def unmap_project_repository(
    project_key: str,
    repository_id: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin"]))
):
    """Removes a project-repository mapping owned by the authenticated tenant."""
    clean_key = project_key.upper().strip()
    async with AsyncSessionLocal() as session:
        success = await tenant_repository_service.unmap_project_repository(
            session=session,
            tenant_id=tenant_id,
            jira_project_key=clean_key,
            repository_id=repository_id
        )
        if not success:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Mapping between project '{clean_key}' and repository '{repository_id}' not found."
            )
        return {"message": "Mapping removed successfully.", "unmapped": True}


@router.post("/projects/{project_key}/resolve")
async def resolve_repository_for_ticket(
    project_key: str,
    payload: ResolveRepositoryRequest,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Resolves the authorized repository for a Jira ticket.
    Strictly prevents arbitrary repository selection by verifying against authorized project mappings.
    """
    clean_key = project_key.upper().strip()
    async with AsyncSessionLocal() as session:
        try:
            repo = await tenant_repository_service.resolve_repository_for_ticket(
                session=session,
                tenant_id=tenant_id,
                jira_project_key=clean_key,
                preferred_repo_id=payload.preferred_repo_id
            )
            return {
                "message": "Authorized repository resolved successfully.",
                "jira_project_key": clean_key,
                "repository": {
                    "id": repo.id,
                    "github_repo_id": repo.github_repo_id,
                    "owner": repo.owner,
                    "repo_name": repo.repo_name,
                    "full_name": repo.full_name,
                    "default_branch": repo.default_branch,
                    "visibility": repo.visibility,
                    "is_active": repo.is_active
                }
            }
        except ArbitraryRepositorySelectionError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


