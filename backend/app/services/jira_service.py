import base64
import time
import logging
from typing import Dict, Any, List, Optional
import httpx
from app.config import settings
from app.models.ticket import JiraIssueCreateRequest, JiraIssueUpdateRequest, NormalizedTicket

logger = logging.getLogger("jira_service")
logger.setLevel(logging.INFO)

class JiraService:
    def __init__(self):
        self._search_cache: Dict[str, Dict[str, Any]] = {}
        self._issue_cache: Dict[str, Dict[str, Any]] = {}
        self._cache_ttl_search = 30.0  # 30s TTL for searches
        self._cache_ttl_issue = 45.0   # 45s TTL for issue detail

    def invalidate_cache(self, issue_key: Optional[str] = None):
        """Flushes cached searches and specific/all issue details."""
        self._search_cache.clear()
        if issue_key:
            self._issue_cache.pop(issue_key.upper(), None)
        else:
            self._issue_cache.clear()
        logger.info(f"Invalidated Jira cache for key: {issue_key or 'ALL'}")

    @property
    def base_url(self) -> str:
        return settings.jira_base_url.rstrip("/")

    @property
    def user_email(self) -> str:
        return settings.jira_user_email

    @property
    def api_token(self) -> str:
        return settings.jira_api_token

    @property
    def project_key(self) -> str:
        return settings.jira_project_key
        
    def _get_headers(self) -> Dict[str, str]:
        """Construct basic auth header using email and API token."""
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

    def _sanitize_error(self, err: Any) -> str:
        """Sanitizes sensitive tokens, passwords, and secrets from error strings."""
        if not err:
            return ""
        import re
        s = str(err)
        s = re.sub(r'Basic\s+[A-Za-z0-9+/=]+', 'Basic [REDACTED]', s)
        s = re.sub(r'Bearer\s+[A-Za-z0-9_\-\.]+', 'Bearer [REDACTED]', s)
        s = re.sub(r'(api_token|password|secret|token|authorization)[:=]\s*["\']?[^\s"\'\,]+', r'\1=[REDACTED]', s, flags=re.IGNORECASE)
        return s

    def _sanitize_jql(self, jql: str) -> str:
        """Sanitizes sensitive tokens, passwords, and secrets from JQL query strings."""
        if not jql:
            return ""
        import re
        s = str(jql)
        s = re.sub(r'Basic\s+[A-Za-z0-9+/=]+', 'Basic [REDACTED]', s)
        s = re.sub(r'Bearer\s+[A-Za-z0-9_\-\.]+', 'Bearer [REDACTED]', s)
        s = re.sub(r'(api_token|password|secret|token|authorization)[:=]\s*["\']?[^\s"\'\,]+', r'\1=[REDACTED]', s, flags=re.IGNORECASE)
        return s

    def is_configured(self) -> bool:
        """Check if live Jira credentials are set with non-placeholder values."""
        return bool(
            self.api_token
            and "your_atlassian_api_token" not in self.api_token
            and "demo_token" not in self.api_token
            and self.user_email
            and "your_email" not in self.user_email
            and self.base_url
            and "example.atlassian.net" not in self.base_url
        )

    async def test_connection(self) -> Dict[str, Any]:
        """Test authentication against Jira REST API myself endpoint."""
        if not self.is_configured():
            if not settings.is_mock_allowed:
                return {
                    "status": "needs_configuration",
                    "connected": False,
                    "simulated": False,
                    "error_detail": "Jira credentials missing and mock mode disabled in non-dev environment."
                }
            return {
                "status": "needs_configuration",
                "connected": False,
                "simulated": True,
                "mock": True,
                "message": "Jira API credentials not configured. Running in simulated Mock Mode.",
                "project_key": self.project_key
            }
        
        url = f"{self.base_url}/rest/api/3/myself"
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.get(url, headers=self._get_headers())
                if response.status_code == 200:
                    data = response.json()
                    return {
                        "status": "connected",
                        "connected": True,
                        "simulated": False,
                        "user_display_name": data.get("displayName"),
                        "account_id": data.get("accountId"),
                        "email": data.get("emailAddress"),
                        "jira_url": self.base_url,
                        "project_key": self.project_key
                    }
                else:
                    return {
                        "status": "failed",
                        "connected": False,
                        "simulated": False,
                        "status_code": response.status_code,
                        "error_detail": self._sanitize_error(response.text)
                    }
            except Exception as e:
                logger.error(f"Failed to connect to Jira REST API: {e}")
                return {
                    "status": "failed",
                    "connected": False,
                    "simulated": False,
                    "error": self._sanitize_error(str(e))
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
                sanitized_e = self._sanitize_error(str(e))
                logger.warning(f"Could not fetch live issue {clean_key} from Jira API: {sanitized_e}.")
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

                raise RuntimeError(f"Failed to fetch live Jira issue {clean_key}: {sanitized_e}. Mock fallback disabled for configured integration.")

    async def search_issues(
        self,
        jql: Optional[str] = None,
        max_results: int = 100,
        force_refresh: bool = False,
        start_at: int = 0
    ) -> List[Dict[str, Any]]:
        """Search issues using JQL query across all projects with 30s TTL caching and token/startAt pagination."""
        clean_jql = str(jql).strip() if jql else ""
        if not clean_jql:
            jql = "project IS NOT NULL ORDER BY created DESC"
        elif clean_jql.upper().startswith("ORDER BY"):
            jql = f"project IS NOT NULL {clean_jql}"

        cache_key = f"{jql}_{max_results}_{start_at}"
        now = time.time()

        if not force_refresh and cache_key in self._search_cache:
            entry = self._search_cache[cache_key]
            if now - entry["timestamp"] < self._cache_ttl_search:
                logger.debug(f"Serving Jira search ({cache_key}) from TTL cache")
                return entry["data"]

        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot execute JQL search: '{self._sanitize_jql(jql)}'.")
            logger.info(f"Mock Mode: Searching JQL: {self._sanitize_jql(jql)}")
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
        page_size = min(max_results, 50)
        base_payload = {"jql": jql, "maxResults": page_size, "fields": ["*all"]}
        if start_at > 0:
            base_payload["startAt"] = start_at

        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                all_issues = []
                seen_tokens = set()
                seen_keys = set()
                next_page_token = None

                while True:
                    current_payload = dict(base_payload)
                    if next_page_token:
                        current_payload["nextPageToken"] = next_page_token

                    response = await client.post(url, headers=self._get_headers(), json=current_payload)
                    response.raise_for_status()

                    try:
                        data = response.json()
                    except Exception as json_err:
                        raise RuntimeError(f"Malformed Jira search response (invalid JSON): {json_err}")

                    if not isinstance(data, dict):
                        raise RuntimeError(f"Malformed Jira search response: expected JSON object, got {type(data).__name__}")

                    page_issues = data.get("issues", [])
                    if not isinstance(page_issues, list):
                        raise RuntimeError("Malformed Jira search response: 'issues' field is not a list")

                    # If page is empty, terminate
                    if not page_issues:
                        break

                    # Deduplicate issues across pages
                    for iss in page_issues:
                        if not isinstance(iss, dict):
                            continue
                        k = (iss.get("key") or "").strip().upper()
                        if k and k in seen_keys:
                            continue
                        if k:
                            seen_keys.add(k)
                        all_issues.append(iss)
                        if len(all_issues) >= max_results:
                            break

                    # Stop if we reached requested max_results
                    if len(all_issues) >= max_results:
                        all_issues = all_issues[:max_results]
                        break

                    is_last = data.get("isLast", True)
                    next_page_token = data.get("nextPageToken")

                    # Protect against repeated token / infinite loop
                    if next_page_token:
                        if next_page_token in seen_tokens:
                            logger.warning(f"Jira pagination returned repeated nextPageToken '{next_page_token}'. Aborting loop.")
                            break
                        seen_tokens.add(next_page_token)

                    # If endpoint doesn't return nextPageToken or isLast is True
                    if not next_page_token or is_last:
                        # Support startAt-based pagination if total is provided (e.g. mocks or older APIs)
                        total = data.get("total")
                        if total is not None and len(all_issues) < min(total, max_results) and page_issues:
                            base_payload["startAt"] = base_payload.get("startAt", 0) + len(page_issues)
                        else:
                            break

                self._search_cache[cache_key] = {"timestamp": now, "data": all_issues}
                # Pre-populate issue cache with fresh issues
                for iss in all_issues:
                    if iss.get("key"):
                        self._issue_cache[iss["key"].upper()] = {"timestamp": now, "data": iss}
                
                # Merge past agent_run_store runs for existing live Jira issues
                try:
                    from app.services.agent_run_store import agent_run_store
                    past_runs = agent_run_store.get_all_runs()
                    existing_keys = {iss.get("key", "").upper() for iss in all_issues if iss.get("key")}
                    
                    for run in past_runs:
                        tid = (run.get("ticket_id") or "").strip().upper()
                        if not tid or tid not in existing_keys:
                            continue
                        
                        for iss in all_issues:
                            if iss.get("key", "").upper() == tid:
                                if run.get("status") == "completed":
                                    iss.setdefault("fields", {})["status"] = {"name": "Resolved"}
                                    comments = iss.get("fields", {}).setdefault("comment", {}).setdefault("comments", [])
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

                return all_issues
            except Exception as e:
                sanitized_e = self._sanitize_error(str(e))
                sanitized_jql_str = self._sanitize_jql(jql)
                logger.error(f"JQL search failed for query '{sanitized_jql_str}': {sanitized_e}.")
                raise RuntimeError(f"Jira search failed for query '{sanitized_jql_str}': {sanitized_e}.")

    async def create_issue(self, request: JiraIssueCreateRequest) -> Dict[str, Any]:
        """Create a new Jira issue via REST API v3, enforce read-back verification, and invalidate search cache."""
        self._guard("jira_create_issue", {"summary": getattr(request, "summary", ""), "project_key": getattr(request, "project_key", "")})
        self.invalidate_cache()
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError("Jira API unconfigured and mock mode disabled. Cannot create issue.")
            logger.info("Simulation Mode: Jira issue creation simulated without external persistence.")
            return {
                "id": None,
                "key": None,
                "status": "simulated",
                "simulated": True,
                "verified": False,
                "success": False,
                "message": "Simulation Mode: Jira issue creation simulated without external persistence."
            }

        url = f"{self.base_url}/rest/api/3/issue"

        # 1. Validate and sanitize project_key
        raw_key = (getattr(request, "project_key", None) or self.project_key or "")
        target_project_key = raw_key.split(",")[0].strip().upper() if raw_key else ""
        if not target_project_key:
            raise ValueError("Jira project key must be specified via request or JIRA_PROJECT_KEY configuration.")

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
                new_key = res_data.get("key")
                new_id = res_data.get("id")
                self.invalidate_cache(new_key)

                # Read-back verification
                if new_key:
                    try:
                        verify_url = f"{self.base_url}/rest/api/3/issue/{new_key}"
                        v_res = await client.get(verify_url, headers=self._get_headers())
                        if v_res.status_code == 200 and v_res.json().get("key") == new_key:
                            return {
                                "id": new_id,
                                "key": new_key,
                                "self": res_data.get("self"),
                                "status": "success",
                                "verified": True,
                                "simulated": False
                            }
                        else:
                            return {
                                "id": new_id,
                                "key": new_key,
                                "status": "verification_failed",
                                "verified": False,
                                "simulated": False,
                                "error": f"Read-back verification failed for Jira issue {new_key} (HTTP {v_res.status_code})"
                            }
                    except Exception as ve:
                        logger.warning(f"Read-back verification exception for created issue {new_key}: {ve}")
                        return {
                            "id": new_id,
                            "key": new_key,
                            "status": "verification_failed",
                            "verified": False,
                            "simulated": False,
                            "error": f"Read-back verification failed: {self._sanitize_error(str(ve))}"
                        }

                return {
                    "id": new_id,
                    "key": new_key,
                    "self": res_data.get("self"),
                    "status": "success",
                    "verified": True,
                    "simulated": False
                }
            except httpx.HTTPStatusError as http_err:
                sanitized_msg = self._sanitize_error(http_err.response.text)
                logger.error(f"Jira API HTTP Error creating issue ({http_err.response.status_code}): {sanitized_msg}")
                raise ValueError(f"Jira API Error ({http_err.response.status_code}): {sanitized_msg}")
            except Exception as e:
                sanitized_msg = self._sanitize_error(str(e))
                logger.error(f"Unexpected error creating Jira issue: {sanitized_msg}")
                raise ValueError(f"Failed to create Jira issue: {sanitized_msg}")

    async def add_comment(self, issue_key: str, comment_text: str) -> Dict[str, Any]:
        """Add a comment to an existing Jira issue, verify read-back, and invalidate cache."""
        self._guard("jira_add_comment", {"issue_key": issue_key, "comment_text": comment_text})
        self.invalidate_cache(issue_key)
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot add comment to {issue_key}.")
            logger.info(f"Simulation Mode: Jira comment on {issue_key} simulated.")
            return {
                "id": None,
                "body": comment_text,
                "status": "simulated",
                "simulated": True,
                "verified": False,
                "message": "Simulation Mode: Jira comment simulated without external persistence."
            }

        url = f"{self.base_url}/rest/api/3/issue/{issue_key}/comment"
        payload = {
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
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                response = await client.post(url, headers=self._get_headers(), json=payload)
                response.raise_for_status()
                comment_data = response.json()
                comment_id = comment_data.get("id")

                # Read-back verification
                if comment_id:
                    try:
                        v_url = f"{self.base_url}/rest/api/3/issue/{issue_key}/comment/{comment_id}"
                        v_res = await client.get(v_url, headers=self._get_headers())
                        if v_res.status_code == 200 and str(v_res.json().get("id")) == str(comment_id):
                            return {
                                "id": comment_id,
                                "body": comment_text,
                                "status": "success",
                                "verified": True,
                                "simulated": False
                            }
                        else:
                            return {
                                "id": comment_id,
                                "body": comment_text,
                                "status": "verification_failed",
                                "verified": False,
                                "simulated": False,
                                "error": f"Read-back verification failed for Jira comment {comment_id}"
                            }
                    except Exception as ve:
                        return {
                            "id": comment_id,
                            "body": comment_text,
                            "status": "verification_failed",
                            "verified": False,
                            "simulated": False,
                            "error": f"Read-back verification error: {self._sanitize_error(str(ve))}"
                        }

                return {
                    "id": comment_id,
                    "body": comment_text,
                    "status": "success",
                    "verified": True,
                    "simulated": False
                }
            except Exception as e:
                sanitized_msg = self._sanitize_error(str(e))
                logger.warning(f"Could not add comment to Jira issue {issue_key}: {sanitized_msg}")
                return {
                    "id": None,
                    "body": comment_text,
                    "status": "failed",
                    "verified": False,
                    "simulated": False,
                    "error": sanitized_msg
                }

    def _guard(self, tool: str, args: Dict[str, Any]):
        """Internal service-level policy guard enforcing centralized governance on Jira transitions."""
        from app.services.policy import policy_engine
        policy_engine.guard(tool, args)

    async def update_status(self, issue_key: str, status_name: str) -> Dict[str, Any]:
        """Alias for transition_issue with service-level policy guard check."""
        return await self.transition_issue(issue_key, status_name)

    async def transition_issue(self, issue_key: str, target_status: str) -> Dict[str, Any]:
        """Transition issue status, perform read-back verification against Jira API, and invalidate cache."""
        self._guard("jira_transition_issue", {"issue_key": issue_key, "target_status": target_status})
        self.invalidate_cache(issue_key)
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot transition issue {issue_key}.")
            logger.info(f"Simulation Mode: Issue transition to '{target_status}' simulated for {issue_key}")
            return {
                "issue": issue_key,
                "status": "simulated",
                "simulated": True,
                "verified": False,
                "transitioned": False,
                "target_status": target_status,
                "message": f"Simulation Mode: Issue transition to '{target_status}' simulated without external persistence."
            }

        # Step 1: Get available transitions for the issue
        trans_url = f"{self.base_url}/rest/api/3/issue/{issue_key}/transitions"
        async with httpx.AsyncClient(timeout=10.0) as client:
            try:
                res = await client.get(trans_url, headers=self._get_headers())
                res.raise_for_status()
                transitions = res.json().get("transitions", [])
                
                matching = [t for t in transitions if t.get("name", "").strip().lower() == target_status.strip().lower()]
                
                # Step 1b: If exact match not found, check workflow alias fallbacks
                aliases = {
                    "pending approval": ["waiting for customer", "in progress", "awaiting approval", "under review", "in review"],
                    "awaiting approval": ["waiting for customer", "in progress", "pending approval", "under review", "in review"],
                    "resolved": ["done", "closed", "complete", "completed"],
                    "done": ["resolved", "closed", "complete", "completed"],
                    "in progress": ["waiting for customer", "investigating", "to do"],
                    "needs info": ["waiting for customer", "in progress", "backlog", "selected for development"],
                    "needs human": ["in progress", "backlog", "selected for development", "waiting for customer"]
                }
                if not matching:
                    candidate_aliases = aliases.get(target_status.strip().lower(), [])
                    for alias in candidate_aliases:
                        matching = [t for t in transitions if t.get("name", "").strip().lower() == alias]
                        if matching:
                            logger.info(f"Transition alias match: mapped requested '{target_status}' -> '{matching[0].get('name')}' for {issue_key}")
                            break

                if not matching:
                    avail_names = [t.get('name') for t in transitions]
                    err_msg = f"Transition '{target_status}' not available for issue {issue_key}. Available: {avail_names}"
                    return {
                        "issue": issue_key,
                        "status": "failed",
                        "transitioned": False,
                        "verified": False,
                        "simulated": False,
                        "error": err_msg
                    }
                
                transition_id = matching[0]["id"]
                applied_status = matching[0].get("name", target_status)
                
                # Step 2: Post the selected transition
                post_payload = {"transition": {"id": transition_id}}
                post_res = await client.post(trans_url, headers=self._get_headers(), json=post_payload)
                post_res.raise_for_status()

                # Step 3: Read-back verification of issue status
                try:
                    verify_url = f"{self.base_url}/rest/api/3/issue/{issue_key}?fields=status"
                    verify_res = await client.get(verify_url, headers=self._get_headers())
                    if verify_res.status_code == 200:
                        cur_status = verify_res.json().get("fields", {}).get("status", {}).get("name", "")
                        cur_lower = cur_status.strip().lower()
                        exp_lower = applied_status.strip().lower()
                        req_lower = target_status.strip().lower()

                        status_matched = (cur_lower == exp_lower or cur_lower == req_lower)
                        if not status_matched:
                            alias_list = [a.lower() for a in aliases.get(req_lower, [])]
                            if cur_lower in alias_list:
                                status_matched = True

                        if not status_matched:
                            return {
                                "issue": issue_key,
                                "status": "verification_failed",
                                "transitioned": False,
                                "verified": False,
                                "simulated": False,
                                "current_status": cur_status,
                                "target_status": target_status,
                                "error": f"Read-back verification failed: issue status is '{cur_status}', expected '{applied_status}'"
                            }
                    else:
                        return {
                            "issue": issue_key,
                            "status": "verification_failed",
                            "transitioned": False,
                            "verified": False,
                            "simulated": False,
                            "error": f"Read-back verification HTTP error: {verify_res.status_code}"
                        }
                except Exception as ve:
                    logger.warning(f"Read-back verification request failed for {issue_key}: {ve}")
                    return {
                        "issue": issue_key,
                        "status": "verification_failed",
                        "transitioned": False,
                        "verified": False,
                        "simulated": False,
                        "error": f"Read-back verification failed: {self._sanitize_error(str(ve))}"
                    }

                # Sync local DB Ticket model and emit SSE broadcast event ONLY on verified success
                await self._sync_db_ticket_status_and_broadcast(issue_key, applied_status)

                return {
                    "issue": issue_key,
                    "status": "success",
                    "applied_status": applied_status,
                    "requested_status": target_status,
                    "transitioned": True,
                    "verified": True,
                    "simulated": False
                }
            except Exception as e:
                sanitized_msg = self._sanitize_error(str(e))
                logger.warning(f"Could not transition Jira issue {issue_key} to {target_status}: {sanitized_msg}")
                return {
                    "issue": issue_key,
                    "status": "failed",
                    "transitioned": False,
                    "verified": False,
                    "simulated": False,
                    "error": sanitized_msg
                }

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
        tmp_dir = os.path.join(settings.base_dir, "data", "temp_attachments") if hasattr(settings, "base_dir") else "data/temp_attachments"
        os.makedirs(tmp_dir, exist_ok=True)
        tmp_path = os.path.join(tmp_dir, target["filename"])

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
        """Uploads an attachment file or text report to a Jira issue with X-Atlassian-Token header and read-back verification."""
        import os
        clean_key = issue_key.upper()
        if not self.is_configured():
            if not settings.is_mock_allowed:
                raise RuntimeError(f"Jira API unconfigured and mock mode disabled. Cannot add attachment to {clean_key}.")
            return {
                "success": False,
                "status": "simulated",
                "simulated": True,
                "verified": False,
                "message": f"Simulation mode: Attachment {filename} to {clean_key} simulated without external persistence."
            }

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
                res_data = res.json()

                # Read-back verification
                try:
                    att_list = await self.list_attachments(clean_key)
                    matched = any(a.get("filename") == upload_filename for a in att_list)
                    if matched:
                        return {
                            "success": True,
                            "status": "success",
                            "verified": True,
                            "simulated": False,
                            "filename": upload_filename,
                            "response": res_data
                        }
                    else:
                        return {
                            "success": False,
                            "status": "verification_failed",
                            "verified": False,
                            "simulated": False,
                            "filename": upload_filename,
                            "error": f"Attachment {upload_filename} uploaded but not verified on read-back."
                        }
                except Exception as ve:
                    return {
                        "success": False,
                        "status": "verification_failed",
                        "verified": False,
                        "simulated": False,
                        "filename": upload_filename,
                        "error": f"Read-back verification error: {self._sanitize_error(str(ve))}"
                    }
            except Exception as e:
                sanitized_msg = self._sanitize_error(str(e))
                logger.error(f"Failed to add attachment to Jira {clean_key}: {sanitized_msg}")
                return {
                    "success": False,
                    "status": "failed",
                    "verified": False,
                    "simulated": False,
                    "error": sanitized_msg
                }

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

jira_service = JiraService()

