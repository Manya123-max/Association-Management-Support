import os
import sys

backend_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

# Guarantee tests never read live .env credentials or hit production APIs.
os.environ["TESTING"] = "1"
os.environ["ENVIRONMENT"] = "development"
os.environ["ALLOW_MOCKS"] = "false"
os.environ["ALLOW_DEV_AUTH_FALLBACK"] = "false"
os.environ["ALLOW_UNSIGNED_WEBHOOKS"] = "false"

os.environ["JIRA_BASE_URL"] = "https://jira.test.invalid"
os.environ["JIRA_USER_EMAIL"] = "test-bot@example.invalid"
os.environ["JIRA_API_TOKEN"] = ""
os.environ["JIRA_PROJECT_KEY"] = "KAN"
os.environ["JIRA_PROJECT_KEYS"] = "KAN"
os.environ["JIRA_WEBHOOK_SECRET"] = "test_jira_webhook_secret_only_123456"

os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["SF_CLIENT_ID"] = ""
os.environ["SF_CLIENT_SECRET"] = ""
os.environ["SF_USERNAME"] = ""
os.environ["SF_PASSWORD"] = ""
os.environ["SF_SECURITY_TOKEN"] = ""
os.environ["SF_OAUTH_ENABLED"] = "false"
os.environ["SHARED_ACCOUNTS_DATABASE_URL"] = ""
os.environ["GITHUB_APP_ID"] = ""
os.environ["GITHUB_APP_PRIVATE_KEY"] = ""
os.environ["GITHUB_APP_PRIVATE_KEY_PATH"] = ""
os.environ["GITHUB_WEBHOOK_SECRET"] = ""
os.environ["JWT_SECRET"] = "test_only_jwt_secret_key_not_for_production_123456"
os.environ["CONNECTOR_ENCRYPTION_KEY"] = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
os.environ["EMAIL_ENABLED"] = "false"

# Allow caller/CI to supply a throwaway test DB/Redis; fall back to local test defaults.
os.environ.setdefault("POSTGRES_USER", "test_user")
os.environ.setdefault("POSTGRES_PASSWORD", "test_pass_only")
os.environ.setdefault("POSTGRES_DB", "test_db")
os.environ.setdefault("POSTGRES_HOST", "127.0.0.1")
os.environ.setdefault("POSTGRES_PORT", "15434")
os.environ.setdefault("REDIS_HOST", "127.0.0.1")
os.environ.setdefault("REDIS_PORT", "16379")
os.environ.setdefault("REDIS_PASSWORD", "test_redis_pass_only")

# Most tests replace sign-in, so they never say which company they are for. The server has no such
# default: work without a company is refused there (see test_company_isolation.py).
from app.core.tenant_context import DEFAULT_TENANT, use_process_default  # noqa: E402

use_process_default(DEFAULT_TENANT)
