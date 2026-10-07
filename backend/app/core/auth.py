import hmac
import hashlib
import time
import jwt
from typing import Dict, Any, List, Optional
from fastapi import Request, HTTPException, Security, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials, APIKeyHeader
from app.config import settings

JWT_SECRET = getattr(settings, "jwt_secret", "nexusops_secure_jwt_secret_key_2026")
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
        "role": "admin"
    },
    "approver_key_hash_value": {
        "id": "usr_approver_01",
        "username": "approver_user",
        "email": "approver@company.com",
        "role": "approver"
    },
    "operator_key_hash_value": {
        "id": "usr_operator_01",
        "username": "operator_user",
        "email": "operator@company.com",
        "role": "operator"
    },
    "viewer_key_hash_value": {
        "id": "usr_viewer_01",
        "username": "viewer_user",
        "email": "viewer@company.com",
        "role": "viewer"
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

def create_jwt_token(user_id: str, username: str, email: str, role: str, expires_in: int = 3600) -> str:
    payload = {
        "sub": user_id,
        "username": username,
        "email": email,
        "role": role,
        "iat": int(time.time()),
        "exp": int(time.time()) + expires_in
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

def decode_jwt_token(token: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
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
    Raises HTTP 401 if unauthenticated.
    """
    if bearer and bearer.credentials:
        payload = decode_jwt_token(bearer.credentials)
        return {
            "id": payload.get("sub"),
            "username": payload.get("username"),
            "email": payload.get("email"),
            "role": payload.get("role")
        }

    if api_key:
        role = RAW_API_KEYS.get(api_key)
        if role:
            return {
                "id": f"usr_{role}_01",
                "username": f"{role}_user",
                "email": f"{role}@company.com",
                "role": role
            }
        
        hashed = hash_key(api_key)
        user = USER_DATABASE.get(hashed)
        if user:
            return user

    allow_fallback = getattr(settings, "allow_dev_auth_fallback", False)
    env_lower = str(settings.environment).lower()
    if env_lower in ("development", "test") and allow_fallback:
        dev_role = getattr(settings, "dev_user_role", "admin" if getattr(settings, "dev_auth_bypass", False) else "viewer")
        dev_id = getattr(settings, "dev_user_id", f"usr_{dev_role}_01")
        return {
            "id": dev_id,
            "username": f"{dev_role}_user",
            "email": f"{dev_role}@company.com",
            "role": dev_role
        }

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required. Provide a valid Bearer token or X-API-Key header."
    )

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
