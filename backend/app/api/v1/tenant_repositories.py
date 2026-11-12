import logging
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Body, status
from pydantic import BaseModel, Field

from app.db.session import AsyncSessionLocal
from app.core.auth import get_current_tenant_id, require_role, get_current_user
from app.services.tenant_repository_service import (
    tenant_repository_service,
    CrossTenantAccessError,
    TenantNotFoundError
)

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
    is_private: bool = Field(True, description="Whether repository is private")
    default_branch: str = Field("main", description="Default branch name")
    permissions: Optional[Dict[str, Any]] = Field(default_factory=dict)
    topics: Optional[List[str]] = Field(default_factory=list)

class ProjectRepositoryMappingRequest(BaseModel):
    repository_id: str = Field(..., description="ID of the registered GitHubRepository")
    is_primary: bool = Field(False, description="Whether this is the primary codebase for the project")
    branch_mapping_rule: str = Field("feature/{ticket_id}", description="Branch creation template")
    auto_pr_enabled: bool = Field(True, description="Whether autonomous PR generation is enabled")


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
                    "created_at": item.created_at.isoformat() if item.created_at else None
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


@router.get("/repositories")
async def list_repositories(
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Lists all repositories registered under the authenticated user's tenant."""
    async with AsyncSessionLocal() as session:
        repos = await tenant_repository_service.list_repositories(session, tenant_id)
        return {
            "tenant_id": tenant_id,
            "count": len(repos),
            "repositories": [
                {
                    "id": r.id,
                    "installation_id": r.installation_id,
                    "github_repo_id": r.github_repo_id,
                    "repo_name": r.repo_name,
                    "full_name": r.full_name,
                    "is_private": r.is_private,
                    "default_branch": r.default_branch,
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
                permissions=payload.permissions,
                topics=payload.topics
            )
            return {
                "message": "Repository registered successfully.",
                "repository": {
                    "id": repo.id,
                    "tenant_id": repo.tenant_id,
                    "installation_id": repo.installation_id,
                    "full_name": repo.full_name,
                    "default_branch": repo.default_branch
                }
            }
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
        return {
            "tenant_id": tenant_id,
            "jira_project_key": clean_key,
            "count": len(mappings),
            "mappings": [
                {
                    "id": m.id,
                    "repository_id": m.repository_id,
                    "is_primary": m.is_primary,
                    "branch_mapping_rule": m.branch_mapping_rule,
                    "auto_pr_enabled": m.auto_pr_enabled,
                    "created_at": m.created_at.isoformat() if m.created_at else None
                }
                for m in mappings
            ]
        }


@router.post("/projects/{project_key}/repositories", status_code=status.HTTP_201_CREATED)
async def map_project_repository(
    project_key: str,
    payload: ProjectRepositoryMappingRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """Maps a GitHub repository to a Jira project, validating that both share the authenticated tenant."""
    clean_key = project_key.upper().strip()
    async with AsyncSessionLocal() as session:
        try:
            mapping = await tenant_repository_service.map_project_to_repository(
                session=session,
                tenant_id=tenant_id,
                jira_project_key=clean_key,
                repository_id=payload.repository_id,
                is_primary=payload.is_primary,
                branch_mapping_rule=payload.branch_mapping_rule,
                auto_pr_enabled=payload.auto_pr_enabled
            )
            return {
                "message": "Project mapped to repository successfully.",
                "mapping": {
                    "id": mapping.id,
                    "tenant_id": mapping.tenant_id,
                    "jira_project_key": mapping.jira_project_key,
                    "repository_id": mapping.repository_id,
                    "is_primary": mapping.is_primary,
                    "branch_mapping_rule": mapping.branch_mapping_rule
                }
            }
        except CrossTenantAccessError as e:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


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

