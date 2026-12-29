"""
Linking a GitHub installation to a company.

GitHub identifies an installation only by a number, and that number opens the account's code. So the
person linking it signs in to GitHub, and only installations on accounts they own are offered: their
own account, or an organization where they are an active owner.
"""
import base64
import hashlib
import logging
import secrets
from typing import Any, Dict, List, Tuple
from urllib.parse import urlencode

import httpx
from sqlalchemy import select

from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT, current_tenant
from app.db.session import AsyncSessionLocal
from app.models.db_models import GitHubInstallation
from app.services.company_service import company_service

logger = logging.getLogger("nexusops.github_link")

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
API = "https://api.github.com"
MAX_PAGES = 10


class GitHubLinkError(Exception):
    """The installation cannot be linked. The message is safe to show."""


def _api_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


class GitHubLinkService:
    # ------------------------------------------------------------------ rules

    async def owner_of(self, installation_id: int) -> str:
        """The company an installation is linked to, or an empty string."""
        async with AsyncSessionLocal() as session:
            stmt = select(GitHubInstallation.tenant_id).where(GitHubInstallation.installation_id == installation_id)
            return (await session.execute(stmt)).scalars().first() or ""

    async def may_link_by_number(self) -> bool:
        """
        Whether a number alone is enough, as it was before there were other companies.

        That holds only while the platform owner is alone on the server and GitHub sign-in is not set up.
        """
        if current_tenant() != DEFAULT_TENANT or settings.github_user_auth_ready:
            return False
        return await company_service.active_ids() == [DEFAULT_TENANT]

    async def require_may_link(self, installation_id: int) -> None:
        """Raises unless the current company already has this installation or may link it by number."""
        if await self.owner_of(installation_id) == current_tenant() or await self.may_link_by_number():
            return
        if settings.github_user_auth_ready:
            raise GitHubLinkError("Use Connect GitHub and sign in, so GitHub can confirm that you own this account.")
        raise GitHubLinkError("GitHub sign-in is not set up on this server. Ask the platform administrator.")

    # ------------------------------------------------------------------ sign-in

    def authorize_url(self, state: str) -> Tuple[str, str]:
        """Returns the GitHub sign-in address and the PKCE verifier to keep with the state."""
        if not settings.github_user_auth_ready:
            raise GitHubLinkError("GitHub sign-in is not set up on this server. Ask the platform administrator.")
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        query = urlencode({
            "client_id": settings.github_client_id.strip(),
            "redirect_uri": settings.resolved_github_redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        })
        return f"{AUTHORIZE_URL}?{query}", verifier

    async def owned_installations(self, code: str, verifier: str) -> Dict[str, Any]:
        """
        Finishes the sign-in and returns the installations the person owns.

        `unconfirmed` lists organizations they can reach but were not confirmed as an owner of. The
        token is used only for this and then revoked, never stored.
        """
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.post(
                TOKEN_URL,
                headers={"Accept": "application/json"},
                data={
                    "client_id": settings.github_client_id.strip(),
                    "client_secret": settings.github_client_secret.strip(),
                    "code": code,
                    "redirect_uri": settings.resolved_github_redirect_uri,
                    "code_verifier": verifier,
                },
            )
            # GitHub answers 200 with an error field when the code is refused.
            token = res.json().get("access_token") if res.status_code == 200 else None
            if not token:
                logger.warning(f"[GitHubLink] GitHub refused the sign-in (HTTP {res.status_code}).")
                raise GitHubLinkError("GitHub did not accept this sign-in. Please try again.")
            try:
                return await self._read_owned(client, _api_headers(token))
            finally:
                await self._revoke(client, token)

    async def _read_owned(self, client: httpx.AsyncClient, headers: Dict[str, str]) -> Dict[str, Any]:
        me_res = await client.get(f"{API}/user", headers=headers)
        if me_res.status_code != 200 or not me_res.json().get("id"):
            raise GitHubLinkError("Could not read your GitHub account. Please try again.")
        me = me_res.json()

        reachable: List[Dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            res = await client.get(f"{API}/user/installations", headers=headers, params={"per_page": 100, "page": page})
            if res.status_code != 200:
                raise GitHubLinkError("Could not read your GitHub installations. Please try again.")
            batch = res.json().get("installations") or []
            reachable += batch
            if len(batch) < 100:
                break

        owned, unconfirmed = [], []
        for item in reachable:
            account = item.get("account") or {}
            login = account.get("login")
            if not login or not item.get("id"):
                continue
            if account.get("type") == "User":
                # Being able to reach someone else's account, as a collaborator, is not owning it.
                is_owner = account.get("id") == me["id"]
            else:
                is_owner = await self._is_org_owner(client, headers, login)
            if is_owner:
                owned.append({
                    "installation_id": int(item["id"]),
                    "account_login": login,
                    "account_type": account.get("type") or "Organization",
                })
            else:
                unconfirmed.append(login)
        return {"github_login": me.get("login"), "owned": owned, "unconfirmed": sorted(set(unconfirmed))}

    async def _is_org_owner(self, client: httpx.AsyncClient, headers: Dict[str, str], org: str) -> bool:
        res = await client.get(f"{API}/user/memberships/orgs/{org}", headers=headers)
        if res.status_code != 200:
            logger.info(f"[GitHubLink] Could not confirm ownership of {org} (HTTP {res.status_code}).")
            return False
        membership = res.json()
        return membership.get("state") == "active" and membership.get("role") == "admin"

    async def _revoke(self, client: httpx.AsyncClient, token: str) -> None:
        try:
            await client.request(
                "DELETE",
                f"{API}/applications/{settings.github_client_id.strip()}/token",
                auth=(settings.github_client_id.strip(), settings.github_client_secret.strip()),
                headers={"Accept": "application/vnd.github+json"},
                json={"access_token": token},
            )
        except Exception as e:
            logger.warning(f"[GitHubLink] Could not revoke the temporary token; it expires by itself: {type(e).__name__}")


github_link_service = GitHubLinkService()
