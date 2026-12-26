"""
Managing console accounts is for administrators only. The backend is the boundary; the page
is merely hidden, so these tests check the API refuses everyone else.
"""
import inspect

import pytest

from app.api.v1 import auth as auth_api
from app.core.auth import require_role

ACCOUNT_ENDPOINTS = [
    auth_api.list_users,
    auth_api.create_user,
    auth_api.set_user_role,
    auth_api.set_user_active,
    auth_api.resync_user_role,
]


def _roles_required(endpoint):
    """Reads the roles out of the require_role dependency on an endpoint."""
    for parameter in inspect.signature(endpoint).parameters.values():
        default = parameter.default
        dependency = getattr(default, "dependency", None)
        if dependency is None:
            continue
        closure = inspect.getclosurevars(dependency).nonlocals
        if "allowed_roles" in closure:
            return closure["allowed_roles"]
    return None


@pytest.mark.parametrize("endpoint", ACCOUNT_ENDPOINTS, ids=lambda e: e.__name__)
def test_every_account_endpoint_is_administrator_only(endpoint):
    assert _roles_required(endpoint) == ["admin"]


@pytest.mark.parametrize("role", ["viewer", "operator", "approver", None, ""])
def test_require_role_refuses_everyone_who_is_not_an_administrator(role):
    import asyncio
    from fastapi import HTTPException

    checker = require_role(["admin"])
    with pytest.raises(HTTPException) as refused:
        asyncio.run(checker(current_user={"email": "someone@example.com", "role": role}))
    assert refused.value.status_code == 403


def test_an_administrator_is_allowed_through():
    import asyncio

    checker = require_role(["admin"])
    user = asyncio.run(checker(current_user={"email": "admin@example.com", "role": "admin"}))
    assert user["role"] == "admin"


# ---------------------------------------------------------------- no hardcoded way in

def test_the_hardcoded_api_keys_are_gone():
    """
    Four keys were compiled into the source and granted a role to anyone who sent one. They
    worked whenever ENVIRONMENT was development, so they walked straight past the login page.
    """
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "app" / "core" / "auth.py"
    text = source.read_text(encoding="utf-8")
    for key in ("nexus_admin_key_2026", "nexus_approver_key_2026",
                "nexus_operator_key_2026", "nexus_viewer_key_2026"):
        assert key not in text, f"{key} is still in the source"
    assert "RAW_API_KEYS" not in text
    assert "USER_DATABASE" not in text


def test_authentication_accepts_only_a_session_or_a_bearer_token():
    """No API-key parameter remains, so an X-API-Key header cannot authenticate anyone."""
    import inspect
    from app.core.auth import get_current_user, get_current_user_optional

    for fn in (get_current_user, get_current_user_optional):
        parameters = set(inspect.signature(fn).parameters)
        assert "api_key" not in parameters, f"{fn.__name__} still takes an api_key"
        assert parameters == {"request", "bearer"}
