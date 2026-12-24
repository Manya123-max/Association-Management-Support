"""
Which tenant the current piece of work belongs to.

The Salesforce and Jira clients are chosen from this value, so it decides whose org gets written
to. It is set once, at the edge: from the signed-in account for a request, from the job for
queued work, from the approval for an emailed link. It lives in a ContextVar, so concurrent
requests each see their own value, and asyncio.to_thread / create_task carry it along.

There is deliberately no default. Work that reaches a client without a tenant is a bug, and
guessing would send one customer's change to another customer's org.
"""
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import AsyncIterator, Iterator, Optional

# The one tenant that may use the Salesforce and Jira credentials in .env.
DEFAULT_TENANT_ID = "tenant_default"

_current_tenant: ContextVar[Optional[str]] = ContextVar("current_tenant", default=None)


class TenantNotBound(RuntimeError):
    """A tenant's client was requested by work that does not belong to any tenant."""


def bound_tenant_id() -> Optional[str]:
    """The tenant, or None. Use current_tenant_id unless having none is a normal case."""
    return _current_tenant.get()


def current_tenant_id() -> str:
    tenant_id = _current_tenant.get()
    if not tenant_id:
        raise TenantNotBound(
            "No tenant is set for this work, so there is no Salesforce or Jira connection to use. "
            "Wrap it in tenant_session(tenant_id)."
        )
    return tenant_id


def bind_tenant(tenant_id: str) -> None:
    """Sets the tenant for the rest of the current task. For request entry points."""
    if not tenant_id:
        raise TenantNotBound("Cannot bind an empty tenant.")
    _current_tenant.set(tenant_id)


@contextmanager
def tenant_scope(tenant_id: str) -> Iterator[str]:
    """Sets the tenant for a block, then restores whatever was there before."""
    if not tenant_id:
        raise TenantNotBound("Cannot bind an empty tenant.")
    token = _current_tenant.set(tenant_id)
    try:
        yield tenant_id
    finally:
        _current_tenant.reset(token)


@asynccontextmanager
async def tenant_session(tenant_id: str) -> AsyncIterator[str]:
    """tenant_scope, plus that tenant's stored credentials loaded and current."""
    from app.services.tenant_connection_service import tenant_connection_service

    with tenant_scope(tenant_id):
        await tenant_connection_service.ensure_loaded(tenant_id)
        yield tenant_id
