"""One client object per tenant, behind the module-level name the rest of the code imports."""
import threading
from typing import Any, Callable, Dict, Generic, TypeVar

from app.core.tenant_context import current_tenant_id

T = TypeVar("T")


class TenantClients(Generic[T]):
    """
    Forwards every attribute to the current tenant's own client.

    Tokens, sessions and caches live on the per-tenant object, so two tenants working at the same
    moment never share any of them. Raises TenantNotBound when no tenant is set.
    """

    def __init__(self, factory: Callable[[str], T]) -> None:
        object.__setattr__(self, "_factory", factory)
        object.__setattr__(self, "_clients", {})
        object.__setattr__(self, "_lock", threading.Lock())

    def for_tenant(self, tenant_id: str) -> T:
        clients: Dict[str, T] = object.__getattribute__(self, "_clients")
        client = clients.get(tenant_id)
        if client is None:
            with object.__getattribute__(self, "_lock"):
                client = clients.get(tenant_id)
                if client is None:
                    client = clients[tenant_id] = object.__getattribute__(self, "_factory")(tenant_id)
        return client

    # Only reached for names not defined above, which is every client method and attribute.
    def __getattr__(self, name: str) -> Any:
        return getattr(self.for_tenant(current_tenant_id()), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self.for_tenant(current_tenant_id()), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self.for_tenant(current_tenant_id()), name)
