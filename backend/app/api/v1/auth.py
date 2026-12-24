"""
Console sign-in.

Two ways in: a local account with a password, or Sign in with Salesforce. Either way the session
is a short-lived token in an httpOnly cookie, and the role attached to it is derived from the
connected Salesforce org and Jira account rather than chosen by the caller.
"""
import logging
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.core import oauth_state
from app.core.auth import create_access_token, get_current_tenant_id, get_current_user, require_role
from app.services.identity.password import WeakPasswordError
from app.services.identity.salesforce_oauth_service import OAuthError, salesforce_oauth_service
from app.services.identity.user_service import AuthError, ChooseWorkspace, RegistrationError, user_service
from app.services.identity.workspace_service import workspace_service

logger = logging.getLogger("auth_api")

router = APIRouter(prefix="/auth", tags=["Console Sign-In"])


class LoginRequest(BaseModel):
    email: str
    password: str
    workspace: Optional[str] = Field(default=None, description="Only needed when the account exists in several")


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class CreateUserRequest(BaseModel):
    email: str
    full_name: Optional[str] = None
    password: Optional[str] = Field(default=None, description="Optional starting password; omit for Salesforce-only sign-in")
    role_override: Optional[str] = None


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        max_age=settings.auth_access_token_minutes * 60,
        httponly=True,                      # not readable by page scripts
        secure=settings.cookie_is_secure,   # HTTPS only outside local development
        samesite="lax",                     # survives the OAuth redirect back from Salesforce
        path="/",
    )


def _console_url(path: str = "/") -> str:
    base = (settings.approval_console_base_url or settings.ams_public_url or "").rstrip("/")
    if not path.startswith("/"):
        path = "/" + path
    return f"{base}{path}" if base else path


@router.get("/providers", response_model=Dict[str, Any])
async def list_sign_in_methods():
    """Which ways of signing in this server offers. Safe to call without a session."""
    return {
        "local": True,
        "salesforce": salesforce_oauth_service.is_configured(),
        "self_signup": settings.auth_allow_self_signup,
        "allowed_email_domains": settings.allowed_email_domains_list,
    }


@router.post("/login", response_model=Dict[str, Any])
async def login(payload: LoginRequest, response: Response):
    try:
        user = await user_service.authenticate(payload.email, payload.password, payload.workspace)
    except ChooseWorkspace as e:
        return {"choose_workspace": e.workspaces}
    except AuthError as e:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(e))
    token = create_access_token(user)
    _set_session_cookie(response, token)
    return {"user": user_service.to_public(user), "access_token": token, "token_type": "bearer"}


@router.post("/logout", response_model=Dict[str, Any])
async def logout(response: Response):
    response.delete_cookie(settings.auth_cookie_name, path="/")
    return {"status": "signed_out"}


@router.get("/me", response_model=Dict[str, Any])
async def who_am_i(current_user: Dict[str, Any] = Depends(get_current_user)):
    return current_user


@router.post("/change-password", response_model=Dict[str, Any])
async def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    try:
        user = await user_service.authenticate(
            current_user["email"], payload.current_password, current_user["tenant_id"])
    except AuthError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your current password is not correct.")
    try:
        await user_service.set_password(user.id, payload.new_password)
    except WeakPasswordError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    # Changing the password ends every existing session, including this one.
    response.delete_cookie(settings.auth_cookie_name, path="/")
    return {"status": "password_changed", "message": "Your password was changed. Please sign in again."}


# ---------------------------------------------------------------- Sign in with Salesforce

SIGN_IN_COOKIE = "signin_salesforce"


def _safe_next(path: Optional[str]) -> str:
    """Only a page of this console, never another site."""
    path = path or "/"
    if not path.startswith("/") or path.startswith("//") or "\\" in path or any(ord(c) < 32 for c in path):
        return "/"
    return path


def _login_failed(message: str, next_path: str = "/") -> RedirectResponse:
    query = {"error": message, **({"next": next_path} if next_path != "/" else {})}
    return RedirectResponse(_console_url(f"/login?{urlencode(query)}"), status_code=302)


@router.get("/salesforce/start")
async def start_salesforce_sign_in(
    next: str = Query(default="/"),
    my_domain: Optional[str] = Query(default=None, max_length=255, description="The org's own My Domain address"),
    env: Optional[str] = Query(default=None, pattern="^(production|sandbox)$"),
    again: bool = Query(default=False, description="Ask who is signing in, even if the browser is signed in"),
):
    next_path = _safe_next(next)
    try:
        attempt = salesforce_oauth_service.attempt(my_domain, env)
    except OAuthError as e:
        return _login_failed(str(e), next_path)
    redirect = RedirectResponse("/", status_code=302)
    state = await oauth_state.begin(redirect, SIGN_IN_COOKIE, "/api/v1/auth", {**attempt, "next": next_path})
    redirect.headers["location"] = salesforce_oauth_service.authorize_url(attempt, state, again)
    return redirect


@router.get("/salesforce/callback")
async def complete_salesforce_sign_in(
    request: Request,
    code: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    error: Optional[str] = Query(default=None),
):
    try:
        attempt = await oauth_state.finish(request, SIGN_IN_COOKIE, state)
    except oauth_state.WrongBrowser:
        return _login_failed("Please finish signing in with the same browser you started in.")
    if not attempt:
        return _login_failed("This sign-in link has expired or was already used. Please try again.")
    next_path = attempt["next"]
    if error or not code:
        # The address is not trusted, so its wording is never shown.
        logger.info("Salesforce sign-in was not completed: %s", (error or "no code")[:60])
        return _login_failed("Salesforce did not complete the sign-in. Please try again.", next_path)
    try:
        identity = await salesforce_oauth_service.complete(code, attempt)
        if not await workspace_service.is_active(identity["tenant_id"]):
            raise OAuthError("This workspace is not active. Please contact your administrator.")
        user, _created = await user_service.upsert_from_salesforce(
            salesforce_user_id=identity["salesforce_user_id"],
            organization_id=identity["organization_id"],
            email=identity["email"],
            full_name=identity.get("full_name"),
            tenant_id=identity["tenant_id"],
            details={"username": identity.get("username")},
        )
    except (OAuthError, AuthError, RegistrationError) as e:
        return _login_failed(str(e), next_path)

    redirect = RedirectResponse(_console_url(next_path), status_code=302)
    _set_session_cookie(redirect, create_access_token(user, via="salesforce"))
    return redirect


# ---------------------------------------------------------------- Account administration

@router.get("/users", response_model=List[Dict[str, Any]])
async def list_users(
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
):
    return await user_service.list_users(tenant_id)


@router.post("/users", response_model=Dict[str, Any], status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: CreateUserRequest,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
):
    try:
        return await user_service.create_user(
            payload.email,
            tenant_id=tenant_id,
            password=payload.password,
            full_name=payload.full_name,
            # An administrator inviting a colleague is the vouching step, so the address counts
            # as proven. Without this the account would stay a viewer and could not approve.
            email_verified=True,
            invited_by=current_user.get("id"),
            role_override=payload.role_override,
            must_change_password=bool(payload.password),
        )
    except (RegistrationError, WeakPasswordError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.patch("/users/{user_id}/role", response_model=Dict[str, Any])
async def set_user_role(
    user_id: str,
    payload: Dict[str, Any] = Body(...),
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
):
    if user_id == current_user.get("id"):
        raise HTTPException(status_code=400, detail="You cannot change your own role.")
    try:
        return await user_service.set_role_override(user_id, payload.get("role_override"), tenant_id)
    except (RegistrationError, AuthError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.patch("/users/{user_id}/active", response_model=Dict[str, Any])
async def set_user_active(
    user_id: str,
    payload: Dict[str, Any] = Body(...),
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
):
    if user_id == current_user.get("id"):
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account.")
    try:
        return await user_service.set_active(user_id, bool(payload.get("is_active", True)), tenant_id)
    except AuthError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))


@router.post("/users/{user_id}/resync-role", response_model=Dict[str, Any])
async def resync_user_role(
    user_id: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(require_role(["admin"])),
):
    """Re-reads the connected Salesforce org and Jira account and updates this person's role."""
    try:
        return await user_service.resync_role(user_id, tenant_id)
    except AuthError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
