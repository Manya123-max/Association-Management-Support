import sys
import os
from pathlib import Path
import pytest

# Ensure backend directory is in sys.path
backend_path = str(Path(__file__).resolve().parent.parent)
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from app.db.session import Base
from app.models.db_models import (
    Tenant,
    Project,
    GitHubInstallation,
    GitHubRepository,
    ProjectRepositoryMapping
)
from app.services.tenant_repository_service import (
    tenant_repository_service,
    CrossTenantAccessError,
    TenantNotFoundError
)
from app.core.auth import create_jwt_token, decode_jwt_token, get_current_tenant_id
from fastapi import HTTPException


def run_sync(coro):
    """Executes coroutine synchronously for resilient testing across sandbox environments."""
    try:
        return coro.send(None)
    except StopIteration as e:
        return e.value


class MockSession:
    """Synchronous in-memory SQLite wrapper exposing async coroutine interfaces."""
    def __init__(self, sync_session: Session):
        self._s = sync_session

    def execute(self, stmt):
        async def _ex():
            return self._s.execute(stmt)
        return _ex()

    def commit(self):
        async def _cm():
            return self._s.commit()
        return _cm()

    def flush(self):
        async def _fl():
            return self._s.flush()
        return _fl()

    def refresh(self, instance):
        async def _rf():
            return self._s.refresh(instance)
        return _rf()

    def add(self, instance):
        self._s.add(instance)

    def delete(self, instance):
        async def _dl():
            return self._s.delete(instance)
        return _dl()


class TestContext:
    def __init__(self):
        self.engine = create_engine("sqlite://", echo=False)
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.raw_session = self.session_factory()
        self.session = MockSession(self.raw_session)

    def __enter__(self):
        run_sync(tenant_repository_service.ensure_default_tenant(self.session))
        return self.session

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.raw_session.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()


def test_tenant_creation_and_isolation():
    """Verify tenants are created with isolated namespaces and unique slugs."""
    with TestContext() as session:
        tenant_a = run_sync(tenant_repository_service.create_tenant(
            session=session,
            name="Alpha Healthcare",
            slug="alpha-health"
        ))
        tenant_b = run_sync(tenant_repository_service.create_tenant(
            session=session,
            name="Beta Financial",
            slug="beta-fin"
        ))

        assert tenant_a.id != tenant_b.id
        assert tenant_a.slug == "alpha-health"
        assert tenant_b.slug == "beta-fin"

        # Verify duplicate slug is rejected
        with pytest.raises(ValueError, match="already exists"):
            run_sync(tenant_repository_service.create_tenant(
                session=session,
                name="Alpha Duplicate",
                slug="alpha-health"
            ))


def test_github_installation_tenant_isolation():
    """Verify GitHub installations belong strictly to their registered tenant owner."""
    with TestContext() as session:
        tenant_a = run_sync(tenant_repository_service.create_tenant(session, "Tenant A", "tenant-a"))
        tenant_b = run_sync(tenant_repository_service.create_tenant(session, "Tenant B", "tenant-b"))

        run_sync(tenant_repository_service.register_installation(
            session=session,
            tenant_id=tenant_a.id,
            installation_id=111111,
            account_login="org-alpha"
        ))

        run_sync(tenant_repository_service.register_installation(
            session=session,
            tenant_id=tenant_b.id,
            installation_id=222222,
            account_login="org-beta"
        ))

        # List installations for Tenant A
        list_a = run_sync(tenant_repository_service.list_installations(session, tenant_a.id))
        assert len(list_a) == 1
        assert list_a[0].installation_id == 111111

        # List installations for Tenant B
        list_b = run_sync(tenant_repository_service.list_installations(session, tenant_b.id))
        assert len(list_b) == 1
        assert list_b[0].installation_id == 222222

        # Verify Tenant A sees NO installations from Tenant B
        assert not any(i.installation_id == 222222 for i in list_a)


def test_cross_tenant_repository_registration_rejection():
    """Verify an installation belonging to Tenant B cannot be used to register a repo under Tenant A."""
    with TestContext() as session:
        tenant_a = run_sync(tenant_repository_service.create_tenant(session, "Tenant A", "tenant-a"))
        tenant_b = run_sync(tenant_repository_service.create_tenant(session, "Tenant B", "tenant-b"))

        inst_b = run_sync(tenant_repository_service.register_installation(
            session=session,
            tenant_id=tenant_b.id,
            installation_id=222222,
            account_login="org-beta"
        ))

        # Attempt to register repo under Tenant A using Tenant B's installation
        with pytest.raises(CrossTenantAccessError, match="does not belong to tenant"):
            run_sync(tenant_repository_service.register_repository(
                session=session,
                tenant_id=tenant_a.id,
                installation_id=inst_b.id,
                github_repo_id=987654,
                repo_name="stolen-repo",
                full_name="org-beta/stolen-repo"
            ))


def test_cross_tenant_project_mapping_prevention():
    """
    CRITICAL SECURITY TEST:
    Verify that an operator in Tenant A CANNOT map a repository owned by Tenant B
    to a Jira project owned by Tenant A.
    """
    with TestContext() as session:
        tenant_a = run_sync(tenant_repository_service.create_tenant(session, "Tenant A", "tenant-a"))
        tenant_b = run_sync(tenant_repository_service.create_tenant(session, "Tenant B", "tenant-b"))

        # Project in Tenant A
        proj_a = Project(
            id="proj_ALPH",
            tenant_id=tenant_a.id,
            jira_project_key="ALPH",
            jira_project_id="10101",
            name="Alpha Project",
            enabled=True
        )
        session.add(proj_a)
        run_sync(session.commit())

        # Installation and Repository in Tenant B
        inst_b = run_sync(tenant_repository_service.register_installation(
            session=session,
            tenant_id=tenant_b.id,
            installation_id=222222,
            account_login="org-beta"
        ))
        repo_b = run_sync(tenant_repository_service.register_repository(
            session=session,
            tenant_id=tenant_b.id,
            installation_id=inst_b.id,
            github_repo_id=777777,
            repo_name="beta-core",
            full_name="org-beta/beta-core"
        ))

        # Attempt cross-tenant mapping (Tenant A project -> Tenant B repository)
        with pytest.raises(CrossTenantAccessError, match="belongs to a different tenant"):
            run_sync(tenant_repository_service.map_project_to_repository(
                session=session,
                tenant_id=tenant_a.id,
                jira_project_key="ALPH",
                repository_id=repo_b.id
            ))


def test_valid_project_repository_mapping_and_primary_flag():
    """Verify valid intra-tenant mapping succeeds and primary designation rules are enforced."""
    with TestContext() as session:
        tenant = run_sync(tenant_repository_service.create_tenant(session, "Acme Corp", "acme-corp"))

        proj = Project(
            id="proj_ACME",
            tenant_id=tenant.id,
            jira_project_key="ACME",
            jira_project_id="10202",
            name="Acme Service Desk",
            enabled=True
        )
        session.add(proj)
        run_sync(session.commit())

        inst = run_sync(tenant_repository_service.register_installation(
            session=session,
            tenant_id=tenant.id,
            installation_id=333333,
            account_login="acme-org"
        ))

        repo_1 = run_sync(tenant_repository_service.register_repository(
            session=session,
            tenant_id=tenant.id,
            installation_id=inst.id,
            github_repo_id=1001,
            repo_name="acme-backend",
            full_name="acme-org/acme-backend"
        ))

        repo_2 = run_sync(tenant_repository_service.register_repository(
            session=session,
            tenant_id=tenant.id,
            installation_id=inst.id,
            github_repo_id=1002,
            repo_name="acme-frontend",
            full_name="acme-org/acme-frontend"
        ))

        # Map repo 1 as primary
        mapping_1 = run_sync(tenant_repository_service.map_project_to_repository(
            session=session,
            tenant_id=tenant.id,
            jira_project_key="ACME",
            repository_id=repo_1.id,
            is_primary=True
        ))
        assert mapping_1.is_primary is True

        # Map repo 2 as non-primary
        mapping_2 = run_sync(tenant_repository_service.map_project_to_repository(
            session=session,
            tenant_id=tenant.id,
            jira_project_key="ACME",
            repository_id=repo_2.id,
            is_primary=False
        ))
        assert mapping_2.is_primary is False

        mappings = run_sync(tenant_repository_service.list_project_mappings(session, tenant.id, "ACME"))
        assert len(mappings) == 2
        assert mappings[0].id == mapping_1.id
        assert mappings[0].is_primary is True

        # Promote repo 2 to primary -> demotes repo 1
        mapping_2_promoted = run_sync(tenant_repository_service.map_project_to_repository(
            session=session,
            tenant_id=tenant.id,
            jira_project_key="ACME",
            repository_id=repo_2.id,
            is_primary=True
        ))
        assert mapping_2_promoted.is_primary is True

        # Refresh mappings list
        mappings_updated = run_sync(tenant_repository_service.list_project_mappings(session, tenant.id, "ACME"))
        primaries = [m for m in mappings_updated if m.is_primary]
        assert len(primaries) == 1
        assert primaries[0].repository_id == repo_2.id


def test_tenant_authorization_token_claims():
    """Verify tenant_id claim is cryptographically bound into JWT and extracted by dependency."""
    token = create_jwt_token(
        user_id="usr_tenant_test",
        username="tenant_tester",
        email="test@tenant.com",
        role="operator",
        tenant_id="tenant_custom_42"
    )

    claims = decode_jwt_token(token)
    assert claims["tenant_id"] == "tenant_custom_42"
    assert claims["sub"] == "usr_tenant_test"
    assert claims["role"] == "operator"

    # Test dependency extraction
    extracted = run_sync(get_current_tenant_id(claims))
    assert extracted == "tenant_custom_42"

    # Missing tenant_id raises 403 Forbidden
    with pytest.raises(HTTPException) as exc_info:
        run_sync(get_current_tenant_id({"role": "operator"}))
    assert exc_info.value.status_code == 403
