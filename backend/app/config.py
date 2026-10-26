import os
from typing import List, Optional
from pydantic_settings import BaseSettings
from pydantic import Field

class Settings(BaseSettings):
    jira_base_url: str = Field(default="https://your-company.atlassian.net", env="JIRA_BASE_URL")
    jira_user_email: str = Field(default="admin@your-company.com", env="JIRA_USER_EMAIL")
    jira_api_token: str = Field(default="", env="JIRA_API_TOKEN")
    jira_project_key: str = Field(default="JIRA", env="JIRA_PROJECT_KEY")
    jira_webhook_secret: str = Field(default="", env="JIRA_WEBHOOK_SECRET")
    jira_rovo_mcp_url: str = Field(default="https://mcp.atlassian.com/v1", env="JIRA_ROVO_MCP_URL")
    
    # Anthropic Claude SDK & Unified Model Configuration
    anthropic_api_key: str = Field(default="", env="ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-sonnet-4-5-20250929", env="ANTHROPIC_MODEL")
    model_agent: str = Field(default="claude-sonnet-4-5-20250929", env="MODEL_AGENT")
    model_fast: str = Field(default="claude-haiku-4-5-20251001", env="MODEL_FAST")

    # Salesforce Connection
    sf_username: str = Field(default="", env="SF_USERNAME")
    sf_password: str = Field(default="", env="SF_PASSWORD")
    sf_security_token: str = Field(default="", env="SF_SECURITY_TOKEN")
    sf_client_id: str = Field(default="", env="SF_CLIENT_ID")
    sf_client_secret: str = Field(default="", env="SF_CLIENT_SECRET")
    sf_domain: str = Field(default="login", env="SF_DOMAIN")
    sf_reconcile_max_attempts: int = Field(default=3, env="SF_RECONCILE_MAX_ATTEMPTS")
    sf_reconcile_backoff_sec: float = Field(default=0.0, env="SF_RECONCILE_BACKOFF_SEC")

    # Database Configuration
    postgres_user: str = Field(default="cms_user", env="POSTGRES_USER")
    postgres_password: str = Field(default="cms_password", env="POSTGRES_PASSWORD")
    postgres_host: str = Field(default="localhost", env="POSTGRES_HOST")
    postgres_port: int = Field(default=5434, env="POSTGRES_PORT")
    postgres_db: str = Field(default="cms_db", env="POSTGRES_DB")
    database_url: Optional[str] = Field(default=None, env="DATABASE_URL")
    sync_database_url: Optional[str] = Field(default=None, env="SYNC_DATABASE_URL")
    dev_auto_create_tables: bool = Field(default=False, env="DEV_AUTO_CREATE_TABLES")

    # Redis Cache
    redis_host: str = Field(default="localhost", env="REDIS_HOST")
    redis_port: int = Field(default=6379, env="REDIS_PORT")
    redis_password: str = Field(default="", env="REDIS_PASSWORD")

    # Qdrant Vector DB
    qdrant_host: str = Field(default="localhost", env="QDRANT_HOST")
    qdrant_port: int = Field(default=6333, env="QDRANT_PORT")

    backend_host: str = Field(default="0.0.0.0", env="BACKEND_HOST")
    backend_port: int = Field(default=8000, env="BACKEND_PORT")
    environment: str = Field(default="development", env="ENVIRONMENT")
    debug: bool = Field(default=False, env="DEBUG")
    jwt_secret: str = Field(default="nexusops_secure_jwt_secret_key_2026_dev_only", env="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", env="JWT_ALGORITHM")
    jwt_issuer: Optional[str] = Field(default=None, env="JWT_ISSUER")
    jwt_audience: Optional[str] = Field(default=None, env="JWT_AUDIENCE")
    dev_auth_bypass: bool = Field(default=False, env="DEV_AUTH_BYPASS")
    dev_user_role: str = Field(default="viewer", env="DEV_USER_ROLE")
    dev_user_id: str = Field(default="usr_dev_01", env="DEV_USER_ID")
    allowed_origins: str = Field(default="http://localhost:3000,http://localhost:3001,http://localhost:5173", env="ALLOWED_ORIGINS")
    allow_mocks: bool = Field(default=False, env="ALLOW_MOCKS")
    allow_dev_auth_fallback: bool = Field(default=False, env="ALLOW_DEV_AUTH_FALLBACK")
    allow_unsigned_webhooks: bool = Field(default=False, env="ALLOW_UNSIGNED_WEBHOOKS")
    allow_in_memory_approvals: bool = Field(default=False, env="ALLOW_IN_MEMORY_APPROVALS")
    cycle_planning_workbook_path: Optional[str] = Field(default=None, env="CYCLE_PLANNING_WORKBOOK_PATH")
    autonomous_scheduler_enabled: bool = Field(default=True, env="AUTONOMOUS_SCHEDULER_ENABLED")
    staging_env_file: Optional[str] = Field(default=None, env="STAGING_ENV_FILE")

    def validate_secrets(self) -> None:
        """
        Authoritative security-configuration validation path.
        Fails application startup when the environment contains an unsafe combination of settings.
        Validates environment, debug mode, auth bypass, JWT secrets/algorithms, and DB credentials.
        """
        known_insecure_defaults = {
            "nexusops_secure_jwt_secret_key_2026",
            "nexusops_secure_jwt_secret_key_2026_dev_only",
            "nexusops_jira_webhook_secret_2026",
            "cms_webhook_secret_secure_2026",
            "cms_password",
            "cms_postgres_password_secure_2026",
            "cms_staging_postgres_password_2026",
            "your_secure_staging_postgres_password_here",
            "cms_redis_password",
            "cms_redis_password_secure_2026",
            "cms_staging_redis_password_2026",
            "your_secure_staging_redis_password_here",
            "your_redis_password_here",
            "secret",
            "changeme",
            "password",
            "12345678",
            "your_jwt_secret_key_change_in_production",
            "your_postgres_password_here",
            "your_jira_webhook_hmac_secret_here"
        }

        allowed_jwt_algorithms = {"HS256", "HS384", "HS512", "RS256"}
        env_lower = str(self.environment).strip().lower()

        if env_lower in ("production", "staging"):
            # 1. Debug mode prohibited
            if getattr(self, "debug", False):
                raise ValueError("SECURITY BLOCKER: DEBUG mode must be disabled in production and staging environments.")

            # 2. Development auth bypass categorically prohibited
            if self.dev_auth_bypass:
                raise ValueError("SECURITY BLOCKER: DEV_AUTH_BYPASS cannot be enabled in production or staging environments.")

            if self.allow_dev_auth_fallback:
                raise ValueError("SECURITY BLOCKER: ALLOW_DEV_AUTH_FALLBACK cannot be enabled in production or staging environments.")

            # 3. Memory approval store categorically prohibited
            if self.allow_in_memory_approvals:
                raise ValueError("SECURITY BLOCKER: In-memory approvals (ALLOW_IN_MEMORY_APPROVALS) are strictly forbidden in production or staging environments.")

            # 4. Unsigned webhooks categorically prohibited
            if self.allow_unsigned_webhooks:
                raise ValueError("SECURITY BLOCKER: ALLOW_UNSIGNED_WEBHOOKS cannot be enabled in production or staging environments.")

            # 5. Autonomous scheduler gating in staging
            if env_lower == "staging" and getattr(self, "autonomous_scheduler_enabled", True) is not False:
                raise ValueError("SECURITY BLOCKER: Staging cannot start with AUTONOMOUS_SCHEDULER_ENABLED=True. Autonomous background scheduling must be explicitly False in staging to prevent automatic background writes.")

            # 6. JWT Secret validation
            if not self.jwt_secret or self.jwt_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JWT_SECRET must be set to a custom secure secret in production. Known insecure defaults rejected.")
            if len(self.jwt_secret) < 32:
                raise ValueError("SECURITY BLOCKER: JWT_SECRET must be at least 32 characters (256 bits) long for production integrity.")

            # 6. JWT Algorithm validation
            if not self.jwt_algorithm or self.jwt_algorithm not in allowed_jwt_algorithms:
                raise ValueError(f"SECURITY BLOCKER: JWT_ALGORITHM must be one of {allowed_jwt_algorithms}. Untrusted or missing algorithm rejected.")

            # 7. Jira Webhook Secret validation
            if not self.jira_webhook_secret or self.jira_webhook_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JIRA_WEBHOOK_SECRET must be configured with a non-default secret in production.")

            # 8. Database credential validation
            if not self.postgres_password or self.postgres_password in known_insecure_defaults or "your_" in self.postgres_password:
                raise ValueError("SECURITY BLOCKER: POSTGRES_PASSWORD must not be empty, placeholder, or use known default credentials in production/staging.")
            if self.database_url:
                for insecure_pw in ["cms_password", "cms_postgres_password_secure_2026", "cms_staging_postgres_password_2026", "your_postgres_password_here", "your_secure_staging_postgres_password_here"]:
                    if f":{insecure_pw}@" in self.database_url:
                        raise ValueError("SECURITY BLOCKER: DATABASE_URL must not contain known default database passwords in production/staging.")

            # 9. Redis credential validation
            if env_lower == "staging" or (self.redis_host and self.redis_host not in ("localhost", "127.0.0.1")):
                if not self.redis_password or self.redis_password in known_insecure_defaults or "your_" in self.redis_password:
                    raise ValueError("SECURITY BLOCKER: REDIS_PASSWORD must not be empty, placeholder, or use known default credentials when staging requires Redis authentication.")
            elif self.redis_password and (self.redis_password in known_insecure_defaults or "your_" in self.redis_password):
                raise ValueError("SECURITY BLOCKER: REDIS_PASSWORD must not use known default credentials or placeholder values.")

            # 10. Staging environment file validation
            if self.staging_env_file:
                sef = str(self.staging_env_file).strip().lower()
                if "example" in sef or sef.endswith(".example") or "sample" in sef or "template" in sef:
                    raise ValueError(f"SECURITY BLOCKER: STAGING_ENV_FILE points to an example template ('{self.staging_env_file}') at runtime. Staging runtime requires a real .env.staging file.")

    @property
    def async_db_url(self) -> str:
        if self.database_url and str(self.database_url).strip():
            url = str(self.database_url).strip()
            if "@cms-db:5432" in url and not os.path.exists("/.dockerenv"):
                url = url.replace("@cms-db:5432", f"@{self.postgres_host}:{self.postgres_port}")
            return url
        from sqlalchemy.engine import URL
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db
        ).render_as_string(hide_password=False)

    @property
    def sync_db_url(self) -> str:
        if self.sync_database_url and str(self.sync_database_url).strip():
            url = str(self.sync_database_url).strip()
            if "@cms-db:5432" in url and not os.path.exists("/.dockerenv"):
                url = url.replace("@cms-db:5432", f"@{self.postgres_host}:{self.postgres_port}")
            return url
        if self.database_url and str(self.database_url).strip():
            url = str(self.database_url).strip().replace("postgresql+asyncpg://", "postgresql+psycopg2://")
            if "@cms-db:5432" in url and not os.path.exists("/.dockerenv"):
                url = url.replace("@cms-db:5432", f"@{self.postgres_host}:{self.postgres_port}")
            return url
        from sqlalchemy.engine import URL
        return URL.create(
            drivername="postgresql+psycopg2",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db
        ).render_as_string(hide_password=False)

    @property
    def allowed_origins_list(self) -> List[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_mock_allowed(self) -> bool:
        return str(self.environment).lower() == "development" and self.allow_mocks

    model_config = {
        "env_file": (os.path.join(os.path.dirname(__file__), "../.env"), ".env"),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
        "protected_namespaces": ("settings_",)
    }

settings = Settings()
settings.validate_secrets()
