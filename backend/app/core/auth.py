import hmac
import hashlib
import logging
import time
import jwt
from typing import Dict, Any, List, Optional
from fastapi import Request, HTTPException, Security, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials, APIKeyHeader
from app.config import settings

logger = logging.getLogger(__name__)

JWT_SECRET = getattr(settings, "jwt_secret", "") or ""
JWT_ALGORITHM = "HS256"

security_bearer = HTTPBearer(auto_error=False)
security_apikey = APIKeyHeader(name="X-API-Key", auto_error=False)

# Seeded User Store (Per-user API Keys hashed with SHA256)
# Roles: viewer, operator, approver, admin
USER_DATABASE = {
    "admin_key_hash_value": {
        "id": "usr_admin_01",
        "username": "admin_user",
        "email": "admin@company.com",
        "role": "admin",
        "tenant_id": "tenant_default"
    },
    "approver_key_hash_value": {
        "id": "usr_approver_01",
        "username": "approver_user",
        "email": "approver@company.com",
        "role": "approver",
        "tenant_id": "tenant_default"
    },
    "operator_key_hash_value": {
        "id": "usr_operator_01",
        "username": "operator_user",
        "email": "operator@company.com",
        "role": "operator",
        "tenant_id": "tenant_default"
    },
    "viewer_key_hash_value": {
        "id": "usr_viewer_01",
        "username": "viewer_user",
        "email": "viewer@company.com",
        "role": "viewer",
        "tenant_id": "tenant_default"
    }
}

# Pre-hashed lookup keys for standard test keys
RAW_API_KEYS = {
    "nexus_admin_key_2026": "admin",
    "nexus_approver_key_2026": "approver",
    "nexus_operator_key_2026": "operator",
    "nexus_viewer_key_2026": "viewer"
}

def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()

def _is_dev_auth_allowed() -> bool:
    """Allow hardcoded/placeholder API keys only in development or explicit dev fallback mode."""
    return (
        str(getattr(settings, "environment", "")).lower() == "development"
        or bool(getattr(settings, "allow_dev_auth_fallback", False))
    )

def _require_jwt_secret() -> str:
    """Refuse to sign/verify JWTs with an empty or trivially short secret (tokens would be forgeable)."""
    if len(JWT_SECRET) < 16:
        raise HTTPException(status_code=401, detail="Bearer authentication is not configured on this server.")
    return JWT_SECRET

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

async def get_current_user(
    bearer: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
    api_key: Optional[str] = Depends(security_apikey)
) -> Dict[str, Any]:
    """
    Unified Authentication Dependency. Accepts Bearer JWT token or X-API-Key header.
    Derives tenant context from validated claims rather than frontend parameters.
    Raises HTTP 401 if unauthenticated.
    """
    if bearer and bearer.credentials:
        payload = decode_jwt_token(bearer.credentials)
        return {
            "id": payload.get("sub"),
            "username": payload.get("username"),
            "email": payload.get("email"),
            "role": payload.get("role"),
            "tenant_id": payload.get("tenant_id", "tenant_default")
        }

    if api_key:
        if _is_dev_auth_allowed():
            role = RAW_API_KEYS.get(api_key)
            if role:
                logger.warning(
                    "Hardcoded RAW_API_KEYS dev/fallback authentication used for role '%s' (environment=%s).",
                    role,
                    getattr(settings, "environment", "unknown"),
                )
                return {
                    "id": f"usr_{role}_01",
                    "username": f"{role}_user",
                    "email": f"{role}@company.com",
                    "role": role,
                    "tenant_id": "tenant_default"
                }

            hashed = hash_key(api_key)
            user = USER_DATABASE.get(hashed)
            if user:
                logger.warning(
                    "Placeholder USER_DATABASE dev/fallback authentication used for user '%s' (environment=%s).",
                    user.get("username"),
                    getattr(settings, "environment", "unknown"),
                )
                return {
                    **user,
                    "tenant_id": user.get("tenant_id", "tenant_default")
                }
        else:
            logger.warning(
                "Rejected X-API-Key authentication attempt: hardcoded/placeholder API keys are disabled in environment '%s'.",
                getattr(settings, "environment", "unknown"),
            )

    if getattr(settings, "allow_dev_auth_fallback", False):
        return {
            "id": "usr_admin_01",
            "username": "admin_user",
            "email": "admin@company.com",
            "role": "admin",
            "tenant_id": "tenant_default"
        }

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required. Provide a valid Bearer token or X-API-Key header."
    )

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
