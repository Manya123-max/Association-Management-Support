"""
Keeps every tenant's rows apart without relying on each query to remember.

A model that inherits TenantOwned gets a tenant_id, filled in from the current tenant on insert.
Every ORM select, update and delete that touches such a model is then limited to the current
tenant, including inside joins and subqueries. Work with no tenant set is refused.

Raw SQL and Core statements against table objects are not covered: use the models.
"""
from sqlalchemy import Column, ForeignKey, String, event
from sqlalchemy.orm import Session, declared_attr, with_loader_criteria

from app.core.tenant_context import bound_tenant_id, current_tenant_id


class TenantOwned:
    # Set on models whose natural key (a Jira ticket key, say) is only unique within one tenant.
    _tenant_in_key = False

    @declared_attr
    def tenant_id(cls):
        return Column(
            String(64),
            ForeignKey("tenants.id", ondelete="CASCADE"),
            primary_key=cls._tenant_in_key,
            nullable=False,
            default=current_tenant_id,
            index=not cls._tenant_in_key,
        )


@event.listens_for(Session, "do_orm_execute")
def _limit_to_current_tenant(state) -> None:
    if not (state.is_select or state.is_update or state.is_delete):
        return
    # Loading a relationship or an expired column starts from a row that was already checked, and
    # the foreign keys include the tenant, so it cannot reach another tenant's rows.
    if state.is_relationship_load or state.is_column_load:
        return
    if any(issubclass(m.class_, TenantOwned) for m in state.all_mappers):
        tenant_id = current_tenant_id()  # raises if there is none
    else:
        # Nothing tenant-owned at the top level. One hidden in a subquery is still limited, and
        # with no tenant the empty id matches nothing.
        tenant_id = bound_tenant_id() or ""
    state.statement = state.statement.options(
        with_loader_criteria(TenantOwned, lambda cls: cls.tenant_id == tenant_id, include_aliases=True)
    )
