import hmac
import hashlib
import logging
import time
import jwt
from typing import Dict, Any, List, Optional
from fastapi import Request, HTTPException, Security, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.config import settings

logger = logging.getLogger(__name__)

JWT_SECRET = getattr(settings, "jwt_secret", "") or ""
JWT_ALGORITHM = "HS256"

security_bearer = HTTPBearer(auto_error=False)

def _require_jwt_secret() -> str:
    """Refuse to sign/verify JWTs with an empty or trivially short secret (tokens would be forgeable)."""
    if len(JWT_SECRET) < 16:
        raise HTTPException(status_code=401, detail="Bearer authentication is not configured on this server.")
    return JWT_SECRET

def create_access_token(user: Any, expires_in: Optional[int] = None, via: str = "password") -> str:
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
        "via": via,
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
        from app.services.identity.user_service import user_service
        user = await user_service.get_by_id(user_id) if user_id else None
    except Exception as e:  # database unavailable
        logger.error("Could not load the signed-in account: %s", e)
        raise HTTPException(status_code=503, detail="Sign-in cannot be verified right now. Please try again.")

    if user is None:
        # A token for an account that predates the user store, or one that has been deleted.
        raise HTTPException(status_code=401, detail="Your session is no longer valid. Please sign in again.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="This account has been deactivated.")
    from app.services.identity.workspace_service import workspace_service
    try:
        workspace = await workspace_service.get(user.tenant_id)
    except Exception as e:
        logger.error("Could not load the workspace: %s", e)
        raise HTTPException(status_code=503, detail="Sign-in cannot be verified right now. Please try again.")
    if not workspace or not workspace["is_active"]:
        raise HTTPException(status_code=403, detail="This workspace is not active.")
    if int(payload.get("sv", 0)) != int(user.session_version or 1):
        raise HTTPException(status_code=401, detail="Your session has ended. Please sign in again.")

    return {
        "id": user.id,
        "username": user.full_name or user.email,
        "email": user.email,
        "role": user.role,
        "tenant_id": user.tenant_id,
        "workspace": workspace["name"],
        # Someone who came in through Salesforce may not know the starting password, and does not need it.
        "must_change_password": bool(user.must_change_password) and payload.get("via") != "salesforce",
    }


async def _act_for_tenant(user: Dict[str, Any]) -> Dict[str, Any]:
    """From here on, this request reaches only the signed-in account's own Salesforce and Jira."""
    tenant_id = user.get("tenant_id")
    if tenant_id:
        from app.services.tenant_connection_service import TenantConnectionUnavailable, tenant_connection_service
        try:
            await tenant_connection_service.act_for(tenant_id)
        except TenantConnectionUnavailable as e:
            raise HTTPException(status_code=503, detail=str(e))
    return user


async def get_current_user(
    request: Request,
    bearer: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
) -> Dict[str, Any]:
    """
    Unified authentication. Accepts the session cookie set at sign-in, or a Bearer token for
    API clients. Tenant context always comes from the validated account, never from a parameter.
    """
    session_cookie = request.cookies.get(settings.auth_cookie_name) if request else None
    if session_cookie:
        return await _act_for_tenant(await _user_from_session_token(session_cookie))

    if bearer and bearer.credentials:
        return await _act_for_tenant(await _user_from_session_token(bearer.credentials))

    # The only way in without a session, and only in local development: config.validate_secrets
    # refuses to start outside development while this is on.
    if getattr(settings, "allow_dev_auth_fallback", False):
        return await _act_for_tenant({
            "id": "usr_admin_01",
            "username": "admin_user",
            "email": "admin@company.com",
            "role": "admin",
            "tenant_id": "tenant_default"
        })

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
