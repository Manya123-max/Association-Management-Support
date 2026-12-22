import os
import time
import base64
import logging
from typing import Dict, Any, Optional, Tuple, List
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.backends import default_backend
import httpx

from app.config import settings

logger = logging.getLogger("github_auth_service")
logger.setLevel(logging.INFO)


class GitHubCredentialsError(Exception):
    """Raised when GitHub App credentials are misconfigured or missing."""
    pass


class GitHubInstallationError(Exception):
    """Raised when an installation token cannot be generated or installation is suspended/revoked."""
    pass


class GitHubAuthService:
    """
    Handles secure GitHub App authentication:
    - Loads PEM private key safely from environment variable or mounted file path.
    - Generates RS256 JWTs with a 10-minute expiry and 60-second clock-drift margin.
    - Requests and caches installation access tokens associated with tenant and installation ID.
    - Enforces tenant isolation: installation tokens are strictly partitioned by tenant and installation.
    """

    def __init__(self, client=None):
        # In-memory token cache:
        # key: (tenant_id, installation_id, tuple(repositories)) -> value: {"token": str, "expires_at": float}
        self._token_cache: Dict[Tuple[str, int, Tuple[str, ...]], Dict[str, Any]] = {}
        self._cached_private_key: Optional[str] = None
        self._parsed_private_key_obj = None
        self._client = client
        self._clock_offset_seconds: float = 0.0

    async def _post(self, url: str, headers: Dict[str, str], json: Optional[Dict[str, Any]] = None):
        if self._client:
            return await self._client.post(url, headers=headers, json=json)
        async with httpx.AsyncClient(timeout=20.0) as client:
            return await client.post(url, headers=headers, json=json)

    def is_configured(self) -> bool:
        """Returns True if minimum GitHub App credentials (App ID and Private Key) are present."""
        try:
            app_id = self.get_app_id()
            key_pem = self.get_private_key_pem()
            return bool(app_id and key_pem)
        except GitHubCredentialsError:
            return False

    def get_app_id(self) -> str:
        """Retrieves and validates the configured GitHub App ID."""
        app_id = getattr(settings, "github_app_id", "").strip()
        if not app_id:
            raise GitHubCredentialsError(
                "GITHUB_APP_ID is not configured. Please configure GITHUB_APP_ID in your environment."
            )
        return app_id

    def get_private_key_pem(self) -> str:
        """
        Loads the GitHub App PEM private key.
        Checks GITHUB_APP_PRIVATE_KEY (raw or base64) first, then GITHUB_APP_PRIVATE_KEY_PATH.
        Validates the RSA private key structure without logging or leaking the key.
        """
        if self._cached_private_key:
            return self._cached_private_key

        raw_key = getattr(settings, "github_app_private_key", "").strip()
        key_path = getattr(settings, "github_app_private_key_path", "").strip()

        pem_content = ""

        # 1. Check raw key string
        if raw_key:
            # Handle potential quoted newlines or base64 encoding
            if "-----BEGIN" in raw_key:
                pem_content = raw_key.replace("\\n", "\n")
            else:
                try:
                    decoded = base64.b64decode(raw_key).decode("utf-8")
                    if "-----BEGIN" in decoded:
                        pem_content = decoded
                    else:
                        pem_content = raw_key
                except Exception:
                    pem_content = raw_key

        # 2. Check file path if raw key not provided
        if not pem_content and key_path:
            norm_key = key_path.replace("\\", "/")
            base_filename = os.path.basename(norm_key)
            possible_paths = [
                key_path,
                norm_key,
                os.path.join(os.getcwd(), key_path),
                os.path.join(os.getcwd(), norm_key),
                os.path.abspath(key_path),
                os.path.abspath(norm_key),
                os.path.join("/app", norm_key),
                os.path.join("/app/secrets", base_filename),
                os.path.join(os.path.dirname(__file__), "../../../secrets", base_filename),
                os.path.join(os.path.dirname(__file__), "../../secrets", base_filename)
            ]
            for p in possible_paths:
                if os.path.isfile(p):
                    try:
                        with open(p, "r", encoding="utf-8") as f:
                            pem_content = f.read().strip()
                        if pem_content:
                            break
                    except Exception as e:
                        logger.error(f"[GitHubAuth] Failed to read private key from {p}: {type(e).__name__}")

        if not pem_content:
            raise GitHubCredentialsError(
                "GitHub App Private Key not found. Provide either GITHUB_APP_PRIVATE_KEY or GITHUB_APP_PRIVATE_KEY_PATH."
            )

        # 3. Validate PEM format cryptographically
        try:
            key_obj = serialization.load_pem_private_key(
                pem_content.encode("utf-8"),
                password=None,
                backend=default_backend()
            )
            self._parsed_private_key_obj = key_obj
            self._cached_private_key = pem_content
            return pem_content
        except Exception as e:
            logger.error(f"[GitHubAuth] Invalid PEM private key format: {type(e).__name__}")
            raise GitHubCredentialsError(
                f"Failed to parse GitHub App Private Key: {type(e).__name__}. Ensure valid RSA/PKCS8 PEM format."
            )

    def sync_clock_from_response(self, resp: Any) -> bool:
        """Adjusts local clock offset from GitHub's HTTP Date header when host/Docker clock drifts."""
        date_hdr = None
        try:
            date_hdr = resp.headers.get("date") or resp.headers.get("Date")
        except Exception:
            date_hdr = None
        if not date_hdr:
            return False
        try:
            from email.utils import parsedate_to_datetime
            server_ts = parsedate_to_datetime(date_hdr).timestamp()
            offset = server_ts - time.time()
            if abs(offset) > 5:
                self._clock_offset_seconds = offset
                logger.info(f"[GitHubAuth] Synced clock offset with GitHub server ({offset:+.0f}s).")
                return True
        except Exception as e:
            logger.debug(f"[GitHubAuth] Could not parse GitHub Date header: {e}")
        return False

    def generate_app_jwt(self, expiration_seconds: int = 600) -> str:
        """
        Generates an RS256 JWT for GitHub App authentication:
        - iss: GitHub App ID
        - iat: Current time - 60 seconds (for clock drift margin)
        - exp: Current time + expiration_seconds (max 600s / 10min per GitHub requirements)
        """
        app_id = self.get_app_id()
        pem_key = self.get_private_key_pem()

        now = int(time.time() + self._clock_offset_seconds)
        payload = {
            "iat": now - 60,
            "exp": now + min(expiration_seconds, 540),
            "iss": app_id
        }

        token = jwt.encode(payload, pem_key, algorithm="RS256")
        return token

    async def get_installation_access_token(
        self,
        installation_id: int,
        tenant_id: str,
        repositories: Optional[List[str]] = None,
        permissions: Optional[Dict[str, str]] = None,
        force_refresh: bool = False
    ) -> str:
        """
        Retrieves a valid installation access token for the specified installation ID and tenant.
        Checks the in-memory cache first; refreshes automatically if near expiration (< 120s remaining).
        Enforces tenant isolation by partitioning tokens by tenant_id.
        """
        if not tenant_id:
            raise ValueError("tenant_id must be provided for installation access token isolation.")

        cache_key = (
            tenant_id,
            int(installation_id),
            tuple(sorted(repositories or []))
        )

        now = time.time()

        # Check cache if not forcing refresh
        if not force_refresh and cache_key in self._token_cache:
            entry = self._token_cache[cache_key]
            # Ensure at least 120 seconds of buffer remaining
            if entry["expires_at"] > now + 120:
                return entry["token"]

        # Token missing or expiring soon: generate fresh JWT and call GitHub API
        app_jwt = self.generate_app_jwt()

        headers = {
            "Authorization": f"Bearer {app_jwt}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "AMS-NexusOps-App"
        }

        body: Dict[str, Any] = {}
        if repositories:
            body["repositories"] = repositories
        if permissions:
            body["permissions"] = permissions

        url = f"https://api.github.com/app/installations/{installation_id}/access_tokens"
        resp = await self._post(url, headers=headers, json=body if body else None)
        if resp.status_code == 401 and self.sync_clock_from_response(resp):
            headers["Authorization"] = f"Bearer {self.generate_app_jwt()}"
            resp = await self._post(url, headers=headers, json=body if body else None)

        if resp.status_code == 201:
            data = resp.json()
            token = data["token"]
            expires_at_str = data.get("expires_at", "")
            
            # Parse expiration timestamp
            try:
                from datetime import datetime
                dt = datetime.fromisoformat(expires_at_str.replace("Z", "+00:00"))
                expires_at = dt.timestamp()
            except Exception:
                # Fallback to 50 minutes if parsing fails (GitHub tokens default to 60 minutes)
                expires_at = now + 3000

            self._token_cache[cache_key] = {
                "token": token,
                "expires_at": expires_at,
                "permissions": data.get("permissions", {}),
                "repository_selection": data.get("repository_selection", "all")
            }

            logger.info(
                f"[GitHubAuth] Successfully generated installation token for tenant={tenant_id}, "
                f"installation={installation_id}"
            )
            return token

        elif resp.status_code in [404, 403]:
            logger.error(
                f"[GitHubAuth] Installation {installation_id} not found or suspended. Status: {resp.status_code}"
            )
            raise GitHubInstallationError(
                f"GitHub App installation {installation_id} is inaccessible, suspended, or revoked by owner."
            )
        else:
            logger.error(
                f"[GitHubAuth] Failed to generate installation token. Status {resp.status_code}: {resp.text}"
            )
            raise GitHubInstallationError(
                f"GitHub API error ({resp.status_code}) while exchanging token for installation {installation_id}."
            )

    def invalidate_token_cache(self, tenant_id: Optional[str] = None, installation_id: Optional[int] = None):
        """Clears cached installation tokens for a tenant, installation, or entirely."""
        if tenant_id and installation_id:
            keys_to_remove = [k for k in self._token_cache if k[0] == tenant_id and k[1] == int(installation_id)]
            for k in keys_to_remove:
                self._token_cache.pop(k, None)
        elif tenant_id:
            keys_to_remove = [k for k in self._token_cache if k[0] == tenant_id]
            for k in keys_to_remove:
                self._token_cache.pop(k, None)
        else:
            self._token_cache.clear()


github_auth_service = GitHubAuthService()
