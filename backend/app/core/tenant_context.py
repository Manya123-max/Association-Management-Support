"""
Which company the current work belongs to.

The company is set once, from the signed-in account, the queued job or the signed link, and follows
the work through async calls and `asyncio.to_thread`. Database sessions and per-company services read
it from here. Work with no company is refused rather than treated as the first company's.
"""
import re
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, Iterator, Optional

DEFAULT_TENANT = "tenant_default"
# For code that only touches shared tables, such as finding an account at sign-in.
SYSTEM = "__system__"

_TENANT_ID = re.compile(r"^tenant_[a-z0-9_]{1,40}$")
_current: ContextVar[Optional[str]] = ContextVar("current_tenant", default=None)
_process_default: Optional[str] = None


class MissingTenantContext(RuntimeError):
    """Company data was used without saying which company it is for."""


def check_tenant_id(tenant_id: str) -> str:
    """Tenant ids become schema and folder names, so only plain ones are accepted."""
    if not _TENANT_ID.match(tenant_id or ""):
        raise ValueError(f"Not a valid company id: {tenant_id!r}")
    return tenant_id


def current_scope() -> str:
    """The company in use, or SYSTEM. Raises when neither was set."""
    scope = _current.get() or _process_default
    if not scope:
        raise MissingTenantContext("No company is set for this work.")
    return scope


def current_tenant() -> str:
    """The company in use. Raises when none was set."""
    scope = current_scope()
    if scope == SYSTEM:
        raise MissingTenantContext("Company data was used in shared system work.")
    return scope


def is_default_tenant() -> bool:
    """The first company, the only one that may use the .env credentials and the bundled files."""
    return current_tenant() == DEFAULT_TENANT


def set_current_tenant(tenant_id: str) -> None:
    """Sets the company for the rest of this request or task."""
    _current.set(check_tenant_id(tenant_id))


def use_process_default(tenant_id: Optional[str]) -> None:
    """For command line scripts and tests, which work for one company throughout. Never the server."""
    global _process_default
    _process_default = check_tenant_id(tenant_id) if tenant_id else None


@contextmanager
def tenant_scope(tenant_id: str) -> Iterator[None]:
    token = _current.set(tenant_id if tenant_id == SYSTEM else check_tenant_id(tenant_id))
    try:
        yield
    finally:
        _current.reset(token)


def system_scope():
    return tenant_scope(SYSTEM)


def scoped_key(key: str) -> str:
    """A key that cannot clash between companies, for locks and queues shared by all of them."""
    tenant = current_tenant()
    return key if tenant == DEFAULT_TENANT else f"{tenant}|{key}"


class PerTenant:
    """
    Stands in for a service object and gives each company its own instance.

    Attribute reads and writes go to the current company's instance, so credentials, caches and
    stored state cannot be seen by another company.
    """

    __slots__ = ("_pt_factory", "_pt_instances", "_pt_lock")

    def __init__(self, factory: Callable[[], Any]) -> None:
        object.__setattr__(self, "_pt_factory", factory)
        object.__setattr__(self, "_pt_instances", {})
        object.__setattr__(self, "_pt_lock", threading.RLock())

    def _pt_current(self) -> Any:
        instances: Dict[str, Any] = object.__getattribute__(self, "_pt_instances")
        tenant = current_tenant()
        if tenant not in instances:
            with object.__getattribute__(self, "_pt_lock"):
                if tenant not in instances:
                    instances[tenant] = object.__getattribute__(self, "_pt_factory")()
        return instances[tenant]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._pt_current(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._pt_current(), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self._pt_current(), name)

    def __dir__(self):
        return dir(self._pt_current())
