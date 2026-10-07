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
    jwt_secret: str = Field(default="nexusops_secure_jwt_secret_key_2026", env="JWT_SECRET")
    dev_auth_bypass: bool = Field(default=False, env="DEV_AUTH_BYPASS")
    dev_user_role: str = Field(default="viewer", env="DEV_USER_ROLE")
    dev_user_id: str = Field(default="usr_dev_01", env="DEV_USER_ID")
    allowed_origins: str = Field(default="http://localhost:3000,http://localhost:3001,http://localhost:5173", env="ALLOWED_ORIGINS")
    allow_mocks: bool = Field(default=False, env="ALLOW_MOCKS")
    allow_dev_auth_fallback: bool = Field(default=False, env="ALLOW_DEV_AUTH_FALLBACK")
    allow_unsigned_webhooks: bool = Field(default=False, env="ALLOW_UNSIGNED_WEBHOOKS")

    def validate_secrets(self) -> None:
        """
        Validates mandatory security secrets at application startup.
        Fails startup if mandatory secrets are missing or equal known default insecure values in production.
        """
        known_insecure_defaults = [
            "nexusops_secure_jwt_secret_key_2026",
            "nexusops_jira_webhook_secret_2026",
            "cms_password",
            "cms_redis_password"
        ]

        if str(self.environment).lower() == "production":
            if not self.jwt_secret or self.jwt_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JWT_SECRET must be set to a custom secure secret in production.")
            if not self.jira_webhook_secret or self.jira_webhook_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JIRA_WEBHOOK_SECRET must be configured in production.")

    @property
    def async_db_url(self) -> str:
        if self.database_url:
            url = self.database_url
            if "@cms-db:5432" in url and not os.path.exists("/.dockerenv"):
                url = url.replace("@cms-db:5432", f"@{self.postgres_host}:{self.postgres_port}")
            return url
        return f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"

    @property
    def sync_db_url(self) -> str:
        if self.sync_database_url:
            url = self.sync_database_url
            if "@cms-db:5432" in url and not os.path.exists("/.dockerenv"):
                url = url.replace("@cms-db:5432", f"@{self.postgres_host}:{self.postgres_port}")
            return url
        if self.database_url:
            url = self.database_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
            if "@cms-db:5432" in url and not os.path.exists("/.dockerenv"):
                url = url.replace("@cms-db:5432", f"@{self.postgres_host}:{self.postgres_port}")
            return url
        return f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"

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
