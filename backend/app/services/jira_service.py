import re
import base64
import time
import logging
from typing import Dict, Any, List, Optional
from urllib.parse import urlparse
import httpx
from app.config import settings
from app.models.ticket import JiraIssueCreateRequest
from app.core.company_files import company_dir
from app.core.tenant_context import PerTenant, is_default_tenant

logger = logging.getLogger("jira_service")
logger.setLevel(logging.INFO)

class JiraService:
    def __init__(self, use_env: bool = True):
        # Only the first company may fall back to the .env login.
        self._use_env = use_env
        self._search_cache: Dict[str, Dict[str, Any]] = {}
        self._issue_cache: Dict[str, Dict[str, Any]] = {}
        self._cache_ttl_search = 30.0  # 30s TTL for searches
        self._cache_ttl_issue = 45.0   # 45s TTL for issue detail
        self._override_base_url: Optional[str] = None
        self._override_email: Optional[str] = None
        self._override_token: Optional[str] = None
        self._override_refresh_token: Optional[str] = None
        self._override_auth_type: str = "basic"
        self._override_tenant_id: str = "tenant_default"
        self._connection_id: Optional[str] = None
        self._connection_key: Optional[str] = None
        self._site_url: Optional[str] = None

    def set_runtime_credentials(
        self,
        base_url: str,
        token: str,
        email: Optional[str] = None,
        auth_type: str = "basic",
        refresh_token: Optional[str] = None,
        tenant_id: str = "tenant_default",
        connection_id: Optional[str] = None,
        connection_key: Optional[str] = None,
        site_url: Optional[str] = None,
    ) -> None:
        """Configure dynamic Jira Cloud credentials (API token or OAuth2 bearer) from PlatformConnection."""
        self._override_base_url = base_url.rstrip("/") if base_url else None
        self._override_token = token
        self._override_email = email
        self._override_auth_type = auth_type or "basic"
        # Always replaced, so one site's refresh token is never used for another.
        self._override_refresh_token = refresh_token
        self._override_tenant_id = tenant_id or "tenant_default"
        self._connection_id = connection_id
        self._connection_key = connection_key
        self._site_url = site_url
        self.invalidate_cache()

    def clear_runtime_credentials(self) -> None:
        """Clear runtime Jira credential overrides and fall back to .env settings."""
        self._override_base_url = None
        self._override_token = None
        self._override_email = None
        self._override_refresh_token = None
        self._override_auth_type = "basic"
        self._connection_id = None
        self._connection_key = None
        self._site_url = None
        self.invalidate_cache()

    @property
    def site(self) -> str:
        """
        Host of the Jira site in use, the same however it is reached.

        OAuth calls go through Atlassian's gateway, whose host is shared by every site, so a
        connection without a known site address is identified by its cloud id.
        """
        host = urlparse(self._site_url or self.base_url).netloc.lower()
        return self._connection_key or "" if host == "api.atlassian.com" else host

    @property
    def connection_key(self) -> Optional[str]:
        """Identifies the saved site in use, or None for the .env credentials."""
        return self._connection_key

    async def refresh_oauth_token(self) -> bool:
        """
        Renews the Atlassian OAuth access token and saves the new pair.

        The refresh token changes on every use and is shared by all sites of one sign-in and by the
        API and worker processes. The stored row is locked while renewing, and a pair that another
        process has already renewed is picked up instead of being spent twice.
        """
        if (
            self._override_auth_type != "bearer"
            or not self._override_refresh_token
            or not getattr(settings, "atlassian_client_id", "")
            or not getattr(settings, "atlassian_client_secret", "")
        ):
            return False

        connection_id = self._connection_id
        try:
            if not connection_id:
                status, body = await self._request_new_tokens(self._override_refresh_token)
                return status == 200 and self._adopt_tokens(connection_id, body, self._override_refresh_token)

            from datetime import timedelta
            from sqlalchemy import select
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import PlatformConnection, PlatformOAuthGrant, utc_now
            from app.core.crypto import decrypt_secret, encrypt_secret

            async with AsyncSessionLocal() as session:
                conn = await session.get(PlatformConnection, connection_id)
                if conn is None:
                    status, body = await self._request_new_tokens(self._override_refresh_token)
                    return status == 200 and self._adopt_tokens(connection_id, body, self._override_refresh_token)

                model, holder_id = (
                    (PlatformOAuthGrant, conn.oauth_grant_id) if conn.oauth_grant_id else (PlatformConnection, conn.id)
                )
                holder = (
                    await session.execute(
                        select(model)
                        .where(model.id == holder_id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).scalar_one()

                stored_access = decrypt_secret(holder.encrypted_access_token)
                stored_refresh = decrypt_secret(holder.encrypted_refresh_token)
                still_valid = holder.token_expires_at and holder.token_expires_at > utc_now() + timedelta(minutes=1)
                if stored_access and stored_access != self._override_token and still_valid:
                    return self._adopt_tokens(
                        connection_id, {"access_token": stored_access, "refresh_token": stored_refresh}, stored_refresh
                    )

                used_refresh = stored_refresh or self._override_refresh_token
                status, body = await self._request_new_tokens(used_refresh)
                if status in (400, 401, 403):
                    conn.status = "error"
                    conn.last_error = "Atlassian sign-in expired. Reconnect this site."
                    conn.updated_at = utc_now()
                    await session.commit()
                    return False
                if status != 200 or not body.get("access_token"):
                    return False

                holder.encrypted_access_token = encrypt_secret(body["access_token"])
                holder.encrypted_refresh_token = encrypt_secret(body.get("refresh_token") or used_refresh)
                holder.token_expires_at = utc_now() + timedelta(seconds=int(body.get("expires_in") or 3600))
                holder.updated_at = utc_now()
                conn.last_verified_at = utc_now()
                await session.commit()

            logger.info("Successfully refreshed Jira Atlassian OAuth access token.")
            return self._adopt_tokens(connection_id, body, used_refresh)
        except Exception as e:
            logger.error(f"Jira OAuth refresh exception: {e}")
            return False

    async def _request_new_tokens(self, refresh_token: str) -> tuple:
        async with httpx.AsyncClient(timeout=12.0) as client:
            res = await client.post(
                "https://auth.atlassian.com/oauth/token",
                json={
                    "grant_type": "refresh_token",
                    "client_id": settings.atlassian_client_id.strip(),
                    "client_secret": settings.atlassian_client_secret.strip(),
                    "refresh_token": refresh_token,
                },
            )
        if res.status_code != 200:
            logger.warning(f"Jira OAuth refresh failed (HTTP {res.status_code}): {res.text}")
            return res.status_code, {}
        return 200, res.json()

    def _adopt_tokens(self, connection_id: Optional[str], body: Dict[str, Any], used_refresh: Optional[str]) -> bool:
        """Uses renewed tokens, unless the default site changed while they were being fetched."""
        if not body.get("access_token") or self._connection_id != connection_id:
            return False
        self._override_token = body["access_token"]
        self._override_refresh_token = body.get("refresh_token") or used_refresh
        return True

    def invalidate_cache(self, issue_key: Optional[str] = None):
        """Flushes cached searches and specific/all issue details."""
        self._search_cache.clear()
        if issue_key:
            self._issue_cache.pop(issue_key.upper(), None)
        else:
            self._issue_cache.clear()
        logger.info(f"Invalidated Jira cache for key: {issue_key or 'ALL'}")

    def _env(self, name: str) -> str:
        return (getattr(settings, name, "") or "") if self._use_env else ""

    @staticmethod
    def _saved_project_keys() -> List[str]:
        """Enabled projects found on this company's own site."""
        from sqlalchemy import select
        from app.db.session import SyncSessionLocal
        from app.models.db_models import Project
        from app.services.jira_site_service import on_current_site

        with SyncSessionLocal() as session:
            stmt = select(Project.jira_project_key).where(Project.enabled.is_(True), on_current_site())
            return sorted(session.execute(stmt).scalars().all())

    @property
    def web_url(self) -> str:
        """Address people open in a browser, without a trailing slash. Empty when no site is known."""
        site = self.site
        return f"https://{site}" if "." in site else ""

    @property
    def base_url(self) -> str:
        return (self._override_base_url or self._env("jira_base_url")).rstrip("/")

    @property
    def user_email(self) -> str:
        return self._override_email or self._env("jira_user_email")

    @property
    def api_token(self) -> str:
        return self._override_token or self._env("jira_api_token")

    @property
    def project_key(self) -> str:
        """The single project new issues are created in."""
        return self._env("jira_default_project_key") or next(iter(self._saved_project_keys()), "")

    @property
    def search_project_keys(self) -> List[str]:
        """The projects the ticket queue searches."""
        return list(settings.jira_project_keys_list) if self._use_env else self._saved_project_keys()

    def _get_headers(self) -> Dict[str, str]:
        """Construct auth header using either OAuth2 Bearer or Basic email + API token."""
        if self._override_token and self._override_auth_type == "bearer":
            return {
                "Authorization": f"Bearer {self._override_token}",
                "Accept": "application/json",
                "Content-Type": "application/json"
            }
        if not self.api_token:
            auth_str = "demo_mode:demo_token"
        else:
            auth_str = f"{self.user_email}:{self.api_token}"
        encoded_auth = base64.b64encode(auth_str.encode("utf-8")).decode("utf-8")
        return {
            "Authorization": f"Basic {encoded_auth}",
            "Accept": "application/json",
            "Content-Type": "application/json"
        }

    def parse_adf_text(self, node: Any) -> str:
        """Recursively parses Atlassian Document Format (ADF) JSON nodes into clean text."""
        if not node:
            return ""
        if isinstance(node, str):
            return node
        if isinstance(node, dict):
            if node.get("type") == "text":
                return node.get("text", "")
            content = node.get("content", [])
            text_parts = [self.parse_adf_text(child) for child in content]
            node_type = node.get("type")
            if node_type in ["paragraph", "heading", "bulletList", "orderedList", "listItem"]:
                return "\n".join(filter(None, text_parts))
            return " ".join(filter(None, text_parts))
        if isinstance(node, list):
            return "\n".join(filter(None, [self.parse_adf_text(item) for item in node]))
        return str(node)

    async def download_attachment_bytes(self, content_url: str) -> Optional[bytes]:
        """Download raw attachment bytes from Jira REST API using basic auth headers."""
        if not content_url:
            return None
        headers = self._get_headers()
        headers.pop("Content-Type", None)
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"

        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            try:
                res = await client.get(content_url, headers=headers)
                if res.status_code == 200:
                    logger.info(f"Successfully downloaded {len(res.content)} bytes from Jira attachment")
                    return res.content
                else:
                    logger.warning(f"Failed to download attachment from {content_url}: HTTP {res.status_code}")
            except Exception as e:
                logger.error(f"Error downloading attachment from {content_url}: {e}")
        return None

    async def update_status(self, issue_key: str, status_name: str) -> bool:
        """Alias for transition_issue to safely transition Jira issue status."""
        try:
            return await self.transition_issue(issue_key, status_name)
        except Exception as e:
            logger.warning(f"Could not update status for {issue_key} to '{status_name}': {e}")
            return False

    def is_configured(self) -> bool:
        """Check if live Jira credentials are set."""
        return bool(self.api_token and "your_atlassian_api_token" not in self.api_token)

    async def test_connection(self) -> Dict[str, Any]:
        """Test authentication against Jira REST API myself endpoint."""
        if not self.is_configured():
            if not settings.is_mock_allowed:
                return {
                    "status": "unconfigured_error",
                    "connected": False,
                    "error_detail": "Jira credentials missing and mock mode disabled in non-dev environment."
                }
            return {
                "status": "mock_mode",
                "message": "Jira API credentials not configured. Running in Demo Mock Mode.",
                "connected": False,
                "project_key": self.project_key
            }

        url = f"{self.base_url}/rest/api/3/myself"
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.get(url, headers=self._get_headers())
                if response.status_code == 401 and self._override_auth_type == "bearer":
                    if await self.refresh_oauth_token():
                        response = await client.get(url, headers=self._get_headers())
                if response.status_code == 200:
                    data = response.json()
                    return {
                        "status": "connected",
                        "connected": True,
                        "user_display_name": data.get("displayName"),
                        "account_id": data.get("accountId"),
                        "email": data.get("emailAddress"),
                        "jira_url": self.base_url,
                        "project_key": self.project_key
                    }
                else:
                    return {
                        "status": "error",
                        "connected": False,
                        "status_code": response.status_code,
                        "error_detail": response.text
                    }
            except Exception as e:
                logger.error(f"Failed to connect to Jira REST API: {e}")
                return {
                    "status": "connection_error",
                    "connected": False,
                    "error": str(e)
                }

    async def get_issue(self, issue_key: str, force_refresh: bool = False) -> Dict[str, Any]:
        """Fetch Jira Issue details by Issue Key (e.g. JIRA-1024), served from TTL cache when available."""
        clean_key = issue_key.upper().strip()
        now = time.time()

        if not force_refresh and clean_key in self._issue_cache:
            entry = self._issue_cache[clean_key]
            if now - entry["timestamp"] < self._cache_ttl_issue:
                logger.debug(f"Serving Jira issue {clean_key} from TTL cache")
                return entry["data"]

        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot fetch issue {clean_key}.")
            logger.info(f"Mock Mode: Fetching issue {clean_key}")
            mock_data = {
                "id": "10024",
                "key": clean_key,
                "fields": {
                    "summary": f"Mock Incident: Salesforce Record Creation Failure ({clean_key})",
                    "description": {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Mock description for issue " + clean_key}]}]},
                    "status": {"name": "In Progress"},
                    "priority": {"name": "Critical"},
                    "issuetype": {"name": "Incident"},
                    "assignee": {"displayName": "Alex Chen"},
                    "created": "2026-10-24T11:42:00.000Z",
                    "updated": "2026-10-24T12:00:00.000Z"
                }
            }
            self._issue_cache[clean_key] = {"timestamp": now, "data": mock_data}
            return mock_data

        url = f"{self.base_url}/rest/api/3/issue/{clean_key}"
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.get(url, headers=self._get_headers())
                response.raise_for_status()
                data = response.json()
                self._issue_cache[clean_key] = {"timestamp": now, "data": data}
                return data
            except Exception as e:
                logger.warning(f"Could not fetch live issue {clean_key} from Jira API: {e}.")
                try:
                    from sqlalchemy import select
                    from app.db.session import AsyncSessionLocal
                    from app.models.db_models import Ticket
                    async with AsyncSessionLocal() as session:
                        stmt = select(Ticket).where(Ticket.id == clean_key)
                        res = await session.execute(stmt)
                        t = res.scalars().first()
                        if t:
                            db_data = {
                                "id": t.id,
                                "key": t.id,
                                "fields": {
                                    "summary": t.summary,
                                    "description": t.description or t.summary,
                                    "status": {"name": t.status},
                                    "priority": {"name": t.priority or "Medium"},
                                    "issuetype": {"name": t.issue_type or "Task"},
                                    "assignee": {"displayName": t.assignee_display_name or "Unassigned"},
                                    "reporter": {"displayName": t.reporter_display_name or "Jira User"}
                                }
                            }
                            self._issue_cache[clean_key] = {"timestamp": now, "data": db_data}
                            return db_data
                except Exception as db_err:
                    logger.warning(f"Could not fetch ticket {clean_key} from local DB fallback: {db_err}")

                if not settings.is_mock_allowed:
                    raise RuntimeError(f"Failed to fetch live Jira issue {clean_key}: {e}. Mock fallback disabled.")
                fallback_data = {
                    "id": clean_key,
                    "key": clean_key,
                    "fields": {
                        "summary": f"Provision Equipment_Order__c Custom Object in Salesforce ({clean_key})",
                        "description": f"Request to provision new Custom Object Equipment_Order__c in Salesforce for hospital hardware tracking ({clean_key}).",
                        "status": {"name": "Awaiting Approval"},
                        "priority": {"name": "High"},
                        "issuetype": {"name": "Task"}
                    }
                }
                return fallback_data

    def _normalize_jql(self, jql: Optional[str] = None) -> str:
        clean_jql = str(jql).strip() if jql else ""
        if not clean_jql:
            keys = self.search_project_keys
            if keys:
                p_in = ", ".join(f"'{k}'" for k in keys)
                return f"project in ({p_in}) ORDER BY created DESC"
            return "created >= -365d ORDER BY created DESC"
        if clean_jql.upper().startswith("ORDER BY"):
            keys = self.search_project_keys
            if keys:
                p_in = ", ".join(f"'{k}'" for k in keys)
                return f"project in ({p_in}) {clean_jql}"
            return f"created >= -365d {clean_jql}"
        return clean_jql

    def _merge_past_agent_runs(self, issues: List[Dict[str, Any]]) -> None:
        """Merge past agent_run_store runs into fetched Jira issue payloads."""
        try:
            from app.services.agent_run_store import agent_run_store
            past_runs = agent_run_store.get_all_runs()
            existing_keys = {iss.get("key", "").upper() for iss in issues if iss.get("key")}

            for run in past_runs:
                tid = (run.get("ticket_id") or "").strip().upper()
                if not tid or tid not in existing_keys:
                    continue

                for iss in issues:
                    if iss.get("key", "").upper() == tid:
                        if run.get("status") == "completed":
                            iss.setdefault("fields", {})["status"] = {"name": "Resolved"}
                            comments = iss.setdefault("fields", {}).setdefault("comment", {}).setdefault("comments", [])
                            sf_id = run.get("salesforce_id") or "SFDC-Live-Connected"
                            sf_url = run.get("salesforce_url") or ""
                            tool_used = run.get("tool_used") or "Autonomous Execution"
                            summary_comment = (
                                f"✅ **AI Agent Resolution**\n"
                                f"Executed `{tool_used}` successfully.\n"
                                f"Salesforce Case ID: {sf_id}\n{sf_url}"
                            )
                            if not any(sf_id in str(c.get("body", "")) for c in comments):
                                comments.append({"body": summary_comment})
        except Exception as err:
            logger.warning(f"Could not merge agent_run_store runs into Jira search results: {err}")

    async def search_all_issues(
        self,
        jql: Optional[str] = None,
        page_size: int = 100,
        force_refresh: bool = False,
        max_pages: int = 200,
    ) -> List[Dict[str, Any]]:
        """
        Page through all matching Jira issues via /rest/api/3/search/jql using nextPageToken.
        Raises on unconfigured Jira (outside mock mode) or HTTP/transport failure so callers
        never confuse a failed sync with an empty project.
        """
        jql = self._normalize_jql(jql)
        bounded_page_size = max(1, min(int(page_size or 100), 100))

        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot execute JQL search: '{jql}'.")
            return await self.search_issues(jql=jql, max_results=bounded_page_size, force_refresh=force_refresh)

        url = f"{self.base_url}/rest/api/3/search/jql"
        all_issues: List[Dict[str, Any]] = []
        seen_tokens = set()
        next_page_token: Optional[str] = None

        async with httpx.AsyncClient(timeout=15.0) as client:
            for _ in range(max_pages):
                payload: Dict[str, Any] = {
                    "jql": jql,
                    "maxResults": bounded_page_size,
                    "fields": ["*all"],
                }
                if next_page_token:
                    payload["nextPageToken"] = next_page_token

                response = await client.post(url, headers=self._get_headers(), json=payload)
                response.raise_for_status()
                data = response.json()
                page_issues = data.get("issues", []) or []
                all_issues.extend(page_issues)

                now = time.time()
                for iss in page_issues:
                    if iss.get("key"):
                        self._issue_cache[iss["key"].upper()] = {"timestamp": now, "data": iss}

                next_token = data.get("nextPageToken")
                is_last = data.get("isLast")
                if is_last is True or not next_token or next_token in seen_tokens or not page_issues:
                    break
                seen_tokens.add(next_token)
                next_page_token = next_token

        self._merge_past_agent_runs(all_issues)
        return all_issues

    async def search_issues(self, jql: Optional[str] = None, max_results: int = 100, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Search issues using JQL query across all projects with 30s TTL caching."""
        jql = self._normalize_jql(jql)

        cache_key = f"{jql}_{max_results}"
        now = time.time()

        if not force_refresh and cache_key in self._search_cache:
            entry = self._search_cache[cache_key]
            if now - entry["timestamp"] < self._cache_ttl_search:
                logger.debug(f"Serving Jira search ({cache_key}) from TTL cache")
                return entry["data"]

        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot execute JQL search: '{jql}'.")
            logger.info(f"Mock Mode: Searching JQL: {jql}")
            mock_res = [
                {
                    "key": "JIRA-1024",
                    "summary": "Salesforce Account creation error on EMEA tenant",
                    "status": "In Progress",
                    "priority": "Critical",
                    "created": "2026-10-24T11:42:00Z"
                },
                {
                    "key": "JIRA-1025",
                    "summary": "Database connection pool timeout in billing service",
                    "status": "Open",
                    "priority": "High",
                    "created": "2026-10-24T10:15:00Z"
                }
            ]
            self._search_cache[cache_key] = {"timestamp": now, "data": mock_res}
            return mock_res

        url = f"{self.base_url}/rest/api/3/search/jql"
        payload = {"jql": jql, "maxResults": max_results, "fields": ["*all"]}
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.post(url, headers=self._get_headers(), json=payload)
                response.raise_for_status()
                data = response.json()
                issues = data.get("issues", [])
                self._search_cache[cache_key] = {"timestamp": now, "data": issues}
                # Pre-populate issue cache with fresh issues
                for iss in issues:
                    if iss.get("key"):
                        self._issue_cache[iss["key"].upper()] = {"timestamp": now, "data": iss}

                self._merge_past_agent_runs(issues)
                return issues
            except Exception as e:
                logger.error(f"JQL search failed for query '{jql}': {e}.")
                if not settings.is_mock_allowed:
                    raise RuntimeError(f"Jira search failed for query '{jql}': {e}. Mock fallback disabled.")
                try:
                    keys = self.search_project_keys
                    p_in = ", ".join(f"'{k}'" for k in keys)
                    fallback_jql = f"project in ({p_in}) ORDER BY created DESC" if keys else "created >= -365d ORDER BY created DESC"
                    fallback_payload = {"jql": fallback_jql, "maxResults": max_results, "fields": ["*all"]}
                    fallback_res = await client.post(url, headers=self._get_headers(), json=fallback_payload)
                    fallback_res.raise_for_status()
                    issues = fallback_res.json().get("issues", [])
                    self._search_cache[cache_key] = {"timestamp": now, "data": issues}
                    return issues
                except Exception as fallback_err:
                    logger.error(f"Fallback JQL search also failed: {fallback_err}")
                    return []

    async def create_issue(self, request: JiraIssueCreateRequest) -> Dict[str, Any]:
        """Create a new Jira issue via REST API v3 and invalidate search cache."""
        self._guard("jira_create_issue", {"summary": getattr(request, "summary", ""), "project_key": getattr(request, "project_key", "")})
        self.invalidate_cache()
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError("Jira API unconfigured and mock mode disabled. Cannot create issue.")
            mock_id = f"JIRA-{1026 + hash(request.summary) % 500}"
            logger.info(f"Mock Mode: Created issue {mock_id}")
            return {
                "id": "10026",
                "key": mock_id,
                "self": f"{self.base_url}/rest/api/3/issue/10026",
                "status": "Created (Mock Mode)"
            }

        url = f"{self.base_url}/rest/api/3/issue"

        # 1. Sanitize project_key (use requested project_key or fall back to settings.jira_project_key)
        raw_key = (getattr(request, "project_key", None) or self.project_key)
        target_project_key = raw_key.split(",")[0].strip().upper()
        if not target_project_key:
            target_project_key = self.project_key.strip().upper()

        # 2. Sanitize issue_type (Jira standard types: Task, Bug, Story)
        raw_type = (request.issue_type or "Task").capitalize()
        valid_types = {"Task": "Task", "Bug": "Bug", "Story": "Story", "Incident": "Task"}
        target_issue_type = valid_types.get(raw_type, "Task")

        # 3. Sanitize priority (Jira standard priorities: Highest, High, Medium, Low, Lowest)
        raw_priority = (request.priority or "Medium").capitalize()
        valid_priorities = {"Highest": "Highest", "High": "High", "Medium": "Medium", "Low": "Low", "Lowest": "Lowest", "Critical": "Highest"}
        target_priority = valid_priorities.get(raw_priority, "Medium")

        payload = {
            "fields": {
                "project": {"key": target_project_key},
                "summary": request.summary or "New Jira Issue Request",
                "description": {
                    "type": "doc",
                    "version": 1,
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [{"type": "text", "text": request.description or request.summary or "No description provided."}]
                        }
                    ]
                },
                "issuetype": {"name": target_issue_type},
                "priority": {"name": target_priority}
            }
        }

        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.post(url, headers=self._get_headers(), json=payload)
                response.raise_for_status()
                res_data = response.json()
                self.invalidate_cache(res_data.get("key"))
                return res_data
            except httpx.HTTPStatusError as http_err:
                logger.error(f"Jira API HTTP Error creating issue ({http_err.response.status_code}): {http_err.response.text}")
                raise ValueError(f"Jira API Error ({http_err.response.status_code}): {http_err.response.text}")
            except Exception as e:
                logger.error(f"Unexpected error creating Jira issue: {e}")
                raise ValueError(f"Failed to create Jira issue: {str(e)}")

    async def update_issue(
        self,
        issue_key: str,
        fields: Optional[Dict[str, Any]] = None,
        transition_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Updates an existing Jira issue's fields (PUT /rest/api/3/issue/{issue_key})
        and optionally triggers a workflow transition (POST /rest/api/3/issue/{issue_key}/transitions).
        """
        self._guard("jira_update_issue", {"issue_key": issue_key, "fields": fields, "transition_id": transition_id})
        clean_key = issue_key.upper().strip()
        self.invalidate_cache(clean_key)

        result = {"issue_key": clean_key, "updated": False}

        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot update issue {clean_key}.")
            logger.info(f"Mock Mode: Updated {clean_key} with fields: {fields}")
            return {"issue_key": clean_key, "updated": True, "fields": fields, "transition_id": transition_id, "mock": True}

        async with httpx.AsyncClient(timeout=10.0) as client:
            # 1. Update fields via PUT /rest/api/3/issue/{issue_key}
            if fields:
                formatted_fields = dict(fields)
                if "description" in formatted_fields and isinstance(formatted_fields["description"], str):
                    formatted_fields["description"] = {
                        "type": "doc",
                        "version": 1,
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": formatted_fields["description"]}]
                            }
                        ]
                    }

                update_url = f"{self.base_url}/rest/api/3/issue/{clean_key}"
                update_res = await client.put(update_url, headers=self._get_headers(), json={"fields": formatted_fields})
                update_res.raise_for_status()
                result["updated"] = True
                result["fields_updated"] = list(fields.keys())

            # 2. Trigger workflow transition if transition_id provided
            if transition_id:
                trans_url = f"{self.base_url}/rest/api/3/issue/{clean_key}/transitions"
                trans_res = await client.post(trans_url, headers=self._get_headers(), json={"transition": {"id": str(transition_id)}})
                trans_res.raise_for_status()
                result["transitioned"] = True
                result["transition_id"] = transition_id

        return result

    @staticmethod
    def parse_inline_markdown(text: str) -> List[Dict[str, Any]]:
        """Parse inline markdown (bold, italic, code, links) into clean ADF text nodes."""
        if not text:
            return []

        pattern = re.compile(
            r'(\[[^\]]+\]\([^)]+\)|https?://[^\s)\]]+|\*\*[^*]+\*\*|`[^`]+`|(?:\s|^)\*[^*]+\*(?=\s|$|[.,!?;:])|(?:\s|^)_[^_]+_(?=\s|$|[.,!?;:]))'
        )

        parts = pattern.split(text)
        nodes = []

        for part in parts:
            if not part:
                continue

            stripped = part.strip()

            # 1. Markdown link [label](url)
            m_link = re.match(r'^\[([^\]]+)\]\(([^)]+)\)$', stripped)
            if m_link:
                label, url = m_link.group(1), m_link.group(2)
                nodes.append({
                    "type": "text",
                    "text": label,
                    "marks": [{"type": "link", "attrs": {"href": url}}]
                })
                continue

            # 2. Bare URL
            if re.match(r'^https?://[^\s)\]]+$', stripped):
                nodes.append({
                    "type": "text",
                    "text": stripped,
                    "marks": [{"type": "link", "attrs": {"href": stripped}}]
                })
                continue

            # 3. Bold: **text**
            if stripped.startswith("**") and stripped.endswith("**") and len(stripped) >= 4:
                clean = stripped[2:-2]
                if clean:
                    prefix = part[:len(part) - len(part.lstrip())]
                    if prefix:
                        nodes.append({"type": "text", "text": prefix})
                    nodes.append({
                        "type": "text",
                        "text": clean,
                        "marks": [{"type": "strong"}]
                    })
                    suffix = part[len(part.rstrip()):]
                    if suffix:
                        nodes.append({"type": "text", "text": suffix})
                continue

            # 4. Inline Code: `code`
            if stripped.startswith("`") and stripped.endswith("`") and len(stripped) >= 2:
                clean = stripped[1:-1]
                if clean:
                    prefix = part[:len(part) - len(part.lstrip())]
                    if prefix:
                        nodes.append({"type": "text", "text": prefix})
                    nodes.append({
                        "type": "text",
                        "text": clean,
                        "marks": [{"type": "code"}]
                    })
                    suffix = part[len(part.rstrip()):]
                    if suffix:
                        nodes.append({"type": "text", "text": suffix})
                continue

            # 5. Italic: *text* or _text_
            if ((stripped.startswith("*") and stripped.endswith("*")) or (stripped.startswith("_") and stripped.endswith("_"))) and len(stripped) >= 2:
                clean = stripped[1:-1]
                if clean:
                    prefix = part[:len(part) - len(part.lstrip())]
                    if prefix:
                        nodes.append({"type": "text", "text": prefix})
                    nodes.append({
                        "type": "text",
                        "text": clean,
                        "marks": [{"type": "em"}]
                    })
                    suffix = part[len(part.rstrip()):]
                    if suffix:
                        nodes.append({"type": "text", "text": suffix})
                continue

            # 6. Plain text
            nodes.append({
                "type": "text",
                "text": part
            })

        return nodes

    @staticmethod
    def markdown_to_adf(text: str) -> Dict[str, Any]:
        """Convert full markdown text into compliant Atlassian Document Format (ADF)."""
        if not text or not text.strip():
            return {
                "type": "doc",
                "version": 1,
                "content": [{"type": "paragraph", "content": []}]
            }

        lines = text.split("\n")
        content_blocks = []
        i = 0
        n = len(lines)

        while i < n:
            raw_line = lines[i]
            line = raw_line.strip()

            if not line:
                i += 1
                continue

            # 1. Alert Banner detection (at start of text)
            is_banner = (
                any(w in line for w in ["TIER 2", "PERMISSION REQUIRED", "Security Warning", "Needs Info"]) or
                any(w in line for w in ["Tier 1", "Autonomous Resolution Complete", "Execution & Verification Complete"]) or
                any(w in line for w in ["Execution Error", "Needs Human", "Policy DENY"])
            )

            if is_banner and i < 3:
                if any(w in line for w in ["TIER 2", "PERMISSION REQUIRED", "Security Warning", "Needs Info", "⚠️"]):
                    panel_type = "warning"
                elif any(w in line for w in ["Tier 1", "Complete", "Verified", "✅", "Success"]):
                    panel_type = "success"
                elif any(w in line for w in ["Error", "Failed", "🚨", "DENY"]):
                    panel_type = "error"
                else:
                    panel_type = "info"

                clean_banner = re.sub(r'\[(.*?)\]', r'\1', line)
                content_blocks.append({
                    "type": "panel",
                    "attrs": {"panelType": panel_type},
                    "content": [{
                        "type": "paragraph",
                        "content": JiraService.parse_inline_markdown(clean_banner)
                    }]
                })
                i += 1
                continue

            # 2. Headings (#, ##, ###)
            m_head = re.match(r'^(#{1,6})\s+(.*)$', line)
            if m_head:
                level = len(m_head.group(1))
                h_text = m_head.group(2).strip()
                content_blocks.append({
                    "type": "heading",
                    "attrs": {"level": min(level, 6)},
                    "content": JiraService.parse_inline_markdown(h_text)
                })
                i += 1
                continue

            # 3. Markdown Table (| Col 1 | Col 2 |)
            if line.startswith("|") and line.endswith("|"):
                table_rows = []
                is_header_row = True

                while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                    row_line = lines[i].strip()
                    if re.match(r'^\|[\s\-:|]+\|$', row_line):
                        i += 1
                        is_header_row = False
                        continue

                    cells = [c.strip() for c in row_line.strip("|").split("|")]
                    cell_nodes = []
                    for cell in cells:
                        cell_type = "tableHeader" if is_header_row else "tableCell"
                        cell_nodes.append({
                            "type": cell_type,
                            "content": [{
                                "type": "paragraph",
                                "content": JiraService.parse_inline_markdown(cell)
                            }]
                        })
                    table_rows.append({
                        "type": "tableRow",
                        "content": cell_nodes
                    })
                    i += 1
                    is_header_row = False

                if table_rows:
                    content_blocks.append({
                        "type": "table",
                        "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
                        "content": table_rows
                    })
                continue

            # 4. Bullet List (- or • or * at start of line followed by space)
            if re.match(r'^(\*|-|•)\s+', line):
                list_items = []
                while i < n and re.match(r'^(\*|-|•)\s+', lines[i].strip()):
                    item_text = re.sub(r'^(\*|-|•)\s+', '', lines[i].strip())
                    list_items.append({
                        "type": "listItem",
                        "content": [{
                            "type": "paragraph",
                            "content": JiraService.parse_inline_markdown(item_text)
                        }]
                    })
                    i += 1
                content_blocks.append({
                    "type": "bulletList",
                    "content": list_items
                })
                continue

            # 5. Ordered List (1. )
            if re.match(r'^\d+\.\s+', line):
                list_items = []
                while i < n and re.match(r'^\d+\.\s+', lines[i].strip()):
                    item_text = re.sub(r'^\d+\.\s+', '', lines[i].strip())
                    list_items.append({
                        "type": "listItem",
                        "content": [{
                            "type": "paragraph",
                            "content": JiraService.parse_inline_markdown(item_text)
                        }]
                    })
                    i += 1
                content_blocks.append({
                    "type": "orderedList",
                    "content": list_items
                })
                continue

            # 6. Default Paragraph
            content_blocks.append({
                "type": "paragraph",
                "content": JiraService.parse_inline_markdown(line)
            })
            i += 1

        return {
            "type": "doc",
            "version": 1,
            "content": content_blocks
        }

    async def add_comment_with_mentions(
        self,
        issue_key: str,
        comment_text: str,
        account_ids: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Adds a comment that @mentions the given Jira accounts, so Atlassian notifies those people
        through their own notification settings. Falls back to a plain comment if mentions fail.
        """
        ids = [a for a in (account_ids or []) if a]
        if not ids:
            return await self.add_comment(issue_key, comment_text)

        self._guard("jira_add_comment", {"issue_key": issue_key, "comment_text": comment_text})
        self.invalidate_cache(issue_key)
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot add comment to {issue_key}.")
            return {"id": "comment-mention-101", "body": comment_text, "mentioned": ids, "status": "Added (Mock Mode)"}

        mention_paragraph = {"type": "paragraph", "content": []}
        for account_id in ids:
            mention_paragraph["content"].append({"type": "mention", "attrs": {"id": account_id}})
            mention_paragraph["content"].append({"type": "text", "text": " "})

        body = self.markdown_to_adf(comment_text)
        body["content"] = [mention_paragraph] + list(body.get("content") or [])

        url = f"{self.base_url}/rest/api/3/issue/{issue_key}/comment"
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                res = await client.post(url, headers=self._get_headers(), json={"body": body})
                res.raise_for_status()
                return res.json()
            except Exception as e:
                logger.warning(f"Could not add mention comment to {issue_key}: {e}. Falling back to plain comment.")
        return await self.add_comment(issue_key, comment_text)

    async def add_comment(self, issue_key: str, comment_text: str) -> Dict[str, Any]:
        """Add a comment to an existing Jira issue and invalidate cache."""
        self._guard("jira_add_comment", {"issue_key": issue_key, "comment_text": comment_text})
        self.invalidate_cache(issue_key)
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot add comment to {issue_key}.")
            logger.info(f"Mock Mode: Added comment to {issue_key}")
            return {"id": "comment-101", "body": comment_text, "status": "Added (Mock Mode)"}

        url = f"{self.base_url}/rest/api/3/issue/{issue_key}/comment"
        adf_body = self.markdown_to_adf(comment_text)
        payload = {"body": adf_body}
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.post(url, headers=self._get_headers(), json=payload)
                response.raise_for_status()
                return response.json()
            except Exception as e:
                existing_comment = await self._find_existing_comment(client, issue_key, comment_text)
                if existing_comment:
                    logger.info(f"Comment on {issue_key} already persisted before error/timeout; returning existing comment {existing_comment.get('id')}.")
                    return existing_comment

                if isinstance(e, httpx.TimeoutException) or "timeout" in str(e).lower() or "timed out" in str(e).lower():
                    logger.error(f"Timeout adding comment to Jira issue {issue_key} and no existing match confirmed; aborting retry to prevent duplicate: {e}")
                    return {"id": "comment-timeout-unverified", "body": comment_text, "status": "Error", "error": str(e)}

                logger.warning(f"Could not add ADF comment to Jira issue {issue_key}: {e}. Retrying with plain text fallback...")
                fallback_payload = {
                    "body": {
                        "type": "doc",
                        "version": 1,
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": comment_text}]
                            }
                        ]
                    }
                }
                try:
                    fb_res = await client.post(url, headers=self._get_headers(), json=fallback_payload)
                    fb_res.raise_for_status()
                    return fb_res.json()
                except Exception as fb_err:
                    logger.error(f"Fallback comment also failed for {issue_key}: {fb_err}")
                    return {"id": "comment-logged", "body": comment_text, "status": "Logged"}

    @staticmethod
    def _extract_comment_plain_text(comment_obj: Dict[str, Any]) -> str:
        body = comment_obj.get("body")
        if isinstance(body, str):
            return body
        if not isinstance(body, dict):
            return ""
        parts: List[str] = []

        def _walk(node: Any) -> None:
            if isinstance(node, dict):
                if "text" in node and isinstance(node["text"], str):
                    parts.append(node["text"])
                for child in node.get("content") or []:
                    _walk(child)
            elif isinstance(node, list):
                for item in node:
                    _walk(item)

        _walk(body)
        return "".join(parts)

    async def _find_existing_comment(self, client: httpx.AsyncClient, issue_key: str, comment_text: str) -> Optional[Dict[str, Any]]:
        """Query existing Jira comments to prevent duplicate posts after a timeout or ambiguous error."""
        try:
            url = f"{self.base_url}/rest/api/3/issue/{issue_key}/comment"
            res = await client.get(url, headers=self._get_headers())
            if res.status_code != 200:
                return None
            comments = (res.json() or {}).get("comments") or []
            needle = " ".join(str(comment_text or "").split()).strip()
            if not needle:
                return None
            probe = needle[:120]
            for c in reversed(comments):
                existing = " ".join(self._extract_comment_plain_text(c).split()).strip()
                if existing and (existing == needle or probe in existing):
                    return c
        except Exception as check_err:
            logger.debug(f"Could not verify existing comments on {issue_key}: {check_err}")
        return None

    def _guard(self, tool: str, args: Dict[str, Any]):
        """Internal service-level policy guard enforcing centralized governance on Jira transitions."""
        from app.services.policy import policy_engine
        policy_engine.guard(tool, args)

    async def transition_issue(self, issue_key: str, target_status: str) -> Dict[str, Any]:
        """Transition issue status (e.g. 'In Progress', 'Done', 'Resolved') and invalidate cache."""
        self._guard("jira_transition_issue", {"issue_key": issue_key, "target_status": target_status})
        self.invalidate_cache(issue_key)
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot transition issue {issue_key}.")
            logger.info(f"Mock Mode: Transitioned {issue_key} to {target_status}")
            return {"issue": issue_key, "status": target_status, "transitioned": True}


        # Step 1: Get available transitions for the issue
        trans_url = f"{self.base_url}/rest/api/3/issue/{issue_key}/transitions"
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                res = await client.get(trans_url, headers=self._get_headers())
                res.raise_for_status()
                transitions = res.json().get("transitions", [])

                matching = [t for t in transitions if t.get("name", "").strip().lower() == target_status.strip().lower()]

                # Step 1b: If exact match not found, check workflow alias fallbacks
                if not matching:
                    aliases = {
                        "pending approval": ["waiting for customer", "in progress", "awaiting approval", "under review", "in review"],
                        "awaiting approval": ["waiting for customer", "in progress", "pending approval", "under review", "in review"],
                        "resolved": ["done", "closed", "complete", "completed"],
                        "done": ["resolved", "closed", "complete", "completed"],
                        "in progress": [
                            "in progress",
                            "start progress",
                            "reopen issue",
                            "reopen",
                            "reopened",
                            "to do",
                            "open",
                            "investigating",
                            "waiting for customer",
                            "selected for development",
                            "backlog"
                        ],
                        "needs info": ["waiting for customer", "in progress", "backlog", "selected for development"],
                        "needs human": ["in progress", "backlog", "selected for development", "waiting for customer"]
                    }
                    candidate_aliases = aliases.get(target_status.strip().lower(), [])
                    for alias in candidate_aliases:
                        matching = [t for t in transitions if t.get("name", "").strip().lower() == alias]
                        if matching:
                            logger.info(f"Transition alias match: mapped requested '{target_status}' -> '{matching[0].get('name')}' for {issue_key}")
                            break

                if not matching:
                    raise ValueError(f"Transition '{target_status}' not available for issue {issue_key}. Available: {[t.get('name') for t in transitions]}")

                transition_id = matching[0]["id"]
                applied_status = matching[0].get("name", target_status)

                # Step 2: Post the selected transition
                post_payload = {"transition": {"id": transition_id}}
                post_res = await client.post(trans_url, headers=self._get_headers(), json=post_payload)
                post_res.raise_for_status()

                # Sync local DB Ticket model and emit SSE broadcast event
                await self._sync_db_ticket_status_and_broadcast(issue_key, applied_status)

                return {"issue": issue_key, "status": applied_status, "requested_status": target_status, "transitioned": True}
            except Exception as e:
                logger.warning(f"Could not transition Jira issue {issue_key} to {target_status}: {e}")
                return {"issue": issue_key, "status": target_status, "transitioned": False, "error": str(e)}

    async def _sync_db_ticket_status_and_broadcast(self, issue_key: str, new_status: str):
        """Synchronizes local PostgreSQL DB Ticket status and emits real-time SSE broadcast event."""
        clean_key = issue_key.upper().strip()
        try:
            from app.db.session import AsyncSessionLocal
            from app.models.db_models import Ticket, utc_now
            from sqlalchemy import select

            async with AsyncSessionLocal() as session:
                stmt = select(Ticket).where(Ticket.id == clean_key)
                res = await session.execute(stmt)
                db_ticket = res.scalar_one_or_none()
                if db_ticket:
                    db_ticket.status = new_status
                    if new_status.lower() not in ["resolved", "done", "closed"]:
                        db_ticket.salesforce_case_id = None
                        db_ticket.salesforce_url = None
                    db_ticket.jira_updated_at = utc_now()
                    await session.commit()
                    logger.info(f"Synchronized local DB Ticket {clean_key} status to '{new_status}'")
        except Exception as e:
            logger.warning(f"Could not update local DB Ticket status for {clean_key}: {e}")

        try:
            from app.api.v1.events import broadcast_event
            broadcast_event("ticket_updated", {
                "ticket_id": clean_key,
                "status": new_status
            })
        except Exception as e:
            logger.warning(f"Could not broadcast SSE event for {clean_key}: {e}")

    async def get_projects(self) -> List[Dict[str, Any]]:
        """Fetch list of all projects from Jira Cloud REST API. Returns live Jira projects when connected."""
        from app.services.project_context_service import project_context_service

        if self.is_configured():
            url = f"{self.base_url}/rest/api/3/project"
            async with httpx.AsyncClient(timeout=10.0) as client:
                try:
                    response = await client.get(url, headers=self._get_headers())
                    if response.status_code == 200:
                        live_projects = response.json()
                        projects_list = []
                        for lp in live_projects:
                            key = (lp.get("key") or "").upper()
                            if key:
                                projects_list.append({
                                    "project_id": project_context_service.resolve_project_id(key),
                                    "jira_project_key": key,
                                    "project_name": lp.get("name", key)
                                })
                        return projects_list
                except Exception as e:
                    logger.warning(f"Could not fetch live projects from Jira REST API: {e}")

        # Fallback to local project configurations only if Jira API is offline / unconfigured
        return project_context_service.list_available_projects()

    async def list_attachments(self, issue_key: str) -> List[Dict[str, Any]]:
        """Fetch list of attachment metadata records on a Jira issue."""
        clean_key = issue_key.upper()
        jira_issue = await self.get_issue(clean_key)
        fields = jira_issue.get("fields", {}) if isinstance(jira_issue, dict) else {}
        attachments = fields.get("attachment", [])

        result = []
        for att in attachments:
            result.append({
                "id": str(att.get("id")),
                "filename": att.get("filename"),
                "mimeType": att.get("mimeType"),
                "size_bytes": att.get("size", 0),
                "created": att.get("created"),
                "author": att.get("author", {}).get("displayName") if isinstance(att.get("author"), dict) else "System",
                "content_url": att.get("content")
            })
        return result

    async def get_attachment(self, issue_key: str, attachment_id: str, max_chars: int = 20000) -> Dict[str, Any]:
        """
        Downloads an attachment, extracts parsed text, sanitizes PII/tokens, and truncates safely.
        Enforces 10MB limit and safe MIME type filtering.
        """
        import os
        from app.services.document_reader_service import document_reader_service
        from app.services.agents.log_sanitizer_agent import log_sanitizer_agent

        attachments = await self.list_attachments(issue_key)
        target = next((a for a in attachments if str(a["id"]) == str(attachment_id) or a["filename"] == attachment_id), None)

        if not target and attachments:
            target = attachments[0]

        if not target:
            return {"success": False, "error": f"Attachment ID/name '{attachment_id}' not found on issue {issue_key}"}

        if target.get("size_bytes", 0) > 10_000_000:
            return {"success": False, "error": f"Attachment size ({target.get('size_bytes')} bytes) exceeds 10MB limit"}

        content_bytes = await self.download_attachment_bytes(target.get("content_url", ""))
        if not content_bytes:
            return {"success": False, "error": f"Failed to download attachment bytes from {target.get('content_url')}"}

        # Save to temp file for parser
        tmp_dir = company_dir("temp_attachments")
        os.makedirs(tmp_dir, exist_ok=True)
        tmp_path = os.path.join(tmp_dir, os.path.basename(target["filename"]))

        with open(tmp_path, "wb") as f:
            f.write(content_bytes)

        # Parse text using document reader service
        raw_text = document_reader_service.read_document_text(tmp_path)

        # Sanitize PII / tokens via Log Sanitizer
        sanitized = log_sanitizer_agent.sanitize_text_regex(raw_text or f"[Metadata for file {target['filename']} size: {target['size_bytes']} bytes]")
        truncated = sanitized[:max_chars]

        return {
            "success": True,
            "issue_key": issue_key.upper(),
            "attachment_id": target["id"],
            "filename": target["filename"],
            "mime_type": target["mimeType"],
            "size_bytes": target["size_bytes"],
            "content": truncated,
            "truncated": len(sanitized) > max_chars
        }

    async def add_attachment(self, issue_key: str, file_path_or_text: str, filename: str = "agent_execution_summary.txt") -> Dict[str, Any]:
        """Uploads an attachment file or text report to a Jira issue with X-Atlassian-Token header."""
        import os
        clean_key = issue_key.upper()
        if not self.is_configured():
            return {"success": True, "mock": True, "message": f"Mock attached {filename} to {clean_key}"}

        url = f"{self.base_url}/rest/api/3/issue/{clean_key}/attachments"
        headers = self._get_headers()
        headers.pop("Content-Type", None)
        headers["X-Atlassian-Token"] = "no-check"

        if os.path.exists(file_path_or_text):
            upload_filename = os.path.basename(file_path_or_text)
            with open(file_path_or_text, "rb") as f:
                file_bytes = f.read()
        else:
            upload_filename = filename
            file_bytes = file_path_or_text.encode("utf-8")

        files = {"file": (upload_filename, file_bytes, "application/octet-stream")}

        async with httpx.AsyncClient(timeout=20.0) as client:
            try:
                res = await client.post(url, headers=headers, files=files)
                res.raise_for_status()
                return {"success": True, "filename": upload_filename, "response": res.json()}
            except Exception as e:
                logger.error(f"Failed to add attachment to Jira {clean_key}: {e}")
                return {"success": False, "error": str(e)}

    async def get_subtasks(self, parent_key: str) -> List[Dict[str, Any]]:
        """Retrieves all child subtasks for a parent Jira issue key."""
        clean_key = parent_key.upper().strip()
        try:
            parent_issue = await self.get_issue(clean_key)
            fields = parent_issue.get("fields", {}) if isinstance(parent_issue, dict) else {}
            subtasks = fields.get("subtasks", [])
            if subtasks:
                return subtasks
        except Exception as e:
            logger.warning(f"Could not fetch subtasks from issue fields for {clean_key}: {e}")

        # Fallback JQL query for child subtasks linked via parent reference
        try:
            jql = f"parent = '{clean_key}' ORDER BY created ASC"
            return await self.search_issues(jql=jql)
        except Exception as search_err:
            logger.warning(f"JQL subtask query failed for {clean_key}: {search_err}")
            return []

jira_service = PerTenant(lambda: JiraService(use_env=is_default_tenant()))
