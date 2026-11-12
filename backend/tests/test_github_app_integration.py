import os
import time
import json
import hmac
import hashlib
import pytest
from unittest.mock import patch, MagicMock
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.backends import default_backend
import jwt

from app.services.github_auth_service import (
    GitHubAuthService,
    GitHubCredentialsError,
    GitHubInstallationError
)
from app.services.github_service import GitHubService
from app.models.db_models import Tenant, GitHubInstallation, GitHubRepository
from app.services.tenant_repository_service import CrossTenantAccessError


# --- Test Helpers & Mock Fixtures ---

def generate_test_rsa_pem():
    """Generates an ephemeral RSA private key in PEM format for unit tests."""
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
        backend=default_backend()
    )
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption()
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return pem.decode("utf-8"), public_pem.decode("utf-8")


TEST_PRIVATE_KEY_PEM, TEST_PUBLIC_KEY_PEM = generate_test_rsa_pem()
TEST_APP_ID = "987654"
TEST_WEBHOOK_SECRET = "ams_test_github_webhook_secret_secure_2026"


def run_sync(coro):
    """Executes coroutine synchronously and recursively for resilient testing across Windows sandbox."""
    stack = [coro]
    val = None
    while stack:
        try:
            nxt = stack[-1].send(val)
            if hasattr(nxt, "send"):
                stack.append(nxt)
                val = None
            else:
                val = nxt
        except StopIteration as e:
            stack.pop()
            val = e.value
    return val


class MockResponse:
    """Explicit response object replacing MagicMock to avoid callable confusion."""
    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json_data = json_data or {}
        self.text = text

    def json(self):
        return self._json_data


class MockClient:
    """Mock for HTTP client avoiding network sockets and event loop deadlocks."""
    def __init__(self, post_resp=None, get_resp=None):
        self._post_resp = post_resp
        self._get_resp = get_resp
        self.post_calls = []
        self.get_calls = []

    async def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        if isinstance(self._post_resp, list):
            return self._post_resp.pop(0)
        return self._post_resp

    async def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        if isinstance(self._get_resp, list):
            return self._get_resp.pop(0)
        return self._get_resp


class MockSyncSession:
    """Synchronous mock session for DB operations in unit tests with sequential return values."""
    def __init__(self, sequence=None):
        self._seq = list(sequence or [])
        self.added = []
        self.deleted = []
        self.committed = False

    def add(self, obj):
        self.added.append(obj)

    def execute(self, stmt):
        async def _ex():
            val = self._seq.pop(0) if self._seq else None
            class ResultWrapper:
                def __init__(self, v):
                    self.v = v
                def scalar_one_or_none(self):
                    return self.v
                def first(self):
                    return self.v
                def all(self):
                    return self.v if isinstance(self.v, list) else []
            return ResultWrapper(val)
        return _ex()

    def commit(self):
        async def _cm():
            self.committed = True
        return _cm()


# --- 1. GitHub App JWT Generation & Private Key Handling Tests ---

def test_jwt_generation_valid():
    """Verifies RS256 JWT generation with valid iss, iat, exp claims."""
    with patch("app.config.settings.github_app_id", TEST_APP_ID), \
         patch("app.config.settings.github_app_private_key", TEST_PRIVATE_KEY_PEM), \
         patch("app.config.settings.github_app_private_key_path", ""):
        
        service = GitHubAuthService()
        token = service.generate_app_jwt(expiration_seconds=600)
        assert isinstance(token, str) and len(token) > 50

        # Decode using public key to verify signature and claims
        decoded = jwt.decode(token, TEST_PUBLIC_KEY_PEM, algorithms=["RS256"])
        assert decoded["iss"] == TEST_APP_ID
        now = int(time.time())
        assert decoded["iat"] <= now
        assert decoded["exp"] > now
        assert decoded["exp"] - decoded["iat"] <= 661


def test_missing_app_id_handling():
    """Verifies clear error when GITHUB_APP_ID is missing."""
    with patch("app.config.settings.github_app_id", ""), \
         patch("app.config.settings.github_app_private_key", TEST_PRIVATE_KEY_PEM):
        service = GitHubAuthService()
        assert service.is_configured() is False
        with pytest.raises(GitHubCredentialsError, match="GITHUB_APP_ID is not configured"):
            service.generate_app_jwt()


def test_missing_private_key_handling():
    """Verifies clear error when private key is missing."""
    with patch("app.config.settings.github_app_id", TEST_APP_ID), \
         patch("app.config.settings.github_app_private_key", ""), \
         patch("app.config.settings.github_app_private_key_path", ""):
        service = GitHubAuthService()
        assert service.is_configured() is False
        with pytest.raises(GitHubCredentialsError, match="GitHub App Private Key not found"):
            service.generate_app_jwt()


def test_invalid_private_key_handling():
    """Verifies that an invalid/malformed PEM string fails safely with GitHubCredentialsError."""
    with patch("app.config.settings.github_app_id", TEST_APP_ID), \
         patch("app.config.settings.github_app_private_key", "-----BEGIN RSA PRIVATE KEY-----\nINVALID_KEY_DATA\n-----END RSA PRIVATE KEY-----"), \
         patch("app.config.settings.github_app_private_key_path", ""):
        service = GitHubAuthService()
        with pytest.raises(GitHubCredentialsError):
            service.generate_app_jwt()


# --- 2. Installation Access Token & Caching Tests ---

def test_installation_token_generation_and_caching():
    """Verifies token generation, in-memory caching, and avoiding redundant HTTP requests."""
    with patch("app.config.settings.github_app_id", TEST_APP_ID), \
         patch("app.config.settings.github_app_private_key", TEST_PRIVATE_KEY_PEM), \
         patch("app.config.settings.github_app_private_key_path", ""):
        
        inst_id = 12345
        tenant = "tenant_test_1"

        mock_resp = MockResponse(
            status_code=201,
            json_data={
                "token": "ghs_mocked_token_xyz_123",
                "expires_at": "2030-01-01T00:00:00Z",
                "permissions": {"contents": "read", "metadata": "read"},
                "repository_selection": "all"
            }
        )

        mock_client = MockClient(post_resp=mock_resp)
        service = GitHubAuthService(client=mock_client)

        # First call: hits GitHub API via client.post
        token1 = run_sync(service.get_installation_access_token(inst_id, tenant))
        assert token1 == "ghs_mocked_token_xyz_123"
        assert len(mock_client.post_calls) == 1

        # Second call: served from in-memory cache
        token2 = run_sync(service.get_installation_access_token(inst_id, tenant))
        assert token2 == "ghs_mocked_token_xyz_123"
        assert len(mock_client.post_calls) == 1  # No additional HTTP request made!


def test_tenant_specific_token_isolation():
    """Verifies that tokens are strictly isolated per tenant and never shared across tenants."""
    with patch("app.config.settings.github_app_id", TEST_APP_ID), \
         patch("app.config.settings.github_app_private_key", TEST_PRIVATE_KEY_PEM), \
         patch("app.config.settings.github_app_private_key_path", ""):
        
        inst_id = 99999

        responses = [
            MockResponse(status_code=201, json_data={"token": "ghs_tenant_1_token", "expires_at": "2030-01-01T00:00:00Z"}),
            MockResponse(status_code=201, json_data={"token": "ghs_tenant_2_token", "expires_at": "2030-01-01T00:00:00Z"})
        ]

        mock_client = MockClient(post_resp=responses)
        service = GitHubAuthService(client=mock_client)

        t1 = run_sync(service.get_installation_access_token(inst_id, "tenant_alpha"))
        t2 = run_sync(service.get_installation_access_token(inst_id, "tenant_beta"))

        assert t1 == "ghs_tenant_1_token"
        assert t2 == "ghs_tenant_2_token"
        assert len(mock_client.post_calls) == 2  # Separately requested and partitioned


def test_token_expiry_triggers_refresh():
    """Verifies that an expired cached token triggers a fresh token exchange."""
    with patch("app.config.settings.github_app_id", TEST_APP_ID), \
         patch("app.config.settings.github_app_private_key", TEST_PRIVATE_KEY_PEM), \
         patch("app.config.settings.github_app_private_key_path", ""):
        
        inst_id = 55555
        tenant = "tenant_refresh"

        mock_fresh = MockResponse(
            status_code=201,
            json_data={
                "token": "ghs_fresh_refreshed_token",
                "expires_at": "2030-01-01T00:00:00Z"
            }
        )

        mock_client = MockClient(post_resp=mock_fresh)
        service = GitHubAuthService(client=mock_client)

        # Manually prime cache with an expired token
        service._token_cache[(tenant, inst_id, ())] = {
            "token": "ghs_expired_token",
            "expires_at": time.time() - 10  # Expired in past
        }

        token = run_sync(service.get_installation_access_token(inst_id, tenant))
        assert token == "ghs_fresh_refreshed_token"
        assert len(mock_client.post_calls) == 1


# --- 3. Webhook Signature & Idempotency Tests ---

def test_github_webhook_signature_verification():
    """Verifies HMAC-SHA256 signature verification over raw request body."""
    from app.api.v1.webhooks import verify_github_signature

    with patch("app.config.settings.github_webhook_secret", TEST_WEBHOOK_SECRET), \
         patch("app.config.settings.allow_unsigned_webhooks", False), \
         patch("app.config.settings.environment", "production"):
        
        raw_body = b'{"zen":"Design for failure.","hook_id":42}'
        
        # Valid signature
        expected_sig = "sha256=" + hmac.new(
            TEST_WEBHOOK_SECRET.encode("utf-8"),
            raw_body,
            hashlib.sha256
        ).hexdigest()

        assert verify_github_signature(raw_body, expected_sig) is True
        # Invalid signature
        assert verify_github_signature(raw_body, "sha256=invalid_hex_digest_12345") is False
        # Missing signature
        assert verify_github_signature(raw_body, None) is False


# --- 4. Cross-Tenant Installation & Repository Isolation Tests ---

def test_cross_tenant_installation_access_rejection():
    """Verifies that an installation belonging to Tenant A cannot be accessed by Tenant B."""
    service = GitHubService()

    foreign_inst = GitHubInstallation(
        id="gh_inst_owner",
        tenant_id="tenant_owner",
        installation_id=77777,
        account_login="owner-org",
        is_active=True
    )

    # 1st query (for tenant_attacker): returns None.
    # 2nd query (for foreign lookup): returns foreign_inst belonging to tenant_owner.
    session = MockSyncSession([None, foreign_inst])

    with pytest.raises(CrossTenantAccessError, match="does not belong to authorized tenant"):
        run_sync(service.verify_tenant_installation_access(session, "tenant_attacker", 77777))


# --- 5. Read-Only Repository Intelligence Tests ---

def test_get_file_content_decodes_base64():
    """Verifies that get_file_content safely decodes base64-encoded files in read-only mode."""
    auth_mock = MagicMock()
    async def _mock_token(*args, **kwargs):
        return "mock_token"
    auth_mock.get_installation_access_token = _mock_token

    mock_inst = GitHubInstallation(
        id="gh_inst_1",
        tenant_id="tenant_1",
        installation_id=12345,
        account_login="org",
        is_active=True
    )
    mock_repo = GitHubRepository(
        id="gh_repo_1",
        tenant_id="tenant_1",
        installation_id="gh_inst_1",
        github_repo_id=111,
        repo_name="salesforce-core",
        full_name="org/salesforce-core"
    )

    session = MockSyncSession([(mock_repo, mock_inst)])

    mock_resp = MockResponse(
        status_code=200,
        json_data={
            "type": "file",
            "path": "src/App.cls",
            "name": "App.cls",
            "sha": "abc123sha",
            "size": 32,
            "encoding": "base64",
            "content": "cHVibGljIGNsYXNzIEFwcCB7fQ==", # base64 of 'public class App {}'
            "html_url": "https://github.com/org/salesforce-core/blob/main/src/App.cls"
        }
    )

    mock_client = MockClient(get_resp=mock_resp)
    service = GitHubService(auth_service=auth_mock, client=mock_client)

    res = run_sync(service.get_file_content(
        session=session,
        tenant_id="tenant_1",
        owner="org",
        repo="salesforce-core",
        path="src/App.cls"
    ))
    assert res["type"] == "file"
    assert res["path"] == "src/App.cls"
    assert res["content"] == "public class App {}"


def test_list_pull_requests_read_only():
    """Verifies that list_pull_requests reads pull requests accurately."""
    auth_mock = MagicMock()
    async def _mock_token(*args, **kwargs):
        return "mock_token"
    auth_mock.get_installation_access_token = _mock_token

    mock_inst = GitHubInstallation(id="inst_1", tenant_id="tenant_1", installation_id=12345, account_login="org", is_active=True)
    mock_repo = GitHubRepository(id="repo_1", tenant_id="tenant_1", installation_id="inst_1", github_repo_id=111, repo_name="core", full_name="org/core")

    session = MockSyncSession([(mock_repo, mock_inst)])

    mock_resp = MockResponse(
        status_code=200,
        json_data=[
            {
                "number": 42,
                "title": "Fix user permission assignment bug",
                "state": "open",
                "user": {"login": "engineer-1"},
                "created_at": "2026-11-12T10:00:00Z",
                "updated_at": "2026-11-12T11:00:00Z",
                "html_url": "https://github.com/org/core/pull/42",
                "head": {"ref": "fix/permissions"},
                "base": {"ref": "main"}
            }
        ]
    )

    mock_client = MockClient(get_resp=mock_resp)
    service = GitHubService(auth_service=auth_mock, client=mock_client)

    prs = run_sync(service.list_pull_requests(session, "tenant_1", "org", "core"))
    assert len(prs) == 1
    assert prs[0]["number"] == 42
    assert prs[0]["title"] == "Fix user permission assignment bug"
    assert prs[0]["head_branch"] == "fix/permissions"
