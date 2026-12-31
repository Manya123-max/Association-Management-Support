import os
import sys
from urllib.parse import urlsplit
from typing import List, Optional
from pydantic_settings import BaseSettings
from pydantic import Field

_IS_TEST_ENV = (
    "pytest" in sys.modules
    or os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes")
)

class Settings(BaseSettings):
    # Optional vector retrieval flag (disabled when Qdrant container is absent)
    qdrant_enabled: bool = Field(default=False, env="QDRANT_ENABLED")

    jira_base_url: str = Field(default="https://your-company.atlassian.net", env="JIRA_BASE_URL")
    jira_user_email: str = Field(default="admin@your-company.com", env="JIRA_USER_EMAIL")
    jira_api_token: str = Field(default="", env="JIRA_API_TOKEN")
    # The single project new issues are created in.
    jira_project_key: str = Field(default="JIRA", env="JIRA_PROJECT_KEY")
    # The projects the ticket queue searches. Comma separated; falls back to JIRA_PROJECT_KEY.
    jira_project_keys: str = Field(default="", env="JIRA_PROJECT_KEYS")
    jira_webhook_secret: str = Field(default="", env="JIRA_WEBHOOK_SECRET")
    jira_rovo_mcp_url: str = Field(default="https://mcp.atlassian.com/v1", env="JIRA_ROVO_MCP_URL")

    # Anthropic Claude SDK & Unified Model Configuration
    anthropic_api_key: str = Field(default="", env="ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-sonnet-5-5", env="ANTHROPIC_MODEL")
    model_agent: str = Field(default="claude-sonnet-5-5", env="MODEL_AGENT")
    model_fast: str = Field(default="claude-haiku-5-5", env="MODEL_FAST")

    # LLM resilience (retry / fallback model / circuit breaker). All values are tunable per environment.
    llm_max_retries: int = Field(default=2, env="LLM_MAX_RETRIES")
    llm_retry_base_delay_seconds: float = Field(default=1.0, env="LLM_RETRY_BASE_DELAY_SECONDS")
    llm_request_timeout_seconds: float = Field(default=25.0, env="LLM_REQUEST_TIMEOUT_SECONDS")
    llm_circuit_failure_threshold: int = Field(default=5, env="LLM_CIRCUIT_FAILURE_THRESHOLD")
    llm_circuit_cooldown_seconds: float = Field(default=60.0, env="LLM_CIRCUIT_COOLDOWN_SECONDS")
    llm_fallback_model: str = Field(default="", env="LLM_FALLBACK_MODEL")  # empty -> use MODEL_FAST

    # Guide verifier: checks a generated guide against the ticket (fail-open, bounded cost)
    guide_verifier_enabled: bool = Field(default=True, env="GUIDE_VERIFIER_ENABLED")
    guide_verifier_max_retries: int = Field(default=1, env="GUIDE_VERIFIER_MAX_RETRIES")
    guide_unverified_cache_seconds: int = Field(default=300, env="GUIDE_UNVERIFIED_CACHE_SECONDS")

    # Below this extraction confidence (or if the model lists ambiguities) the agent asks the requester instead of acting
    access_min_confidence: float = Field(default=0.6, env="ACCESS_MIN_CONFIDENCE")

    # Human approval routing (approvers are resolved from the connected org/Jira, never hardcoded)
    approval_request_expiry_hours: int = Field(default=48, env="APPROVAL_REQUEST_EXPIRY_HOURS")
    approval_console_base_url: str = Field(default="", env="APPROVAL_CONSOLE_BASE_URL")
    approver_directory_timeout_seconds: float = Field(default=20.0, env="APPROVER_DIRECTORY_TIMEOUT_SECONDS")

    # Outgoing email (approval requests and their outcomes)
    email_enabled: bool = Field(default=False, env="EMAIL_ENABLED")
    smtp_host: str = Field(default="", env="SMTP_HOST")
    smtp_port: int = Field(default=587, env="SMTP_PORT")
    smtp_username: str = Field(default="", env="SMTP_USERNAME")
    smtp_password: str = Field(default="", env="SMTP_PASSWORD")
    smtp_use_starttls: bool = Field(default=True, env="SMTP_USE_STARTTLS")
    smtp_use_ssl: bool = Field(default=False, env="SMTP_USE_SSL")
    smtp_timeout_seconds: float = Field(default=20.0, env="SMTP_TIMEOUT_SECONDS")
    smtp_from_email: str = Field(default="", env="SMTP_FROM_EMAIL")
    smtp_from_name: str = Field(default="ResolveNow AI", env="SMTP_FROM_NAME")
    email_worker_interval_seconds: float = Field(default=20.0, env="EMAIL_WORKER_INTERVAL_SECONDS")
    email_max_attempts: int = Field(default=5, env="EMAIL_MAX_ATTEMPTS")
    email_batch_size: int = Field(default=20, env="EMAIL_BATCH_SIZE")
    # How long an emailed approval link stays usable. Capped by the request's own expiry.
    approval_link_ttl_hours: int = Field(default=48, env="APPROVAL_LINK_TTL_HOURS")

    # Console sign-in
    auth_access_token_minutes: int = Field(default=480, env="AUTH_ACCESS_TOKEN_MINUTES")
    auth_cookie_name: str = Field(default="nexus_session", env="AUTH_COOKIE_NAME")
    auth_cookie_secure: Optional[bool] = Field(default=None, env="AUTH_COOKIE_SECURE")
    auth_allow_self_signup: bool = Field(default=False, env="AUTH_ALLOW_SELF_SIGNUP")
    auth_allowed_email_domains: str = Field(default="", env="AUTH_ALLOWED_EMAIL_DOMAINS")
    auth_min_password_length: int = Field(default=12, env="AUTH_MIN_PASSWORD_LENGTH")
    auth_max_login_attempts: int = Field(default=8, env="AUTH_MAX_LOGIN_ATTEMPTS")
    auth_login_lockout_seconds: int = Field(default=300, env="AUTH_LOGIN_LOCKOUT_SECONDS")

    # Lets several separate installations use the same accounts. Blank keeps accounts on this one only.
    shared_accounts_database_url: str = Field(default="", env="SHARED_ACCOUNTS_DATABASE_URL")

    # Sign in with Salesforce (OAuth 2.0 authorization code + PKCE)
    sf_oauth_enabled: bool = Field(default=False, env="SF_OAUTH_ENABLED")
    sf_oauth_client_id: str = Field(default="", env="SF_OAUTH_CLIENT_ID")
    sf_oauth_client_secret: str = Field(default="", env="SF_OAUTH_CLIENT_SECRET")
    sf_oauth_redirect_uri: str = Field(default="", env="SF_OAUTH_REDIRECT_URI")
    sf_oauth_login_url: str = Field(default="https://login.salesforce.com", env="SF_OAUTH_LOGIN_URL")

    # Salesforce Connection
    sf_username: str = Field(default="", env="SF_USERNAME")
    sf_password: str = Field(default="", env="SF_PASSWORD")
    sf_security_token: str = Field(default="", env="SF_SECURITY_TOKEN")
    sf_client_id: str = Field(default="", env="SF_CLIENT_ID")
    sf_client_secret: str = Field(default="", env="SF_CLIENT_SECRET")
    sf_domain: str = Field(default="login", env="SF_DOMAIN")
    sf_expected_org_id: str = Field(default="", env="SF_EXPECTED_ORG_ID")

    # Federated In-Situ Zero-Copy MCP Integration
    confluence_base_url: str = Field(default="", env="CONFLUENCE_BASE_URL")
    confluence_user_email: str = Field(default="", env="CONFLUENCE_USER_EMAIL")
    confluence_api_token: str = Field(default="", env="CONFLUENCE_API_TOKEN")
    sharepoint_tenant_id: str = Field(default="", env="SHAREPOINT_TENANT_ID")
    sharepoint_client_id: str = Field(default="", env="SHAREPOINT_CLIENT_ID")
    sharepoint_client_secret: str = Field(default="", env="SHAREPOINT_CLIENT_SECRET")
    sharepoint_site_id: str = Field(default="", env="SHAREPOINT_SITE_ID")
    github_token: str = Field(default="", env="GITHUB_TOKEN")
    github_app_id: str = Field(default="", env="GITHUB_APP_ID")
    github_app_slug: str = Field(default="ams-code-engineering", env="GITHUB_APP_SLUG")
    github_app_private_key: str = Field(default="", env="GITHUB_APP_PRIVATE_KEY")
    github_app_private_key_path: str = Field(default="", env="GITHUB_APP_PRIVATE_KEY_PATH")
    github_webhook_secret: str = Field(default="", env="GITHUB_WEBHOOK_SECRET")
    # The GitHub App's own sign-in, used to check who owns an installation before linking it.
    github_client_id: str = Field(default="", env="GITHUB_CLIENT_ID")
    github_client_secret: str = Field(default="", env="GITHUB_CLIENT_SECRET")
    github_redirect_uri: str = Field(default="", env="GITHUB_REDIRECT_URI")
    ams_public_url: str = Field(default="http://localhost:3001", env="AMS_PUBLIC_URL")
    connector_encryption_key: str = Field(default="", env="CONNECTOR_ENCRYPTION_KEY")
    sf_redirect_uri: str = Field(default="", env="SF_REDIRECT_URI")
    atlassian_client_id: str = Field(default="", env="ATLASSIAN_CLIENT_ID")
    atlassian_client_secret: str = Field(default="", env="ATLASSIAN_CLIENT_SECRET")
    jira_redirect_uri: str = Field(default="", env="JIRA_REDIRECT_URI")
    gitlab_token: str = Field(default="", env="GITLAB_TOKEN")
    git_repo_path: str = Field(default="", env="GIT_REPO_PATH")

    # Apex Code Intelligence Foundation (Phase 1)
    apex_code_intelligence_enabled: bool = Field(default=False, env="APEX_CODE_INTELLIGENCE_ENABLED")
    apex_max_retrieved_files: int = Field(default=10, env="APEX_MAX_RETRIEVED_FILES")
    apex_max_file_size_bytes: int = Field(default=150000, env="APEX_MAX_FILE_SIZE_BYTES")
    apex_max_total_source_bytes: int = Field(default=500000, env="APEX_MAX_TOTAL_SOURCE_BYTES")
    apex_investigation_timeout_seconds: float = Field(default=25.0, env="APEX_INVESTIGATION_TIMEOUT_SECONDS")

    # Apex Diagnosis Engine (Phase 2)
    apex_diagnosis_enabled: bool = Field(default=False, env="APEX_DIAGNOSIS_ENABLED")

    # Salesforce Runtime Intelligence & Debug Log Verification (Phase 3)
    salesforce_runtime_intelligence_enabled: bool = Field(default=False, env="SALESFORCE_RUNTIME_INTELLIGENCE_ENABLED")
    salesforce_debug_log_retrieval_enabled: bool = Field(default=False, env="SALESFORCE_DEBUG_LOG_RETRIEVAL_ENABLED")
    salesforce_max_logs_per_investigation: int = Field(default=5, env="SALESFORCE_MAX_LOGS_PER_INVESTIGATION")
    salesforce_max_log_size_bytes: int = Field(default=1000000, env="SALESFORCE_MAX_LOG_SIZE_BYTES")
    salesforce_runtime_analysis_timeout_seconds: float = Field(default=30.0, env="SALESFORCE_RUNTIME_ANALYSIS_TIMEOUT_SECONDS")
    salesforce_runtime_max_events: int = Field(default=10000, env="SALESFORCE_RUNTIME_MAX_EVENTS")
    salesforce_runtime_evidence_retention_hours: int = Field(default=24, env="SALESFORCE_RUNTIME_EVIDENCE_RETENTION_HOURS")

    # AI Code Change Planning & Engineering Blueprint (Phase 4B)
    ai_engineering_planner_enabled: bool = Field(default=False, env="AI_ENGINEERING_PLANNER_ENABLED")
    ai_engineering_planner_model: str = Field(default="claude-sonnet-5-5", env="AI_ENGINEERING_PLANNER_MODEL")
    ai_engineering_planner_max_context_bytes: int = Field(default=350000, env="AI_ENGINEERING_PLANNER_MAX_CONTEXT_BYTES")
    ai_engineering_planner_max_retries: int = Field(default=2, env="AI_ENGINEERING_PLANNER_MAX_RETRIES")

    # Controlled AI Code Implementation & Sandbox Execution (Phase 4C / Phase 5)
    ai_code_implementation_enabled: bool = Field(default=False, env="AI_CODE_IMPLEMENTATION_ENABLED")
    engineering_implementation_enabled: bool = Field(default=False, env="ENGINEERING_IMPLEMENTATION_ENABLED")
    sandbox_execution_enabled: bool = Field(default=False, env="SANDBOX_EXECUTION_ENABLED")
    sandbox_runner_mode: str = Field(default="disabled", env="SANDBOX_RUNNER_MODE")
    sandbox_runner_image: str = Field(default="python:3.11-slim", env="SANDBOX_RUNNER_IMAGE")
    implementation_max_steps: int = Field(default=15, env="IMPLEMENTATION_MAX_STEPS")
    implementation_max_file_changes: int = Field(default=10, env="IMPLEMENTATION_MAX_FILE_CHANGES")
    implementation_max_diff_bytes: int = Field(default=100000, env="IMPLEMENTATION_MAX_DIFF_BYTES")
    implementation_timeout_seconds: float = Field(default=180.0, env="IMPLEMENTATION_TIMEOUT_SECONDS")
    implementation_max_correction_retries: int = Field(default=2, env="IMPLEMENTATION_MAX_CORRECTION_RETRIES")

    backend_host: str = Field(default="127.0.0.1", env="BACKEND_HOST")
    backend_port: int = Field(default=8000, env="BACKEND_PORT")
    environment: str = Field(default="development", env="ENVIRONMENT")
    jwt_secret: str = Field(default="", env="JWT_SECRET")
    allowed_origins: str = Field(default="http://localhost:3000,http://localhost:3001,http://localhost:5173", env="ALLOWED_ORIGINS")
    allow_mocks: bool = Field(default=False, env="ALLOW_MOCKS")
    allow_dev_auth_fallback: bool = Field(default=False, env="ALLOW_DEV_AUTH_FALLBACK")
    allow_unsigned_webhooks: bool = Field(default=False, env="ALLOW_UNSIGNED_WEBHOOKS")
    trusted_proxy_cidrs: str = Field(
        default="127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16",
        env="TRUSTED_PROXY_CIDRS",
    )

    # Postgres & Redis Configuration
    postgres_password: str = Field(default="", env="POSTGRES_PASSWORD")
    database_url: str = Field(default="", env="DATABASE_URL")
    sync_database_url: str = Field(default="", env="SYNC_DATABASE_URL")
    redis_host: str = Field(default="localhost", env="REDIS_HOST")
    redis_port: int = Field(default=6379, env="REDIS_PORT")
    redis_password: str = Field(default="", env="REDIS_PASSWORD")
    redis_url: str = Field(default="", env="REDIS_URL")
    redis_ssl: bool = Field(default=False, env="REDIS_SSL")
    redis_ssl_ca_certs: Optional[str] = Field(default=None, env="REDIS_SSL_CA_CERTS")
    redis_ssl_cert_reqs: str = Field(default="required", env="REDIS_SSL_CERT_REQS")
    disable_embedded_workers: bool = Field(default=False, env="DISABLE_EMBEDDED_WORKERS")
    log_format: str = Field(default="text", env="LOG_FORMAT")
    alert_webhook_url: str = Field(default="", env="ALERT_WEBHOOK_URL")
    alert_email: str = Field(default="", env="ALERT_EMAIL")

    def validate_secrets(self) -> None:
        """
        Validates mandatory security secrets at application startup.
        Rejects known default secrets in every environment and requires strong
        custom secrets outside local development.
        """
        known_insecure_defaults = {
            "nexusops_secure_jwt_secret_key_2026",
            "nexusops_jira_webhook_secret_2026",
            "cms_password",
            "cms_redis_password",
            "cms_webhook_secret_secure_2026",
            "cms_postgres_password_secure_2026",
            "cms_redis_password_secure_2026",
            "ams_github_webhook_secret_2026",
            "your_jwt_secret_key_change_in_production",
            "your_jwt_signing_secret_min_32_chars",
            "your_jira_webhook_hmac_secret_here",
            "your_postgres_password_here",
            "your_redis_password_here",
        }

        def _url_password(raw_url: str) -> str:
            try:
                return urlsplit(raw_url or "").password or ""
            except Exception:
                return ""

        # Reject known insecure defaults in EVERY environment (including development)
        if self.jwt_secret in known_insecure_defaults:
            raise ValueError("SECURITY BLOCKER: JWT_SECRET uses a known insecure default value.")
        if self.jira_webhook_secret in known_insecure_defaults:
            raise ValueError("SECURITY BLOCKER: JIRA_WEBHOOK_SECRET uses a known insecure default value.")
        if self.github_webhook_secret in known_insecure_defaults:
            raise ValueError("SECURITY BLOCKER: GITHUB_WEBHOOK_SECRET uses a known insecure default value.")

        for candidate in (
            self.postgres_password,
            _url_password(self.database_url),
            _url_password(self.sync_database_url),
            _url_password(self.shared_accounts_database_url),
        ):
            if candidate and candidate in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: POSTGRES_PASSWORD / DATABASE_URL uses a known insecure default value.")

        for candidate in (self.redis_password, _url_password(self.redis_url)):
            if candidate and candidate in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: REDIS_PASSWORD / REDIS_URL uses a known insecure default value.")

        if self.allow_dev_auth_fallback:
            pub_host = (urlsplit(self.ams_public_url or "").hostname or "").lower()
            if str(self.environment).lower() != "development" or (
                pub_host and pub_host not in {"localhost", "127.0.0.1", "::1"}
            ):
                raise ValueError(
                    "SECURITY BLOCKER: ALLOW_DEV_AUTH_FALLBACK must be false outside local localhost development."
                )

        # Every environment except local development is treated as production-like.
        if str(self.environment).lower() != "development":
            if not self.jwt_secret or len(self.jwt_secret) < 32 or self.jwt_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JWT_SECRET must be a custom secret of at least 32 characters outside development.")
            if not self.jira_webhook_secret or self.jira_webhook_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JIRA_WEBHOOK_SECRET must be configured outside development.")
            if not (self.connector_encryption_key or "").strip():
                raise ValueError("SECURITY BLOCKER: CONNECTOR_ENCRYPTION_KEY must be configured outside development.")
            if self.allow_dev_auth_fallback or self.allow_unsigned_webhooks or self.allow_mocks:
                raise ValueError("SECURITY BLOCKER: ALLOW_DEV_AUTH_FALLBACK / ALLOW_UNSIGNED_WEBHOOKS / ALLOW_MOCKS must be false outside development.")

    @property
    def email_ready(self) -> bool:
        """Email can only be sent once a server and a sender address are configured."""
        return bool(self.email_enabled and self.smtp_host and self.smtp_from_email)

    @property
    def jira_project_keys_list(self) -> List[str]:
        """Every project the queue should search."""
        raw = self.jira_project_keys or self.jira_project_key or ""
        return [k.strip().upper() for k in raw.split(",") if k.strip()]

    @property
    def jira_default_project_key(self) -> str:
        """
        The one project new issues go into. JIRA_PROJECT_KEY used to hold a comma separated list,
        so take the first entry rather than a string Jira would reject.
        """
        keys = [k.strip().upper() for k in (self.jira_project_key or "").split(",") if k.strip()]
        if keys:
            return keys[0]
        searched = self.jira_project_keys_list
        return searched[0] if searched else ""

    @property
    def cookie_is_secure(self) -> bool:
        """HTTPS-only cookies everywhere except local development, where there is no TLS."""
        if self.auth_cookie_secure is not None:
            return bool(self.auth_cookie_secure)
        return str(self.environment).lower() != "development"

    @property
    def allowed_email_domains_list(self) -> List[str]:
        return [d.strip().lower().lstrip("@") for d in self.auth_allowed_email_domains.split(",") if d.strip()]

    @property
    def salesforce_oauth_client_id(self) -> str:
        return self.sf_oauth_client_id or self.sf_client_id

    @property
    def salesforce_oauth_client_secret(self) -> str:
        return self.sf_oauth_client_secret or self.sf_client_secret

    @property
    def resolved_sf_oauth_redirect_uri(self) -> str:
        configured = (self.sf_oauth_redirect_uri or "").strip()
        if configured:
            return configured
        return f"{self.ams_public_url.rstrip('/')}/api/v1/auth/salesforce/callback"

    @property
    def resolved_sf_redirect_uri(self) -> str:
        configured = (self.sf_redirect_uri or "").strip()
        if configured:
            return configured
        return f"{self.ams_public_url.rstrip('/')}/api/v1/connectors/salesforce/callback"

    @property
    def resolved_jira_redirect_uri(self) -> str:
        configured = (self.jira_redirect_uri or "").strip()
        if configured:
            return configured
        return f"{self.ams_public_url.rstrip('/')}/api/v1/connectors/jira/callback"

    @property
    def resolved_github_redirect_uri(self) -> str:
        configured = (self.github_redirect_uri or "").strip()
        if configured:
            return configured
        return f"{self.ams_public_url.rstrip('/')}/api/v1/github/link/callback"

    @property
    def github_user_auth_ready(self) -> bool:
        return bool(self.github_client_id.strip() and self.github_client_secret.strip())

    @property
    def salesforce_oauth_ready(self) -> bool:
        return bool(self.sf_oauth_enabled and self.salesforce_oauth_client_id and self.resolved_sf_oauth_redirect_uri)

    @property
    def allowed_origins_list(self) -> List[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_mock_allowed(self) -> bool:
        return str(self.environment).lower() == "development" and self.allow_mocks

    def model_for_step(self, step: str) -> str:
        """
        Picks the configured model per execution step (fast model for classification/extraction,
        standard agent model for execution/planning).
        """
        s = str(step).lower()
        if s in ["classify", "classification", "extract", "extraction", "map_headers", "fast"]:
            return self.model_fast or self.anthropic_model
        return self.model_agent or self.anthropic_model

    model_config = {
        "env_file": None if _IS_TEST_ENV else (
            os.path.join(os.path.dirname(__file__), "../../.env"),
            os.path.join(os.path.dirname(__file__), "../.env"),
            ".env",
        ),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
        "protected_namespaces": ("settings_",)
    }

settings = Settings()
settings.validate_secrets()
