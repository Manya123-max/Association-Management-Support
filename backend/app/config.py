import os
from typing import List
from pydantic_settings import BaseSettings
from pydantic import Field

class Settings(BaseSettings):
    jira_base_url: str = Field(default="https://your-company.atlassian.net", env="JIRA_BASE_URL")
    jira_user_email: str = Field(default="admin@your-company.com", env="JIRA_USER_EMAIL")
    jira_api_token: str = Field(default="", env="JIRA_API_TOKEN")
    jira_project_key: str = Field(default="JIRA", env="JIRA_PROJECT_KEY")
    jira_webhook_secret: str = Field(default="", env="JIRA_WEBHOOK_SECRET")
    jira_rovo_mcp_url: str = Field(default="https://mcp.atlassian.com/v1", env="JIRA_ROVO_MCP_URL")
    
    # Anthropic Claude SDK
    anthropic_api_key: str = Field(default="", env="ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-sonnet-4-5-20250929", env="ANTHROPIC_MODEL")

    # Salesforce Connection
    sf_username: str = Field(default="", env="SF_USERNAME")
    sf_password: str = Field(default="", env="SF_PASSWORD")
    sf_security_token: str = Field(default="", env="SF_SECURITY_TOKEN")
    sf_client_id: str = Field(default="", env="SF_CLIENT_ID")
    sf_client_secret: str = Field(default="", env="SF_CLIENT_SECRET")
    sf_domain: str = Field(default="login", env="SF_DOMAIN")

    backend_host: str = Field(default="0.0.0.0", env="BACKEND_HOST")
    backend_port: int = Field(default=8000, env="BACKEND_PORT")
    environment: str = Field(default="development", env="ENVIRONMENT")
    jwt_secret: str = Field(default="nexusops_secure_jwt_secret_key_2026", env="JWT_SECRET")
    allowed_origins: str = Field(default="http://localhost:3000,http://localhost:3001,http://localhost:5173", env="ALLOWED_ORIGINS")
    allow_mocks: bool = Field(default=False, env="ALLOW_MOCKS")
    allow_dev_auth_fallback: bool = Field(default=False, env="ALLOW_DEV_AUTH_FALLBACK")
    allow_unsigned_webhooks: bool = Field(default=False, env="ALLOW_UNSIGNED_WEBHOOKS")

    @property
    def allowed_origins_list(self) -> List[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def is_mock_allowed(self) -> bool:
        return str(self.environment).lower() == "development" and self.allow_mocks

    class Config:
        env_file = (os.path.join(os.path.dirname(__file__), "../.env"), ".env")
        env_file_encoding = "utf-8"
        extra = "ignore"

settings = Settings()
