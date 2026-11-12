import logging
import uuid
from typing import Dict, Any, List, Optional
from sqlalchemy import select, update, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_models import (
    Tenant,
    Project,
    GitHubInstallation,
    GitHubRepository,
    ProjectRepositoryMapping
)

logger = logging.getLogger("tenant_repository_service")
logger.setLevel(logging.INFO)

DEFAULT_TENANT_ID = "tenant_default"
DEFAULT_TENANT_NAME = "Default Organization"
DEFAULT_TENANT_SLUG = "default"

class CrossTenantAccessError(PermissionError):
    """Raised when an operation attempts to link or access resources across tenant boundaries."""
    pass

class TenantNotFoundError(ValueError):
    """Raised when a referenced tenant does not exist."""
    pass

class TenantRepositoryService:
    """
    Authoritative service governing multi-tenant isolation for GitHub App integrations:
    - Tenant lifecycle and safe default tenant initialization
    - GitHub App installation registration scoped to tenant owners
    - Repository inventory with strict tenant ownership validation
    - Jira Project to GitHub Repository mappings with cross-tenant barrier enforcement
    """

    async def ensure_default_tenant(self, session: AsyncSession) -> Tenant:
        """Idempotently seeds or retrieves the canonical default tenant."""
        stmt = select(Tenant).where(Tenant.id == DEFAULT_TENANT_ID)
        res = await session.execute(stmt)
        tenant = res.scalar_one_or_none()
        if not tenant:
            tenant = Tenant(
                id=DEFAULT_TENANT_ID,
                name=DEFAULT_TENANT_NAME,
                slug=DEFAULT_TENANT_SLUG,
                is_active=True
            )
            session.add(tenant)
            await session.commit()
            await session.refresh(tenant)
            logger.info(f"[TenantService] Seeded canonical default tenant: {DEFAULT_TENANT_ID}")
        return tenant

    async def create_tenant(self, session: AsyncSession, name: str, slug: str, tenant_id: Optional[str] = None) -> Tenant:
        """Creates a new customer organization tenant with unique slug isolation."""
        t_id = tenant_id or f"tenant_{uuid.uuid4().hex[:12]}"
        clean_slug = slug.strip().lower()

        # Check existing slug
        stmt = select(Tenant).where(Tenant.slug == clean_slug)
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing:
            raise ValueError(f"Tenant with slug '{clean_slug}' already exists.")

        tenant = Tenant(
            id=t_id,
            name=name.strip(),
            slug=clean_slug,
            is_active=True
        )
        session.add(tenant)
        await session.commit()
        await session.refresh(tenant)
        logger.info(f"[TenantService] Created tenant: id={t_id}, slug={clean_slug}, name={name}")
        return tenant

    async def get_tenant(self, session: AsyncSession, tenant_id: str) -> Optional[Tenant]:
        """Retrieves tenant by unique tenant_id."""
        stmt = select(Tenant).where(Tenant.id == tenant_id)
        return (await session.execute(stmt)).scalar_one_or_none()

    async def register_installation(
        self,
        session: AsyncSession,
        tenant_id: str,
        installation_id: int,
        account_login: str,
        account_type: str = "Organization",
        app_slug: Optional[str] = None,
        installed_by: Optional[str] = None,
        permissions: Optional[Dict[str, Any]] = None,
        events: Optional[List[str]] = None
    ) -> GitHubInstallation:
        """
        Registers a customer-owned GitHub App installation under an authenticated tenant owner.
        Prevents duplicate registration within the same tenant.
        """
        tenant = await self.get_tenant(session, tenant_id)
        if not tenant:
            raise TenantNotFoundError(f"Tenant '{tenant_id}' does not exist.")

        # Check if already registered for this tenant
        stmt = select(GitHubInstallation).where(
            GitHubInstallation.tenant_id == tenant_id,
            GitHubInstallation.installation_id == installation_id
        )
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing:
            existing.account_login = account_login
            existing.account_type = account_type
            existing.app_slug = app_slug
            existing.installed_by = installed_by
            existing.permissions = permissions or existing.permissions
            existing.events = events or existing.events
            existing.is_active = True
            await session.commit()
            await session.refresh(existing)
            return existing

        inst_id = f"gh_inst_{uuid.uuid4().hex[:12]}"
        installation = GitHubInstallation(
            id=inst_id,
            tenant_id=tenant_id,
            installation_id=installation_id,
            account_login=account_login,
            account_type=account_type,
            app_slug=app_slug,
            target_type=account_type,
            installed_by=installed_by,
            permissions=permissions or {},
            events=events or [],
            is_active=True
        )
        session.add(installation)
        await session.commit()
        await session.refresh(installation)
        logger.info(f"[TenantService] Registered GitHub Installation {installation_id} for tenant {tenant_id}")
        return installation

    async def list_installations(self, session: AsyncSession, tenant_id: str) -> List[GitHubInstallation]:
        """Lists active GitHub installations belonging strictly to the requested tenant."""
        stmt = select(GitHubInstallation).where(
            GitHubInstallation.tenant_id == tenant_id,
            GitHubInstallation.is_active == True
        ).order_by(GitHubInstallation.created_at.desc())
        return list((await session.execute(stmt)).scalars().all())

    async def register_repository(
        self,
        session: AsyncSession,
        tenant_id: str,
        installation_id: str,
        github_repo_id: int,
        repo_name: str,
        full_name: str,
        is_private: bool = True,
        default_branch: str = "main",
        permissions: Optional[Dict[str, Any]] = None,
        topics: Optional[List[str]] = None
    ) -> GitHubRepository:
        """
        Registers a repository belonging to a tenant's GitHub installation.
        Asserts that the parent installation belongs to the given tenant.
        """
        # Validate installation ownership
        stmt = select(GitHubInstallation).where(
            GitHubInstallation.id == installation_id,
            GitHubInstallation.tenant_id == tenant_id
        )
        inst = (await session.execute(stmt)).scalar_one_or_none()
        if not inst:
            raise CrossTenantAccessError(
                f"Installation '{installation_id}' does not belong to tenant '{tenant_id}'."
            )

        # Check existing repo for this tenant
        stmt_repo = select(GitHubRepository).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name == full_name
        )
        existing = (await session.execute(stmt_repo)).scalar_one_or_none()
        if existing:
            existing.repo_name = repo_name
            existing.default_branch = default_branch
            existing.is_private = is_private
            existing.permissions = permissions or existing.permissions
            existing.topics = topics or existing.topics
            await session.commit()
            await session.refresh(existing)
            return existing

        repo_obj_id = f"gh_repo_{uuid.uuid4().hex[:12]}"
        repo = GitHubRepository(
            id=repo_obj_id,
            tenant_id=tenant_id,
            installation_id=installation_id,
            github_repo_id=github_repo_id,
            repo_name=repo_name,
            full_name=full_name,
            is_private=is_private,
            default_branch=default_branch,
            permissions=permissions or {},
            topics=topics or []
        )
        session.add(repo)
        await session.commit()
        await session.refresh(repo)
        logger.info(f"[TenantService] Registered repository '{full_name}' for tenant {tenant_id}")
        return repo

    async def get_repository(self, session: AsyncSession, tenant_id: str, repository_id: str) -> Optional[GitHubRepository]:
        """Retrieves a repository only if it belongs to the authenticated tenant."""
        stmt = select(GitHubRepository).where(
            GitHubRepository.id == repository_id,
            GitHubRepository.tenant_id == tenant_id
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def list_repositories(self, session: AsyncSession, tenant_id: str) -> List[GitHubRepository]:
        """Lists all repositories owned by the tenant."""
        stmt = select(GitHubRepository).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.archived == False
        ).order_by(GitHubRepository.full_name.asc())
        return list((await session.execute(stmt)).scalars().all())

    async def map_project_to_repository(
        self,
        session: AsyncSession,
        tenant_id: str,
        jira_project_key: str,
        repository_id: str,
        is_primary: bool = False,
        branch_mapping_rule: str = "feature/{ticket_id}",
        auto_pr_enabled: bool = True
    ) -> ProjectRepositoryMapping:
        """
        Maps a Jira Project to a GitHub Repository.
        STRICT MULTI-TENANT BARRIER:
        Asserts that:
        1. The Jira Project belongs to the tenant.
        2. The GitHub Repository belongs to the tenant.
        If either belongs to another tenant, a CrossTenantAccessError is raised.
        """
        # 1. Validate project tenant ownership
        stmt_proj = select(Project).where(
            Project.jira_project_key == jira_project_key,
            Project.tenant_id == tenant_id
        )
        proj = (await session.execute(stmt_proj)).scalar_one_or_none()
        if not proj:
            # Check if project exists under another tenant
            stmt_other = select(Project).where(Project.jira_project_key == jira_project_key)
            if (await session.execute(stmt_other)).scalar_one_or_none():
                raise CrossTenantAccessError(
                    f"Access Denied: Jira project '{jira_project_key}' belongs to a different tenant."
                )
            raise ValueError(f"Jira project '{jira_project_key}' not found.")

        # 2. Validate repository tenant ownership
        stmt_repo = select(GitHubRepository).where(
            GitHubRepository.id == repository_id,
            GitHubRepository.tenant_id == tenant_id
        )
        repo = (await session.execute(stmt_repo)).scalar_one_or_none()
        if not repo:
            # Check if repo exists under another tenant
            stmt_other_repo = select(GitHubRepository).where(GitHubRepository.id == repository_id)
            if (await session.execute(stmt_other_repo)).scalar_one_or_none():
                raise CrossTenantAccessError(
                    f"Access Denied: Repository '{repository_id}' belongs to a different tenant."
                )
            raise ValueError(f"Repository '{repository_id}' not found.")

        # 3. If setting is_primary=True, demote any existing primary mapping for this project
        if is_primary:
            stmt_demote = update(ProjectRepositoryMapping).where(
                ProjectRepositoryMapping.jira_project_key == jira_project_key,
                ProjectRepositoryMapping.tenant_id == tenant_id,
                ProjectRepositoryMapping.is_primary == True
            ).values(is_primary=False)
            await session.execute(stmt_demote)

        # 4. Check if mapping already exists
        stmt_mapping = select(ProjectRepositoryMapping).where(
            ProjectRepositoryMapping.jira_project_key == jira_project_key,
            ProjectRepositoryMapping.repository_id == repository_id
        )
        existing_mapping = (await session.execute(stmt_mapping)).scalar_one_or_none()
        if existing_mapping:
            existing_mapping.is_primary = is_primary
            existing_mapping.branch_mapping_rule = branch_mapping_rule
            existing_mapping.auto_pr_enabled = auto_pr_enabled
            await session.commit()
            await session.refresh(existing_mapping)
            return existing_mapping

        mapping_id = f"prm_{uuid.uuid4().hex[:12]}"
        mapping = ProjectRepositoryMapping(
            id=mapping_id,
            tenant_id=tenant_id,
            jira_project_key=jira_project_key,
            repository_id=repository_id,
            is_primary=is_primary,
            branch_mapping_rule=branch_mapping_rule,
            auto_pr_enabled=auto_pr_enabled
        )
        session.add(mapping)
        await session.commit()
        await session.refresh(mapping)
        logger.info(
            f"[TenantService] Mapped project {jira_project_key} to repo {repo.full_name} "
            f"under tenant {tenant_id} (primary={is_primary})"
        )
        return mapping

    async def unmap_project_repository(
        self,
        session: AsyncSession,
        tenant_id: str,
        jira_project_key: str,
        repository_id: str
    ) -> bool:
        """Removes a project-repository mapping with strict tenant ownership validation."""
        stmt = delete(ProjectRepositoryMapping).where(
            ProjectRepositoryMapping.tenant_id == tenant_id,
            ProjectRepositoryMapping.jira_project_key == jira_project_key,
            ProjectRepositoryMapping.repository_id == repository_id
        )
        res = await session.execute(stmt)
        await session.commit()
        return res.rowcount > 0

    async def list_project_mappings(
        self,
        session: AsyncSession,
        tenant_id: str,
        jira_project_key: str
    ) -> List[ProjectRepositoryMapping]:
        """Lists repository mappings for a Jira project, asserting tenant ownership."""
        stmt = select(ProjectRepositoryMapping).where(
            ProjectRepositoryMapping.tenant_id == tenant_id,
            ProjectRepositoryMapping.jira_project_key == jira_project_key
        ).order_by(ProjectRepositoryMapping.is_primary.desc())
        return list((await session.execute(stmt)).scalars().all())

tenant_repository_service = TenantRepositoryService()

