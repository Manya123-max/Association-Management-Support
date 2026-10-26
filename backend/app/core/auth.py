import hmac
import hashlib
import time
import jwt
from typing import Dict, Any, List, Optional
from fastapi import Request, HTTPException, Security, Depends, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials, APIKeyHeader
from app.config import settings


def get_jwt_secret() -> str:
    """Retrieves the JWT signing secret from settings with environment-aware validation."""
    secret = getattr(settings, "jwt_secret", "")
    if not secret:
        env_lower = str(settings.environment).strip().lower()
        if env_lower in ("development", "test"):
            return "nexusops_secure_jwt_secret_key_2026_dev_only"
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication Configuration Error: Missing JWT_SECRET in production."
        )
    return secret

def get_jwt_algorithm() -> str:
    """Retrieves the explicitly configured JWT algorithm."""
    return getattr(settings, "jwt_algorithm", "HS256")

# Exported module-level constants for backward compatibility
JWT_SECRET = get_jwt_secret()
JWT_ALGORITHM = get_jwt_algorithm()

security_bearer = HTTPBearer(auto_error=False)
security_apikey = APIKeyHeader(name="X-API-Key", auto_error=False)

# Development-only User Store and API Keys (Strictly isolated from production)
# In production and staging, these development credentials cannot authenticate.
DEV_USER_DATABASE = {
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

DEV_RAW_API_KEYS = {
    "nexus_admin_key_2026": "admin",
    "nexus_approver_key_2026": "approver",
    "nexus_operator_key_2026": "operator",
    "nexus_viewer_key_2026": "viewer"
}

# Alias for backward compatibility in existing tests
RAW_API_KEYS = DEV_RAW_API_KEYS
USER_DATABASE = DEV_USER_DATABASE

def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()

def create_jwt_token(
    user_id: str,
    username: str,
    email: str,
    role: str,
    expires_in: int = 3600,
    issuer: Optional[str] = None,
    audience: Optional[str] = None,
    secret: Optional[str] = None
) -> str:
    sec = secret or get_jwt_secret()
    alg = get_jwt_algorithm()
    now = int(time.time())
    payload: Dict[str, Any] = {
        "sub": user_id,
        "username": username,
        "email": email,
        "role": role,
        "iat": now,
        "exp": now + expires_in
    }
    iss = issuer or getattr(settings, "jwt_issuer", None)
    if iss:
        payload["iss"] = iss
    aud = audience or getattr(settings, "jwt_audience", None)
    if aud:
        payload["aud"] = aud
    return jwt.encode(payload, sec, algorithm=alg)

def decode_jwt_token(token: str, secret: Optional[str] = None) -> Dict[str, Any]:
    sec = secret or get_jwt_secret()
    alg = get_jwt_algorithm()
    try:
        options = {
            "require": ["sub", "role", "iat", "exp"],
            "verify_signature": True,
            "verify_exp": True,
            "verify_iat": True,
        }
        kwargs: Dict[str, Any] = {
            "algorithms": [alg],
            "options": options
        }
        iss = getattr(settings, "jwt_issuer", None)
        if iss:
            kwargs["issuer"] = iss
            options["verify_iss"] = True
        aud = getattr(settings, "jwt_audience", None)
        if aud:
            kwargs["audience"] = aud
            options["verify_aud"] = True

        payload = jwt.decode(token, sec, **kwargs)
        if not payload.get("sub") or not payload.get("role"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token: missing required identity claims."
            )
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has expired")
    except jwt.InvalidAlgorithmError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token algorithm")
    except (jwt.InvalidTokenError, jwt.DecodeError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token")

async def get_current_user(
    bearer: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
    api_key: Optional[str] = Depends(security_apikey)
) -> Dict[str, Any]:
    """
    Unified Authentication Dependency. Accepts Bearer JWT token or X-API-Key header.
    Rejects missing, expired, invalid, or malformed credentials with HTTP 401.
    Strictly forbids development credentials and auth bypass in production and staging.
    """
    env_lower = str(settings.environment).strip().lower()
    is_prod = env_lower in ("production", "staging")

    if bearer and bearer.credentials:
        payload = decode_jwt_token(bearer.credentials)
        return {
            "id": payload.get("sub"),
            "username": payload.get("username"),
            "email": payload.get("email"),
            "role": payload.get("role")
        }

    if api_key:
        if is_prod:
            # Production and staging categorically reject hardcoded dev credentials
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key. Development credentials cannot authenticate in production."
            )
        role = DEV_RAW_API_KEYS.get(api_key)
        if role:
            return {
                "id": f"usr_{role}_01",
                "username": f"{role}_user",
                "email": f"{role}@company.com",
                "role": role
            }
        
        hashed = hash_key(api_key)
        user = DEV_USER_DATABASE.get(hashed)
        if user:
            return user

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials."
        )

    # Development auth bypass:
    # Requires: non-production environment AND explicit DEV_AUTH_BYPASS=true opt-in.
    # NEVER activated implicitly by missing credentials or failed authentication.
    # Default role in bypass mode is "viewer", NEVER "admin".
    if not is_prod and getattr(settings, "dev_auth_bypass", False) is True:
        dev_role = getattr(settings, "dev_user_role", "viewer") or "viewer"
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
