import base64
import logging
from typing import Dict, Any, List, Optional
import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.services.github_auth_service import (
    github_auth_service,
    GitHubCredentialsError,
    GitHubInstallationError
)
from app.models.db_models import GitHubInstallation, GitHubRepository
from app.services.tenant_repository_service import CrossTenantAccessError

logger = logging.getLogger("github_service")
logger.setLevel(logging.INFO)

GITHUB_API_BASE = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"


class GitHubService:
    """
    Provider-backed GitHub Integration Service:
    - Provides read-only repository intelligence and metadata retrieval.
    - Strictly separates authentication, API communication, repository access, and business logic.
    - Enforces tenant ownership checks before delegating API requests.
    - Masks any internal token strings or sensitive headers from outputs.
    """

    def __init__(self, auth_service=None, client=None):
        self.auth_service = auth_service or github_auth_service
        self._client = client

    async def _get(self, url: str, headers: Dict[str, str], params: Optional[Dict[str, Any]] = None):
        if self._client:
            return await self._client.get(url, headers=headers, params=params)
        async with httpx.AsyncClient(timeout=20.0) as client:
            return await client.get(url, headers=headers, params=params)

    async def _post(self, url: str, headers: Dict[str, str], json: Optional[Dict[str, Any]] = None):
        if self._client:
            return await self._client.post(url, headers=headers, json=json)
        async with httpx.AsyncClient(timeout=20.0) as client:
            return await client.post(url, headers=headers, json=json)

    def _app_headers(self, jwt_token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {jwt_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": "AMS-NexusOps-App"
        }

    def _installation_headers(self, token: str) -> Dict[str, str]:
        return {
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": "AMS-NexusOps-App"
        }

    async def verify_tenant_installation_access(
        self,
        session: AsyncSession,
        tenant_id: str,
        installation_id: int
    ) -> GitHubInstallation:
        """
        Validates that the given installation ID belongs to the tenant and is currently active.
        Raises CrossTenantAccessError if ownership check fails.
        """
        stmt = select(GitHubInstallation).where(
            GitHubInstallation.tenant_id == tenant_id,
            GitHubInstallation.installation_id == int(installation_id),
            GitHubInstallation.is_active == True
        )
        res = await session.execute(stmt)
        installation = res.scalar_one_or_none()

        if not installation:
            # Check if installation exists under another tenant to produce explicit security violation
            foreign_stmt = select(GitHubInstallation).where(
                GitHubInstallation.installation_id == int(installation_id)
            )
            foreign_res = await session.execute(foreign_stmt)
            foreign_inst = foreign_res.scalar_one_or_none()
            if foreign_inst and foreign_inst.tenant_id != tenant_id:
                logger.warning(
                    f"[Security Violation] Tenant {tenant_id} attempted unauthorized access to "
                    f"installation {installation_id} belonging to tenant {foreign_inst.tenant_id}."
                )
                raise CrossTenantAccessError(
                    f"Installation {installation_id} does not belong to authorized tenant {tenant_id}."
                )
            raise GitHubInstallationError(
                f"Installation {installation_id} is not registered or active for tenant {tenant_id}."
            )

        return installation

    async def get_app_metadata(self) -> Dict[str, Any]:
        """Retrieves GitHub App identity metadata using App JWT."""
        jwt_token = self.auth_service.generate_app_jwt()
        headers = self._app_headers(jwt_token)
        resp = await self._get(f"{GITHUB_API_BASE}/app", headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "id": data.get("id"),
                "slug": data.get("slug"),
                "name": data.get("name"),
                "owner": data.get("owner", {}).get("login"),
                "html_url": data.get("html_url"),
                "permissions": data.get("permissions", {}),
                "events": data.get("events", [])
            }
        raise GitHubCredentialsError(f"GitHub App metadata fetch failed: HTTP {resp.status_code} - {resp.text}")

    async def get_installation_remote_details(self, installation_id: int) -> Dict[str, Any]:
        """Retrieves remote installation details from GitHub using App JWT."""
        jwt_token = self.auth_service.generate_app_jwt()
        headers = self._app_headers(jwt_token)
        resp = await self._get(f"{GITHUB_API_BASE}/app/installations/{installation_id}", headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "installation_id": data.get("id"),
                "account_login": data.get("account", {}).get("login"),
                "account_type": data.get("account", {}).get("type"),
                "target_type": data.get("target_type"),
                "permissions": data.get("permissions", {}),
                "events": data.get("events", []),
                "repository_selection": data.get("repository_selection"),
                "html_url": data.get("html_url"),
                "created_at": data.get("created_at")
            }
        raise GitHubInstallationError(f"Remote installation fetch failed: HTTP {resp.status_code}")

    async def list_installation_repositories(
        self,
        session: AsyncSession,
        tenant_id: str,
        installation_id: int
    ) -> List[Dict[str, Any]]:
        """
        Retrieves all repositories accessible to the installation.
        Enforces tenant authorization check first.
        """
        await self.verify_tenant_installation_access(session, tenant_id, installation_id)
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation_id,
            tenant_id=tenant_id
        )

        headers = self._installation_headers(token)
        repos = []
        page = 1

        while True:
            resp = await self._get(
                f"{GITHUB_API_BASE}/installation/repositories?per_page=100&page={page}",
                headers=headers
            )
            if resp.status_code != 200:
                raise GitHubInstallationError(
                    f"Failed to list installation repositories: HTTP {resp.status_code} - {resp.text}"
                )
            data = resp.json()
            items = data.get("repositories", [])
            for r in items:
                fn = r.get("full_name") or f"{r.get('owner', {}).get('login', '')}/{r.get('name', '')}"
                owner_login = r.get("owner", {}).get("login") or (fn.split("/")[0] if "/" in fn else "")
                is_priv = r.get("private", True)
                vis = r.get("visibility") or ("private" if is_priv else "public")
                repos.append({
                    "github_repo_id": r.get("id"),
                    "repo_name": r.get("name"),
                    "full_name": fn,
                    "owner": owner_login,
                    "visibility": vis,
                    "is_private": is_priv,
                    "default_branch": r.get("default_branch", "main"),
                    "primary_language": r.get("language"),
                    "html_url": r.get("html_url"),
                    "description": r.get("description"),
                    "archived": r.get("archived", False),
                    "permissions": r.get("permissions", {}),
                    "topics": r.get("topics", [])
                })

            total_count = data.get("total_count", 0)
            if len(repos) >= total_count or len(items) == 0:
                break
            page += 1

        return repos

    async def sync_installation_repositories(
        self,
        session: AsyncSession,
        tenant_id: str,
        installation_id: int
    ) -> List[GitHubRepository]:
        """
        Fetches live repositories from GitHub and synchronizes them into PostgreSQL github_repositories table.
        Stores complete metadata: GitHub repo ID, installation ID, owner, repo_name, full_name, default_branch,
        visibility, primary_language, last_synced_at, and active status.
        """
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        installation = await self.verify_tenant_installation_access(session, tenant_id, installation_id)
        remote_repos = await self.list_installation_repositories(session, tenant_id, installation_id)

        synced_records = []
        for r in remote_repos:
            stmt = select(GitHubRepository).where(
                GitHubRepository.tenant_id == tenant_id,
                GitHubRepository.full_name == r["full_name"]
            )
            existing = (await session.execute(stmt)).scalar_one_or_none()

            if existing:
                existing.github_repo_id = r["github_repo_id"]
                existing.repo_name = r["repo_name"]
                existing.owner = r["owner"]
                existing.visibility = r["visibility"]
                existing.is_private = r["is_private"]
                existing.default_branch = r["default_branch"]
                existing.primary_language = r["primary_language"] or existing.primary_language
                existing.archived = r["archived"]
                existing.permissions = r["permissions"]
                existing.topics = r["topics"]
                existing.installation_id = installation.id
                existing.last_synced_at = now
                synced_records.append(existing)
            else:
                new_repo = GitHubRepository(
                    tenant_id=tenant_id,
                    installation_id=installation.id,
                    github_repo_id=r["github_repo_id"],
                    owner=r["owner"],
                    repo_name=r["repo_name"],
                    full_name=r["full_name"],
                    visibility=r["visibility"],
                    is_private=r["is_private"],
                    default_branch=r["default_branch"],
                    primary_language=r["primary_language"],
                    archived=r["archived"],
                    permissions=r["permissions"],
                    topics=r["topics"],
                    last_synced_at=now,
                    is_active=True
                )
                session.add(new_repo)
                synced_records.append(new_repo)

        await session.commit()
        return synced_records

    async def get_repository_metadata(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str
    ) -> Dict[str, Any]:
        """Retrieves detailed metadata for a single repository."""
        full_name = f"{owner}/{repo}"
        stmt = select(GitHubRepository, GitHubInstallation).join(
            GitHubInstallation, GitHubRepository.installation_id == GitHubInstallation.id
        ).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name.ilike(full_name),
            GitHubInstallation.is_active == True
        )
        res = await session.execute(stmt)
        row = res.first()

        if not row:
            raise CrossTenantAccessError(f"Repository {full_name} is not registered or active for tenant {tenant_id}.")

        db_repo, installation = row
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation.installation_id,
            tenant_id=tenant_id,
            repositories=[repo]
        )

        headers = self._installation_headers(token)
        resp = await self._get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}", headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "id": data.get("id"),
                "name": data.get("name"),
                "full_name": data.get("full_name"),
                "private": data.get("private"),
                "default_branch": data.get("default_branch"),
                "description": data.get("description"),
                "open_issues_count": data.get("open_issues_count"),
                "stargazers_count": data.get("stargazers_count"),
                "html_url": data.get("html_url"),
                "created_at": data.get("created_at"),
                "updated_at": data.get("updated_at")
            }
        raise GitHubInstallationError(f"Failed to fetch repository {full_name}: HTTP {resp.status_code}")

    async def get_file_content(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        path: str,
        ref: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Reads a repository file's content in a strictly read-only manner.
        Returns decoded text content and metadata.
        """
        full_name = f"{owner}/{repo}"
        stmt = select(GitHubRepository, GitHubInstallation).join(
            GitHubInstallation, GitHubRepository.installation_id == GitHubInstallation.id
        ).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name.ilike(full_name),
            GitHubInstallation.is_active == True
        )
        res = await session.execute(stmt)
        row = res.first()

        if not row:
            raise CrossTenantAccessError(f"Repository {full_name} is not registered or active for tenant {tenant_id}.")

        db_repo, installation = row
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation.installation_id,
            tenant_id=tenant_id,
            repositories=[repo]
        )

        clean_path = path.lstrip("/")
        params = {"ref": ref} if ref else {}
        headers = self._installation_headers(token)

        resp = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{clean_path}",
            headers=headers,
            params=params
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list):
                # Directory listing
                return {
                    "type": "dir",
                    "path": clean_path,
                    "entries": [
                        {"name": item.get("name"), "path": item.get("path"), "type": item.get("type")}
                        for item in data
                    ]
                }
            encoding = data.get("encoding", "")
            raw_content = data.get("content", "")
            decoded_str = ""
            if encoding == "base64" and raw_content:
                try:
                    decoded_str = base64.b64decode(raw_content).decode("utf-8", errors="replace")
                except Exception as e:
                    decoded_str = f"[Binary or un-decodable content: {type(e).__name__}]"

            return {
                "type": "file",
                "path": data.get("path"),
                "name": data.get("name"),
                "sha": data.get("sha"),
                "size": data.get("size"),
                "content": decoded_str,
                "html_url": data.get("html_url")
            }
        elif resp.status_code == 404:
            return {
                "type": "not_found",
                "path": clean_path,
                "message": f"File '{clean_path}' not found on ref '{ref or 'default'}'."
            }
        raise GitHubInstallationError(f"Failed to read file {clean_path}: HTTP {resp.status_code}")

    async def list_branches(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str
    ) -> List[Dict[str, Any]]:
        """Lists repository branches (read-only)."""
        full_name = f"{owner}/{repo}"
        stmt = select(GitHubRepository, GitHubInstallation).join(
            GitHubInstallation, GitHubRepository.installation_id == GitHubInstallation.id
        ).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name.ilike(full_name),
            GitHubInstallation.is_active == True
        )
        res = await session.execute(stmt)
        row = res.first()

        if not row:
            raise CrossTenantAccessError(f"Repository {full_name} is not registered or active for tenant {tenant_id}.")

        db_repo, installation = row
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation.installation_id,
            tenant_id=tenant_id,
            repositories=[repo]
        )

        headers = self._installation_headers(token)
        resp = await self._get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/branches", headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            return [
                {
                    "name": b.get("name"),
                    "commit_sha": b.get("commit", {}).get("sha"),
                    "protected": b.get("protected", False)
                }
                for b in data
            ]
        raise GitHubInstallationError(f"Failed to list branches for {full_name}: HTTP {resp.status_code}")

    async def list_pull_requests(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        state: str = "open"
    ) -> List[Dict[str, Any]]:
        """Lists pull requests for a repository (read-only)."""
        full_name = f"{owner}/{repo}"
        stmt = select(GitHubRepository, GitHubInstallation).join(
            GitHubInstallation, GitHubRepository.installation_id == GitHubInstallation.id
        ).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name.ilike(full_name),
            GitHubInstallation.is_active == True
        )
        res = await session.execute(stmt)
        row = res.first()

        if not row:
            raise CrossTenantAccessError(f"Repository {full_name} is not registered or active for tenant {tenant_id}.")

        db_repo, installation = row
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation.installation_id,
            tenant_id=tenant_id,
            repositories=[repo]
        )

        headers = self._installation_headers(token)
        params = {"state": state, "per_page": 50}
        resp = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls",
            headers=headers,
            params=params
        )
        if resp.status_code == 200:
            data = resp.json()
            return [
                {
                    "number": pr.get("number"),
                    "title": pr.get("title"),
                    "state": pr.get("state"),
                    "user": pr.get("user", {}).get("login"),
                    "created_at": pr.get("created_at"),
                    "updated_at": pr.get("updated_at"),
                    "html_url": pr.get("html_url"),
                    "head_branch": pr.get("head", {}).get("ref"),
                    "base_branch": pr.get("base", {}).get("ref")
                }
                for pr in data
            ]
        raise GitHubInstallationError(f"Failed to list pull requests for {full_name}: HTTP {resp.status_code}")

    async def get_commit_status(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        ref: str
    ) -> Dict[str, Any]:
        """Retrieves combined commit status and check runs (read-only)."""
        full_name = f"{owner}/{repo}"
        stmt = select(GitHubRepository, GitHubInstallation).join(
            GitHubInstallation, GitHubRepository.installation_id == GitHubInstallation.id
        ).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name.ilike(full_name),
            GitHubInstallation.is_active == True
        )
        res = await session.execute(stmt)
        row = res.first()

        if not row:
            raise CrossTenantAccessError(f"Repository {full_name} is not registered or active for tenant {tenant_id}.")

        db_repo, installation = row
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation.installation_id,
            tenant_id=tenant_id,
            repositories=[repo]
        )

        headers = self._installation_headers(token)
        resp = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/commits/{ref}/status",
            headers=headers
        )
        status_data = resp.json() if resp.status_code == 200 else {}

        check_resp = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/commits/{ref}/check-runs",
            headers=headers
        )
        check_data = check_resp.json() if check_resp.status_code == 200 else {}

        return {
            "state": status_data.get("state", "unknown"),
            "total_count": status_data.get("total_count", 0),
            "statuses": status_data.get("statuses", []),
            "check_runs": check_data.get("check_runs", [])
        }


github_service = GitHubService()
