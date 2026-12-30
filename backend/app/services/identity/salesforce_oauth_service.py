"""
Sign in with Salesforce (OAuth 2.0 authorization code with PKCE).

The person's identity is proven by Salesforce, so no password is stored and the email never has
to be verified separately. The organization the token came from decides the company: it must be the
default org of an active company, otherwise anyone with any Salesforce account could sign in.
"""
import base64
import hashlib
import logging
import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx
from sqlalchemy import select

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT, system_scope, tenant_scope
from app.db.session import AsyncSessionLocal
from app.models.db_models import PlatformConnection, Tenant
from app.services.approver_directory_service import approver_directory_service

logger = logging.getLogger("identity.salesforce_oauth")

STATE_TTL_SECONDS = 600
SANDBOX_LOGIN_URL = "https://test.salesforce.com"


class OAuthError(Exception):
    """The sign-in could not be completed."""


def _same_org(a: Optional[str], b: Optional[str]) -> bool:
    """Salesforce reports organization ids as 15 or 18 characters; the first 15 identify the org."""
    if not a or not b:
        return False
    return a[:15] == b[:15]


class SalesforceOAuthService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: Dict[str, Dict[str, Any]] = {}

    # ------------------------------------------------------------------ state

    def _remember(self, state: str, data: Dict[str, Any]) -> None:
        with self._lock:
            cutoff = time.monotonic() - STATE_TTL_SECONDS
            self._pending = {k: v for k, v in self._pending.items() if v["at"] > cutoff}
            self._pending[state] = {**data, "at": time.monotonic()}

    def _take(self, state: str) -> Dict[str, Any]:
        with self._lock:
            data = self._pending.pop(state, None)
        if not data:
            raise OAuthError("This sign-in link has expired or was already used. Please try again.")
        if time.monotonic() - data["at"] > STATE_TTL_SECONDS:
            raise OAuthError("This sign-in attempt timed out. Please try again.")
        return data

    # ------------------------------------------------------------------ flow

    def is_configured(self) -> bool:
        return settings.salesforce_oauth_ready

    async def _companies_using(self, organization_id: str) -> List[str]:
        """
        Active companies whose default org this is.

        Other saved orgs do not count: whoever administers a side sandbox could give a user there
        the email address of one of the company's administrators.
        """
        with system_scope():
            async with AsyncSessionLocal() as session:
                rows = (
                    await session.execute(
                        select(PlatformConnection.tenant_id, PlatformConnection.external_org_id)
                        .join(Tenant, Tenant.id == PlatformConnection.tenant_id)
                        .where(
                            PlatformConnection.provider == "salesforce",
                            PlatformConnection.is_default.is_(True),
                            PlatformConnection.tenant_id != DEFAULT_TENANT,
                            Tenant.is_active.is_(True),
                        )
                    )
                ).all()
        return [tenant for tenant, org in rows if _same_org(org, organization_id)]

    def build_authorize_url(self, next_path: str = "/", sandbox: bool = False) -> str:
        if not self.is_configured():
            raise OAuthError("Signing in with Salesforce is not configured on this server.")

        verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).decode().rstrip("=")
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()
        ).decode().rstrip("=")
        state = secrets.token_urlsafe(32)
        login_url = SANDBOX_LOGIN_URL if sandbox else settings.sf_oauth_login_url.rstrip("/")
        self._remember(state, {"verifier": verifier, "next": next_path, "login_url": login_url})

        query = urlencode({
            "response_type": "code",
            "client_id": settings.salesforce_oauth_client_id,
            "redirect_uri": settings.resolved_sf_oauth_redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        return f"{login_url}/services/oauth2/authorize?{query}"

    async def complete(self, code: str, state: str) -> Tuple[Dict[str, Any], str]:
        """Exchanges the code and returns (identity, next_path). Raises OAuthError on any problem."""
        if not self.is_configured():
            raise OAuthError("Signing in with Salesforce is not configured on this server.")
        pending = self._take(state)

        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": settings.salesforce_oauth_client_id,
            "redirect_uri": settings.resolved_sf_oauth_redirect_uri,
            "code_verifier": pending["verifier"],
        }
        if settings.salesforce_oauth_client_secret:
            payload["client_secret"] = settings.salesforce_oauth_client_secret

        token_url = f"{pending['login_url']}/services/oauth2/token"
        async with httpx.AsyncClient(timeout=20.0) as client:
            token_res = await client.post(token_url, data=payload)
            if token_res.status_code != 200:
                # Salesforce error bodies can contain the code; keep them out of the user-facing message.
                logger.error(f"Salesforce token exchange failed: HTTP {token_res.status_code}")
                raise OAuthError("Salesforce rejected this sign-in. Please try again.")
            token = token_res.json()

            userinfo_url = f"{pending['login_url']}/services/oauth2/userinfo"
            info_res = await client.get(
                userinfo_url, headers={"Authorization": f"Bearer {token.get('access_token')}"}
            )
            if info_res.status_code != 200:
                raise OAuthError("Could not read your Salesforce profile. Please try again.")
            info = info_res.json()

        organization_id = info.get("organization_id")
        companies = await self._companies_using(organization_id) if organization_id else []
        # The first company may be connected through .env, so its org is asked for rather than looked up.
        with tenant_scope(DEFAULT_TENANT):
            identity = await approver_directory_service.get_connection_identity()
        if _same_org(organization_id, identity.salesforce_org_id):
            companies.insert(0, DEFAULT_TENANT)
        if not companies and (not identity.salesforce_org_id or not organization_id):
            logger.warning(
                "Refused Salesforce sign-in: connected organization could not be identified "
                "(connected=%s, user=%s).",
                identity.salesforce_org_id, organization_id,
            )
            raise OAuthError(
                "Salesforce sign-in is refused because the connected organization could not be identified."
            )
        if not companies:
            logger.warning("Rejected Salesforce sign-in from organization %s: no company uses it.", organization_id)
            raise OAuthError("That Salesforce account belongs to an organization that is not connected here.")

        if info.get("email_verified") is False:
            raise OAuthError("Your Salesforce email address is not verified, so it cannot be used to sign in.")

        return {
            "salesforce_user_id": info.get("user_id"),
            "organization_id": organization_id,
            "email": info.get("email"),
            "full_name": info.get("name"),
            "username": info.get("preferred_username"),
            "companies": companies,
        }, pending.get("next") or "/"


salesforce_oauth_service = SalesforceOAuthService()
