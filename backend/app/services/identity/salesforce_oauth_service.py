"""
Sign in with Salesforce (OAuth 2.0 authorization code with PKCE).

The person's identity is proven by Salesforce, so no password is stored and the email never has
to be verified separately. Their org decides which workspace they enter. An org that no workspace
has connected is refused, otherwise anyone with any Salesforce account could sign in.
"""
import logging
import secrets
from typing import Any, Dict, Optional
from urllib.parse import urlencode, urlsplit

import httpx

from app.config import settings
from app.services.connector_oauth_service import ConnectorError, code_challenge, salesforce_login_host
from app.services.identity.workspace_service import OrgLookupUnavailable, workspace_service

logger = logging.getLogger("identity.salesforce_oauth")


class OAuthError(Exception):
    """The sign-in could not be completed. The message is safe to show."""


class SalesforceOAuthService:

    def is_configured(self) -> bool:
        return settings.salesforce_oauth_ready

    def attempt(self, my_domain: Optional[str] = None, env: Optional[str] = None) -> Dict[str, str]:
        """What has to be remembered until the person comes back: where they signed in, and the PKCE secret."""
        if not self.is_configured():
            raise OAuthError("Signing in with Salesforce is not configured on this server.")
        if (my_domain or "").strip() or env:
            try:
                host = salesforce_login_host(env or "production", my_domain)
            except ConnectorError as e:
                raise OAuthError(str(e))
        else:
            host = urlsplit(settings.sf_oauth_login_url).hostname or "login.salesforce.com"
        return {"host": host, "verifier": secrets.token_urlsafe(64)}

    def authorize_url(self, attempt: Dict[str, str], state: str, ask_again: bool = False) -> str:
        query = {
            "response_type": "code",
            "client_id": settings.salesforce_oauth_client_id,
            "redirect_uri": settings.sf_oauth_redirect_uri,
            "scope": "openid email profile",
            "state": state,
            "code_challenge": code_challenge(attempt["verifier"]),
            "code_challenge_method": "S256",
        }
        if ask_again:  # after a refusal, so a browser signed in to the wrong org can pick another
            query["prompt"] = "login"
        return f"https://{attempt['host']}/services/oauth2/authorize?{urlencode(query)}"

    async def _profile(self, code: str, attempt: Dict[str, str]) -> Dict[str, Any]:
        base = f"https://{attempt['host']}/services/oauth2"
        payload = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": settings.salesforce_oauth_client_id,
            "redirect_uri": settings.sf_oauth_redirect_uri,
            "code_verifier": attempt["verifier"],
        }
        if settings.salesforce_oauth_client_secret:
            payload["client_secret"] = settings.salesforce_oauth_client_secret
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                token_res = await client.post(f"{base}/token", data=payload)
                if token_res.status_code != 200:
                    # Salesforce error bodies can contain the code; keep them out of the message.
                    logger.error(f"Salesforce token exchange failed: HTTP {token_res.status_code}")
                    raise OAuthError("Salesforce rejected this sign-in. Please try again.")
                info_res = await client.get(
                    f"{base}/userinfo", headers={"Authorization": f"Bearer {token_res.json().get('access_token')}"})
                if info_res.status_code != 200:
                    raise OAuthError("Could not read your Salesforce profile. Please try again.")
                return info_res.json()
        except httpx.HTTPError as e:
            logger.error(f"Salesforce could not be reached for a sign-in: {type(e).__name__}")
            raise OAuthError("Salesforce could not be reached. Please try again.")

    async def complete(self, code: str, attempt: Dict[str, str]) -> Dict[str, Any]:
        """Exchanges the code and returns the identity, with the workspace it belongs to."""
        if not self.is_configured():
            raise OAuthError("Signing in with Salesforce is not configured on this server.")
        info = await self._profile(code, attempt)

        if info.get("email_verified") is False:
            raise OAuthError("Your Salesforce email address is not verified, so it cannot be used to sign in.")
        if str(info.get("user_type") or "STANDARD").upper() != "STANDARD":
            # Portal and community members share the org's id but are the customer's own customers.
            raise OAuthError("Only employees of a connected Salesforce org can sign in, not portal or community users.")

        organization_id = info.get("organization_id")
        try:
            tenant_id = await workspace_service.for_salesforce_org(organization_id)
        except OrgLookupUnavailable:
            raise OAuthError("Your Salesforce org could not be checked right now. Please try again in a moment.")
        if not tenant_id or not info.get("user_id"):
            logger.warning("Refused a Salesforce sign-in from organization %s, which no workspace has connected.", organization_id)
            raise OAuthError(
                "Your company's Salesforce org is not connected to this console. "
                "If you signed in to the wrong org, try again. Otherwise ask your administrator to connect it."
            )
        return {
            "tenant_id": tenant_id,
            "salesforce_user_id": info["user_id"],
            "organization_id": organization_id,
            "email": info.get("email"),
            "full_name": info.get("name"),
            "username": info.get("preferred_username"),
        }


salesforce_oauth_service = SalesforceOAuthService()
