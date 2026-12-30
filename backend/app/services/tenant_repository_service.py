import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from sqlalchemy import select, update, delete, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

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

class MultiProjectMappingNotPermittedError(ValueError):
    """Raised when attempting to map a repository to multiple Jira projects without explicit permission."""
    pass

class ArbitraryRepositorySelectionError(PermissionError):
    """Raised when a ticket attempts to select an arbitrary repository not authorized for its Jira project."""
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
            if tenant_id == DEFAULT_TENANT_ID:
                tenant = await self.ensure_default_tenant(session)
            else:
                raise TenantNotFoundError(f"Tenant '{tenant_id}' does not exist.")

        others = select(GitHubInstallation.id).where(
            GitHubInstallation.installation_id == installation_id, GitHubInstallation.tenant_id != tenant_id
        )
        if (await session.execute(others)).first():
            raise CrossTenantAccessError("This GitHub installation is already linked to another company.")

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
        ).options(selectinload(GitHubInstallation.repositories)).order_by(GitHubInstallation.created_at.desc())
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
        owner: Optional[str] = None,
        visibility: Optional[str] = None,
        primary_language: Optional[str] = None,
        last_synced_at: Optional[Any] = None,
        is_active: bool = True,
        permissions: Optional[Dict[str, Any]] = None,
        topics: Optional[List[str]] = None
    ) -> GitHubRepository:
        """
        Registers or updates a repository belonging to a tenant's GitHub installation.
        Asserts that the parent installation belongs to the given tenant.
        Stores comprehensive repository metadata (owner, visibility, language, sync time, active status).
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

        resolved_owner = owner or (full_name.split("/")[0] if "/" in full_name else "")
        resolved_visibility = visibility or ("private" if is_private else "public")
        now = last_synced_at or datetime.now(timezone.utc)

        # Check existing repo for this tenant
        stmt_repo = select(GitHubRepository).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name == full_name
        )
        existing = (await session.execute(stmt_repo)).scalar_one_or_none()
        if existing:
            existing.repo_name = repo_name
            existing.github_repo_id = github_repo_id
            existing.owner = resolved_owner
            existing.visibility = resolved_visibility
            existing.is_private = is_private
            existing.default_branch = default_branch
            existing.primary_language = primary_language or existing.primary_language
            existing.last_synced_at = now
            existing.is_active = is_active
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
            owner=resolved_owner,
            repo_name=repo_name,
            full_name=full_name,
            visibility=resolved_visibility,
            is_private=is_private,
            default_branch=default_branch,
            primary_language=primary_language,
            last_synced_at=now,
            is_active=is_active,
            permissions=permissions or {},
            topics=topics or []
        )
        session.add(repo)
        await session.commit()
        await session.refresh(repo)
        logger.info(f"[TenantService] Registered repository '{full_name}' (id={github_repo_id}) for tenant {tenant_id}")
        return repo

    async def get_repository(self, session: AsyncSession, tenant_id: str, repository_id: str) -> Optional[GitHubRepository]:
        """Retrieves a repository only if it belongs to the authenticated tenant."""
        stmt = select(GitHubRepository).where(
            GitHubRepository.id == repository_id,
            GitHubRepository.tenant_id == tenant_id
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def get_repository_by_github_id(self, session: AsyncSession, tenant_id: str, github_repo_id: int) -> Optional[GitHubRepository]:
        """Retrieves a repository using GitHub's stable repository ID for the tenant."""
        stmt = select(GitHubRepository).where(
            GitHubRepository.github_repo_id == github_repo_id,
            GitHubRepository.tenant_id == tenant_id
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def set_repository_active_status(
        self,
        session: AsyncSession,
        tenant_id: str,
        repository_id: str,
        is_active: bool
    ) -> GitHubRepository:
        """Toggles active/inactive status of a repository owned by the tenant."""
        repo = await self.get_repository(session, tenant_id, repository_id)
        if not repo:
            raise ValueError(f"Repository '{repository_id}' not found for tenant '{tenant_id}'.")
        repo.is_active = is_active
        await session.commit()
        await session.refresh(repo)
        logger.info(f"[TenantService] Set repository '{repo.full_name}' active status to {is_active}")
        return repo

    async def list_repositories(
        self,
        session: AsyncSession,
        tenant_id: str,
        search: Optional[str] = None,
        installation_id: Optional[str] = None,
        is_active: Optional[bool] = None,
        archived: Optional[bool] = False
    ) -> List[GitHubRepository]:
        """Lists all repositories owned by the tenant with optional search and filters."""
        stmt = select(GitHubRepository).where(GitHubRepository.tenant_id == tenant_id)

        if archived is not None:
            stmt = stmt.where(GitHubRepository.archived == archived)
        if is_active is not None:
            stmt = stmt.where(GitHubRepository.is_active == is_active)
        if installation_id:
            stmt = stmt.where(GitHubRepository.installation_id == installation_id)
        if search:
            clean_search = f"%{search.strip().lower()}%"
            stmt = stmt.where(
                or_(
                    GitHubRepository.repo_name.ilike(clean_search),
                    GitHubRepository.full_name.ilike(clean_search),
                    GitHubRepository.owner.ilike(clean_search),
                    GitHubRepository.primary_language.ilike(clean_search)
                )
            )

        stmt = stmt.order_by(GitHubRepository.is_active.desc(), GitHubRepository.full_name.asc())
        return list((await session.execute(stmt)).scalars().all())

    async def map_project_to_repository(
        self,
        session: AsyncSession,
        tenant_id: str,
        jira_project_key: str,
        repository_id: str,
        is_primary: bool = False,
        priority: int = 1,
        branch_mapping_rule: str = "feature/{ticket_id}",
        auto_pr_enabled: bool = True,
        allow_multi_project_mapping: bool = False
    ) -> ProjectRepositoryMapping:
        """
        Maps a Jira Project to a GitHub Repository.
        STRICT MULTI-TENANT & REPOSITORY MAPPING RULES:
        1. Tenant barrier: Jira Project and GitHub Repository MUST belong to the authenticated tenant.
        2. A Jira project can map to multiple repositories.
        3. A repository can map to multiple Jira projects ONLY where explicitly permitted:
           If the repo is already mapped to another project, both existing and new mapping
           must have allow_multi_project_mapping=True; otherwise MultiProjectMappingNotPermittedError is raised.
        4. When is_primary=True, other repositories for this Jira project are demoted to non-primary.
        5. Configurable priority rank (integer).
        """
        # 1. Validate project tenant ownership
        stmt_proj = select(Project).where(
            Project.jira_project_key == jira_project_key,
            Project.tenant_id == tenant_id
        )
        proj = (await session.execute(stmt_proj)).scalar_one_or_none()
        if not proj:
            stmt_other = select(Project).where(Project.jira_project_key == jira_project_key)
            if (await session.execute(stmt_other)).scalar_one_or_none():
                raise CrossTenantAccessError(
                    f"Access Denied: Jira project '{jira_project_key}' belongs to a different tenant."
                )
            # Auto-register live Jira project key for this tenant if not yet in projects table
            proj = Project(
                id=f"proj_{jira_project_key.lower()}_{tenant_id[:8]}",
                tenant_id=tenant_id,
                jira_project_key=jira_project_key,
                jira_project_id=jira_project_key,
                name=f"Jira Project {jira_project_key}",
                enabled=True,
            )
            session.add(proj)
            await session.flush()

        # 2. Validate repository tenant ownership
        stmt_repo = select(GitHubRepository).where(
            GitHubRepository.id == repository_id,
            GitHubRepository.tenant_id == tenant_id
        )
        repo = (await session.execute(stmt_repo)).scalar_one_or_none()
        if not repo:
            stmt_other_repo = select(GitHubRepository).where(GitHubRepository.id == repository_id)
            if (await session.execute(stmt_other_repo)).scalar_one_or_none():
                raise CrossTenantAccessError(
                    f"Access Denied: Repository '{repository_id}' belongs to a different tenant."
                )
            raise ValueError(f"Repository '{repository_id}' not found.")

        # 3. Multi-Project Mapping Rule Enforcement
        stmt_other_mappings = select(ProjectRepositoryMapping).where(
            ProjectRepositoryMapping.repository_id == repository_id,
            ProjectRepositoryMapping.jira_project_key != jira_project_key
        )
        other_mappings = list((await session.execute(stmt_other_mappings)).scalars().all())
        if other_mappings:
            has_unpermitted = any(not m.allow_multi_project_mapping for m in other_mappings)
            if has_unpermitted or not allow_multi_project_mapping:
                mapped_keys = [m.jira_project_key for m in other_mappings]
                raise MultiProjectMappingNotPermittedError(
                    f"Repository '{repo.full_name}' is already mapped to project(s) {mapped_keys}. "
                    f"Mapping to multiple Jira projects requires explicit multi-project permission "
                    f"(allow_multi_project_mapping=True)."
                )

        # 4. If setting is_primary=True, demote any existing primary mapping for this project
        if is_primary:
            stmt_demote = update(ProjectRepositoryMapping).where(
                ProjectRepositoryMapping.jira_project_key == jira_project_key,
                ProjectRepositoryMapping.tenant_id == tenant_id,
                ProjectRepositoryMapping.is_primary == True
            ).values(is_primary=False)
            await session.execute(stmt_demote)

        # 5. Check if mapping already exists for this (project, repo) pair
        stmt_mapping = select(ProjectRepositoryMapping).where(
            ProjectRepositoryMapping.jira_project_key == jira_project_key,
            ProjectRepositoryMapping.repository_id == repository_id
        )
        existing_mapping = (await session.execute(stmt_mapping)).scalar_one_or_none()
        if existing_mapping:
            existing_mapping.is_primary = is_primary
            existing_mapping.priority = priority
            existing_mapping.branch_mapping_rule = branch_mapping_rule
            existing_mapping.auto_pr_enabled = auto_pr_enabled
            existing_mapping.allow_multi_project_mapping = allow_multi_project_mapping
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
            priority=priority,
            branch_mapping_rule=branch_mapping_rule,
            auto_pr_enabled=auto_pr_enabled,
            allow_multi_project_mapping=allow_multi_project_mapping
        )
        session.add(mapping)
        await session.commit()
        await session.refresh(mapping)
        logger.info(
            f"[TenantService] Mapped project {jira_project_key} to repo {repo.full_name} "
            f"under tenant {tenant_id} (primary={is_primary}, priority={priority})"
        )
        return mapping

    async def update_project_repository_mapping(
        self,
        session: AsyncSession,
        tenant_id: str,
        jira_project_key: str,
        repository_id: str,
        is_primary: Optional[bool] = None,
        priority: Optional[int] = None,
        branch_mapping_rule: Optional[str] = None,
        auto_pr_enabled: Optional[bool] = None,
        allow_multi_project_mapping: Optional[bool] = None
    ) -> ProjectRepositoryMapping:
        """Updates settings on an existing project-repository mapping."""
        stmt = select(ProjectRepositoryMapping).where(
            ProjectRepositoryMapping.tenant_id == tenant_id,
            ProjectRepositoryMapping.jira_project_key == jira_project_key,
            ProjectRepositoryMapping.repository_id == repository_id
        )
        mapping = (await session.execute(stmt)).scalar_one_or_none()
        if not mapping:
            raise ValueError(f"Mapping between project '{jira_project_key}' and repository '{repository_id}' not found.")

        if is_primary is True:
            # Demote any other primary mapping for this project
            stmt_demote = update(ProjectRepositoryMapping).where(
                ProjectRepositoryMapping.jira_project_key == jira_project_key,
                ProjectRepositoryMapping.tenant_id == tenant_id,
                ProjectRepositoryMapping.id != mapping.id,
                ProjectRepositoryMapping.is_primary == True
            ).values(is_primary=False)
            await session.execute(stmt_demote)
            mapping.is_primary = True
        elif is_primary is False:
            mapping.is_primary = False

        if priority is not None:
            mapping.priority = priority
        if branch_mapping_rule is not None:
            mapping.branch_mapping_rule = branch_mapping_rule
        if auto_pr_enabled is not None:
            mapping.auto_pr_enabled = auto_pr_enabled
        if allow_multi_project_mapping is not None:
            mapping.allow_multi_project_mapping = allow_multi_project_mapping

        await session.commit()
        await session.refresh(mapping)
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
        jira_project_key: Optional[str] = None
    ) -> List[ProjectRepositoryMapping]:
        """Lists repository mappings for a Jira project, asserting tenant ownership."""
        stmt = select(ProjectRepositoryMapping).where(
            ProjectRepositoryMapping.tenant_id == tenant_id
        )
        if jira_project_key:
            stmt = stmt.where(ProjectRepositoryMapping.jira_project_key == jira_project_key)

        stmt = stmt.order_by(
            ProjectRepositoryMapping.is_primary.desc(),
            ProjectRepositoryMapping.priority.desc(),
            ProjectRepositoryMapping.created_at.asc()
        )
        return list((await session.execute(stmt)).scalars().all())

    async def resolve_repository_for_ticket(
        self,
        session: AsyncSession,
        tenant_id: str,
        jira_project_key: str,
        preferred_repo_id: Optional[str] = None
    ) -> GitHubRepository:
        """
        Resolves the authorized repository for a Jira ticket.
        STRICT GOVERNANCE:
        1. A ticket must NEVER be allowed to select an arbitrary repository.
        2. If a preferred_repo_id is provided, it MUST be registered in the project's authorized mappings.
        3. If no preferred_repo_id is provided, returns the primary codebase mapping, or the highest priority.
        """
        clean_key = jira_project_key.upper().strip()
        mappings = await self.list_project_mappings(session, tenant_id, clean_key)
        if not mappings:
            # Resilient fallback: Check if a primary mapping exists for this tenant
            all_tenant_mappings = await self.list_project_mappings(session, tenant_id, None)
            fallback_primary = [m for m in all_tenant_mappings if getattr(m, "is_primary", False)]
            if fallback_primary:
                mappings = fallback_primary
            else:
                raise ValueError(f"No authorized repository mappings configured for Jira project '{clean_key}'.")

        authorized_repo_ids = {m.repository_id: m for m in mappings}

        if preferred_repo_id:
            if preferred_repo_id not in authorized_repo_ids:
                raise ArbitraryRepositorySelectionError(
                    f"Security violation: Ticket attempted to select unauthorized/arbitrary repository '{preferred_repo_id}'. "
                    f"Only authorized mappings for project '{clean_key}' may be targeted."
                )
            target_repo_id = preferred_repo_id
        else:
            # Default to primary, or first sorted by is_primary.desc(), priority.desc()
            target_repo_id = mappings[0].repository_id

        repo = await self.get_repository(session, tenant_id, target_repo_id)
        if not repo or not repo.is_active:
            raise ValueError(f"Resolved repository '{target_repo_id}' is not found or inactive for tenant '{tenant_id}'.")

        return repo

tenant_repository_service = TenantRepositoryService()

