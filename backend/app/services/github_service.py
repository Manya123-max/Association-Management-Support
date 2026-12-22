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

    async def list_app_installations(self) -> List[Dict[str, Any]]:
        """Retrieves all installations of this GitHub App directly from GitHub using App JWT."""
        jwt_token = self.auth_service.generate_app_jwt()
        headers = self._app_headers(jwt_token)
        resp = await self._get(f"{GITHUB_API_BASE}/app/installations", headers=headers)
        if resp.status_code == 401 and self.auth_service.sync_clock_from_response(resp):
            headers = self._app_headers(self.auth_service.generate_app_jwt())
            resp = await self._get(f"{GITHUB_API_BASE}/app/installations", headers=headers)
        if resp.status_code == 200:
            installations = []
            for item in resp.json():
                account = item.get("account") or {}
                installations.append({
                    "installation_id": item.get("id"),
                    "account_login": account.get("login"),
                    "account_type": account.get("type", "User"),
                    "account_avatar_url": account.get("avatar_url"),
                    "account_html_url": account.get("html_url"),
                    "app_slug": item.get("app_slug"),
                    "target_type": item.get("target_type"),
                    "permissions": item.get("permissions", {}),
                    "events": item.get("events", []),
                    "repository_selection": item.get("repository_selection", "all"),
                    "html_url": item.get("html_url"),
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at")
                })
            return installations
        raise GitHubInstallationError(f"Failed to fetch installations from GitHub: HTTP {resp.status_code} - {resp.text}")

    async def get_installation_remote_details(self, installation_id: int) -> Dict[str, Any]:
        """Retrieves remote installation details from GitHub using App JWT."""
        jwt_token = self.auth_service.generate_app_jwt()
        headers = self._app_headers(jwt_token)
        resp = await self._get(f"{GITHUB_API_BASE}/app/installations/{installation_id}", headers=headers)
        if resp.status_code == 401 and self.auth_service.sync_clock_from_response(resp):
            headers = self._app_headers(self.auth_service.generate_app_jwt())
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
                "created_at": data.get("created_at"),
                "updated_at": data.get("updated_at")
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

    async def list_commits(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        ref: Optional[str] = None,
        path: Optional[str] = None,
        limit: int = 20
    ) -> List[Dict[str, Any]]:
        """Lists repository git commit history (read-only)."""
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
        params: Dict[str, Any] = {"per_page": min(limit, 100)}
        if ref:
            params["sha"] = ref
        if path:
            params["path"] = path.lstrip("/")

        resp = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/commits",
            headers=headers,
            params=params
        )
        if resp.status_code == 200:
            data = resp.json()
            return [
                {
                    "sha": c.get("sha"),
                    "message": c.get("commit", {}).get("message"),
                    "author_name": c.get("commit", {}).get("author", {}).get("name"),
                    "author_email": c.get("commit", {}).get("author", {}).get("email"),
                    "date": c.get("commit", {}).get("author", {}).get("date"),
                    "html_url": c.get("html_url")
                }
                for c in data
            ]
        elif resp.status_code == 404:
            return []
        raise GitHubInstallationError(f"Failed to list commits for {full_name}: HTTP {resp.status_code}")

    async def search_code(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        query: str
    ) -> List[Dict[str, Any]]:
        """Searches repository code via GitHub Search API (read-only)."""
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
        clean_query = query.strip()
        search_q = f"{clean_query} repo:{owner}/{repo}"
        params = {"q": search_q, "per_page": 30}

        resp = await self._get(
            f"{GITHUB_API_BASE}/search/code",
            headers=headers,
            params=params
        )
        if resp.status_code == 200:
            data = resp.json()
            return [
                {
                    "name": item.get("name"),
                    "path": item.get("path"),
                    "sha": item.get("sha"),
                    "html_url": item.get("html_url")
                }
                for item in data.get("items", [])
            ]
        elif resp.status_code in [403, 422]:
            logger.warning(f"[GitHubService] Code search API rate limit or validation for {full_name}: {resp.status_code}")
            return []
        raise GitHubInstallationError(f"Failed to search code in {full_name}: HTTP {resp.status_code}")

    async def create_pull_request(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        title: str,
        body: str,
        head: str,
        base: str = "main",
        draft: bool = False
    ) -> Dict[str, Any]:
        """
        Creates a GitHub Pull Request using GitHub App installation permissions.
        Enforces tenant isolation and returns structured PR metadata.
        Prevents duplicate PRs if one already exists for this head branch.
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

        headers = self._installation_headers(token)

        # Check for existing PR first to prevent duplicate PR creation
        existing_pr = await self.find_existing_pull_request(session, tenant_id, owner, repo, head, base)
        if existing_pr:
            logger.info(f"[GitHubService] Found existing open PR #{existing_pr['number']} for branch {head}")
            return existing_pr

        payload = {
            "title": title,
            "body": body,
            "head": head,
            "base": base,
            "draft": draft
        }

        resp = await self._post(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls",
            headers=headers,
            json=payload
        )

        if resp.status_code == 201:
            data = resp.json()
            logger.info(f"[GitHubService] Created PR #{data.get('number')} for {full_name} (branch: {head})")
            return {
                "number": data.get("number"),
                "html_url": data.get("html_url"),
                "title": data.get("title"),
                "state": data.get("state"),
                "head_branch": head,
                "base_branch": base,
                "head_sha": data.get("head", {}).get("sha"),
                "created_at": data.get("created_at"),
                "draft": data.get("draft", False),
                "is_duplicate": False
            }
        elif resp.status_code == 422:
            # Check if 422 is due to an existing PR
            err_data = resp.json() if resp.content else {}
            logger.warning(f"[GitHubService] PR creation returned 422: {err_data}. Checking existing PRs.")
            existing_pr = await self.find_existing_pull_request(session, tenant_id, owner, repo, head, base)
            if existing_pr:
                existing_pr["is_duplicate"] = True
                return existing_pr
            raise GitHubInstallationError(f"GitHub PR validation error: {err_data.get('message', 'Unprocessable Entity')}")
        elif resp.status_code == 403:
            err_data = resp.json() if resp.content else {}
            msg = err_data.get("message", "Forbidden")
            logger.error(f"[GitHubService] PR creation 403 on {full_name}: {err_data}")
            raise GitHubInstallationError(
                f"GitHub App lacks write permission on {full_name} (HTTP 403: {msg}). "
                f"Please update the GitHub App ('ams-code-engineering') repository permissions: "
                f"Set 'Pull requests' to 'Read and write' and 'Contents' to 'Read and write', "
                f"then accept the updated permissions at https://github.com/settings/installations/{installation.installation_id}."
            )
        else:
            raise GitHubInstallationError(f"Failed to create pull request on {full_name}: HTTP {resp.status_code}")

    async def find_existing_pull_request(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        head: str,
        base: str = "main"
    ) -> Optional[Dict[str, Any]]:
        """Finds an existing open PR for the specified head branch to prevent duplicates."""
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
        # GitHub expects head in form owner:branch or just branch
        params = {"state": "open", "head": f"{owner}:{head}"}
        resp = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls",
            headers=headers,
            params=params
        )

        if resp.status_code == 200:
            prs = resp.json()
            if prs and len(prs) > 0:
                pr = prs[0]
                return {
                    "number": pr.get("number"),
                    "html_url": pr.get("html_url"),
                    "title": pr.get("title"),
                    "state": pr.get("state"),
                    "head_branch": head,
                    "base_branch": pr.get("base", {}).get("ref", base),
                    "head_sha": pr.get("head", {}).get("sha"),
                    "created_at": pr.get("created_at"),
                    "draft": pr.get("draft", False),
                    "is_duplicate": True
                }

        # Fallback query without owner prefix
        params = {"state": "open", "head": head}
        resp = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls",
            headers=headers,
            params=params
        )
        if resp.status_code == 200:
            prs = resp.json()
            if prs and len(prs) > 0:
                pr = prs[0]
                return {
                    "number": pr.get("number"),
                    "html_url": pr.get("html_url"),
                    "title": pr.get("title"),
                    "state": pr.get("state"),
                    "head_branch": head,
                    "base_branch": pr.get("base", {}).get("ref", base),
                    "head_sha": pr.get("head", {}).get("sha"),
                    "created_at": pr.get("created_at"),
                    "draft": pr.get("draft", False),
                    "is_duplicate": True
                }

        return None

    async def create_branch_ref(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        branch: str,
        base: str = "main"
    ) -> str:
        """Creates branch ref from base branch head SHA if it doesn't already exist."""
        full_name = f"{owner}/{repo}"
        stmt = select(GitHubRepository, GitHubInstallation).join(
            GitHubInstallation, GitHubRepository.installation_id == GitHubInstallation.id
        ).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name.ilike(full_name),
            GitHubInstallation.is_active == True
        )
        row = (await session.execute(stmt)).first()
        if not row:
            raise CrossTenantAccessError(f"Repository {full_name} not found.")

        db_repo, installation = row
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation.installation_id,
            tenant_id=tenant_id,
            repositories=[repo]
        )
        headers = self._installation_headers(token)

        clean_branch = branch.replace("refs/heads/", "")
        check_resp = await self._get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/ref/heads/{clean_branch}", headers=headers)
        if check_resp.status_code == 200:
            return check_resp.json().get("object", {}).get("sha", "")

        base_resp = await self._get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/ref/heads/{base}", headers=headers)
        if base_resp.status_code != 200:
            raise GitHubInstallationError(f"Could not find base branch '{base}' on {full_name}: HTTP {base_resp.status_code}")
        base_sha = base_resp.json().get("object", {}).get("sha")

        create_resp = await self._post(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/git/refs",
            headers=headers,
            json={"ref": f"refs/heads/{clean_branch}", "sha": base_sha}
        )
        if create_resp.status_code in [201, 200]:
            return base_sha
        elif create_resp.status_code == 422:
            return base_sha
        elif create_resp.status_code == 403:
            raise GitHubInstallationError(
                f"GitHub App lacks write permission on {full_name} (HTTP 403). "
                f"Please update the GitHub App ('ams-code-engineering') repository permissions: "
                f"Set 'Contents' and 'Pull requests' to 'Read and write', then accept the permission update."
            )
        else:
            raise GitHubInstallationError(f"Failed to create branch '{clean_branch}' on {full_name}: HTTP {create_resp.status_code}")

    async def commit_file_to_branch(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        branch: str,
        path: str,
        content: str,
        commit_message: str
    ) -> Dict[str, Any]:
        """Pushes or updates a file directly on a branch via GitHub Contents API."""
        import base64
        full_name = f"{owner}/{repo}"
        stmt = select(GitHubRepository, GitHubInstallation).join(
            GitHubInstallation, GitHubRepository.installation_id == GitHubInstallation.id
        ).where(
            GitHubRepository.tenant_id == tenant_id,
            GitHubRepository.full_name.ilike(full_name),
            GitHubInstallation.is_active == True
        )
        row = (await session.execute(stmt)).first()
        if not row:
            raise CrossTenantAccessError(f"Repository {full_name} not found.")

        db_repo, installation = row
        token = await self.auth_service.get_installation_access_token(
            installation_id=installation.installation_id,
            tenant_id=tenant_id,
            repositories=[repo]
        )
        headers = self._installation_headers(token)

        clean_path = path.lstrip("/")
        clean_branch = branch.replace("refs/heads/", "")

        file_sha = None
        get_res = await self._get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{clean_path}",
            headers=headers,
            params={"ref": clean_branch}
        )
        if get_res.status_code == 200:
            file_sha = get_res.json().get("sha")

        encoded_content = base64.b64encode(content.encode("utf-8")).decode("utf-8")
        payload = {
            "message": commit_message,
            "content": encoded_content,
            "branch": clean_branch
        }
        if file_sha:
            payload["sha"] = file_sha

        import httpx
        put_url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/contents/{clean_path}"
        async with httpx.AsyncClient() as client:
            resp = await client.put(put_url, headers=headers, json=payload, timeout=30.0)

        if resp.status_code in [200, 201]:
            data = resp.json()
            return {
                "commit_sha": data.get("commit", {}).get("sha"),
                "file_path": clean_path,
                "branch": clean_branch
            }
        elif resp.status_code == 403:
            raise GitHubInstallationError(
                f"GitHub App lacks write permission on {full_name} (HTTP 403). "
                f"Please update the GitHub App ('ams-code-engineering') repository permissions: "
                f"Set 'Contents' to 'Read and write', then accept the permission update."
            )
        else:
            raise GitHubInstallationError(f"Failed to commit file '{clean_path}' on {full_name}: HTTP {resp.status_code}")

    async def get_pull_request_status(
        self,
        session: AsyncSession,
        tenant_id: str,
        owner: str,
        repo: str,
        pr_number: int
    ) -> Dict[str, Any]:
        """
        Retrieves full status of a PR:
        - PR metadata (state, merged, mergeable)
        - Review statuses (approved count, changes requested count, reviewers)
        - CI / Check Runs status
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

        headers = self._installation_headers(token)

        # 1. PR Details
        pr_resp = await self._get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}", headers=headers)
        if pr_resp.status_code != 200:
            raise GitHubInstallationError(f"Failed to fetch PR #{pr_number}: HTTP {pr_resp.status_code}")
        pr_data = pr_resp.json()

        # 2. Reviews
        rev_resp = await self._get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/reviews", headers=headers)
        reviews_data = rev_resp.json() if rev_resp.status_code == 200 else []

        approved_count = sum(1 for r in reviews_data if r.get("state") == "APPROVED")
        changes_requested_count = sum(1 for r in reviews_data if r.get("state") == "CHANGES_REQUESTED")

        # 3. Commit CI status and check runs
        head_sha = pr_data.get("head", {}).get("sha", "")
        ci_summary = {"status": "unknown", "check_runs": [], "all_passed": True}

        if head_sha:
            status_data = await self.get_commit_status(session, tenant_id, owner, repo, head_sha)
            check_runs = status_data.get("check_runs", [])
            ci_state = status_data.get("state", "pending")
            
            all_passed = (
                ci_state in ["success", "pending"] and 
                all(cr.get("conclusion") in ["success", "neutral", "skipped", None] for cr in check_runs)
            )
            ci_summary = {
                "state": ci_state,
                "check_runs_count": len(check_runs),
                "check_runs": [
                    {
                        "name": cr.get("name"),
                        "status": cr.get("status"),
                        "conclusion": cr.get("conclusion")
                    }
                    for cr in check_runs[:10]
                ],
                "all_passed": all_passed
            }

        return {
            "pr_number": pr_number,
            "title": pr_data.get("title"),
            "html_url": pr_data.get("html_url"),
            "state": pr_data.get("state"),
            "merged": pr_data.get("merged", False),
            "mergeable": pr_data.get("mergeable"),
            "head_branch": pr_data.get("head", {}).get("ref"),
            "base_branch": pr_data.get("base", {}).get("ref"),
            "head_sha": head_sha,
            "reviews": {
                "approved_count": approved_count,
                "changes_requested_count": changes_requested_count,
                "total_reviews": len(reviews_data)
            },
            "ci_status": ci_summary
        }


github_service = GitHubService()
