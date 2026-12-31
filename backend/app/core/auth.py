import ipaddress
import logging
import time
from urllib.parse import urlsplit
import jwt
from typing import Dict, Any, List, Optional
from fastapi import Request, HTTPException, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.config import settings
from app.core.tenant_context import DEFAULT_TENANT, set_current_tenant

logger = logging.getLogger(__name__)

JWT_SECRET = getattr(settings, "jwt_secret", "") or ""
JWT_ALGORITHM = "HS256"

security_bearer = HTTPBearer(auto_error=False)

def _require_jwt_secret() -> str:
    """Refuse to sign/verify JWTs with an empty or trivially short secret (tokens would be forgeable)."""
    if len(JWT_SECRET) < 16:
        raise HTTPException(status_code=401, detail="Bearer authentication is not configured on this server.")
    return JWT_SECRET

def create_access_token(user: Any, expires_in: Optional[int] = None) -> str:
    """
    Mints a session token for a console account. `sv` carries the account's session version, so
    changing a password or deactivating an account invalidates tokens already issued.
    """
    seconds = expires_in if expires_in is not None else settings.auth_access_token_minutes * 60
    payload = {
        "sub": user.id,
        "username": user.full_name or user.email,
        "email": user.email,
        "role": user.role,
        "tenant_id": user.tenant_id,
        "sv": int(user.session_version or 1),
        "iat": int(time.time()),
        "exp": int(time.time()) + seconds,
    }
    return jwt.encode(payload, _require_jwt_secret(), algorithm=JWT_ALGORITHM)


def create_jwt_token(user_id: str, username: str, email: str, role: str, tenant_id: str = "tenant_default", expires_in: int = 3600) -> str:
    payload = {
        "sub": user_id,
        "username": username,
        "email": email,
        "role": role,
        "tenant_id": tenant_id,
        "iat": int(time.time()),
        "exp": int(time.time()) + expires_in
    }
    return jwt.encode(payload, _require_jwt_secret(), algorithm=JWT_ALGORITHM)

def decode_jwt_token(token: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, _require_jwt_secret(), algorithms=[JWT_ALGORITHM], options={"require": ["exp", "sub"]})
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token has expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid authentication token")

async def _user_from_session_token(token: str) -> Dict[str, Any]:
    """Validates a session token against the live account, not just the signature."""
    payload = decode_jwt_token(token)
    user_id = payload.get("sub")

    try:
        from app.services.identity.shared_accounts_service import shared_accounts
        from app.services.identity.user_service import user_service
        shared_accounts.refresh_soon()
        user, company = await user_service.get_with_company(user_id) if user_id else (None, None)
    except Exception as e:  # database unavailable
        logger.error("Could not load the signed-in account: %s", e)
        raise HTTPException(status_code=503, detail="Sign-in cannot be verified right now. Please try again.")

    if user is None:
        # A token for an account that predates the user store, or one that has been deleted.
        raise HTTPException(status_code=401, detail="Your session is no longer valid. Please sign in again.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="This account has been deactivated.")
    if company is None or not company.is_active:
        raise HTTPException(status_code=403, detail="Your company's access is paused. Contact the platform administrator.")
    if int(payload.get("sv", 0)) != int(user.session_version or 1):
        raise HTTPException(status_code=401, detail="Your session has ended. Please sign in again.")

    return {
        "id": user.id,
        "username": user.full_name or user.email,
        "email": user.email,
        "role": user.role,
        "tenant_id": user.tenant_id,
        "company_name": company.name,
        "is_platform_admin": user.role == "admin" and user.tenant_id == DEFAULT_TENANT,
        "must_change_password": bool(user.must_change_password),
    }


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver", "cms-backend", "backend"}
_DOCKER_LOCAL_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)


def _extract_hostname(host_value: str) -> str:
    raw = (host_value or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw if "://" in raw else f"//{raw}")
    return (parsed.hostname or "").lower()


def _is_non_public_ip(ip_str: str) -> bool:
    if ip_str == "testclient":
        return True
    try:
        addr = ipaddress.ip_address(ip_str.strip())
        return addr.is_loopback or any(addr in net for net in _DOCKER_LOCAL_NETS)
    except ValueError:
        return False


def _is_dev_fallback_allowed(request: Optional[Request]) -> bool:
    """Dev auth fallback may grant admin ONLY in local loopback development, never on a public server."""
    if not getattr(settings, "allow_dev_auth_fallback", False):
        return False
    if str(getattr(settings, "environment", "")).lower() != "development":
        return False

    pub_host = _extract_hostname(getattr(settings, "ams_public_url", "") or "")
    if pub_host and pub_host not in {"localhost", "127.0.0.1", "::1"}:
        return False

    if request is not None:
        headers = getattr(request, "headers", None) or {}
        forwarded_host = headers.get("x-forwarded-host", "")
        if forwarded_host and _extract_hostname(forwarded_host.split(",")[0]) not in _LOOPBACK_HOSTS:
            return False

        host_header = headers.get("host", "")
        if host_header and _extract_hostname(host_header) not in _LOOPBACK_HOSTS:
            return False

        forwarded_for = headers.get("x-forwarded-for", "")
        if forwarded_for:
            for hop in forwarded_for.split(","):
                if hop.strip() and not _is_non_public_ip(hop):
                    return False

        client_obj = getattr(request, "client", None)
        client_host = getattr(client_obj, "host", "") if client_obj else ""
        if client_host and not _is_non_public_ip(client_host):
            return False

    return True


async def get_current_user(
    request: Request,
    bearer: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
) -> Dict[str, Any]:
    """
    Unified authentication. Accepts the session cookie set at sign-in, or a Bearer token for
    API clients. Tenant context always comes from the validated account, never from a parameter.
    """
    user_info: Optional[Dict[str, Any]] = None
    session_cookie = request.cookies.get(settings.auth_cookie_name) if request else None
    if session_cookie:
        user_info = await _user_from_session_token(session_cookie)
    elif bearer and bearer.credentials:
        user_info = await _user_from_session_token(bearer.credentials)
    elif _is_dev_fallback_allowed(request):
        user_info = {
            "id": "usr_admin_01",
            "username": "admin_user",
            "email": "admin@company.com",
            "role": "admin",
            "tenant_id": DEFAULT_TENANT,
            "must_change_password": False,
        }

    if user_info is not None:
        # Everything after this, including the database, works only on this person's company.
        set_current_tenant(user_info["tenant_id"])
        if user_info.get("must_change_password"):
            req_path = ((request.url.path if getattr(request, "url", None) else "") or "").rstrip("/")
            if req_path not in {"/api/v1/auth/me", "/api/v1/auth/change-password", "/api/v1/auth/logout"}:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Password change required before accessing the console.",
                )
        return user_info

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required. Provide a valid Bearer token or X-API-Key header."
    )

async def get_current_user_optional(
    request: Request,
    bearer: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
) -> Optional[Dict[str, Any]]:
    """Like get_current_user, but returns None instead of refusing when nobody is signed in."""
    try:
        return await get_current_user(request, bearer)
    except HTTPException:
        return None


def create_scoped_token(purpose: str, claims: Dict[str, Any], expires_in: int) -> str:
    """A token that authorises one narrow thing, such as reviewing a single approval request."""
    payload = {**claims, "purpose": purpose, "iat": int(time.time()), "exp": int(time.time()) + expires_in}
    return jwt.encode(payload, _require_jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_scoped_token(token: str, purpose: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, _require_jwt_secret(), algorithms=[JWT_ALGORITHM], options={"require": ["exp"]})
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="This link has expired. Please open the request from the console.")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="This link is not valid.")
    if payload.get("purpose") != purpose:
        raise HTTPException(status_code=401, detail="This link is not valid for that action.")
    return payload


async def get_current_tenant_id(
    current_user: Dict[str, Any] = Depends(get_current_user)
) -> str:
    """
    Tenant isolation dependency. Enforces that all tenant-scoped operations
    derive tenant_id strictly from the authenticated identity, never from untrusted client params.
    """
    tenant_id = current_user.get("tenant_id")
    if not tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authenticated user is not assigned to an active tenant."
        )
    return tenant_id

def require_role(allowed_roles: List[str]):
    """
    Role Authorization Dependency. Enforces role-based access control.
    """
    async def role_checker(current_user: Dict[str, Any] = Depends(get_current_user)):
        user_role = current_user.get("role")
        if user_role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access Forbidden: Role '{user_role}' does not have permission for this operation."
            )
        return current_user
    return role_checker
