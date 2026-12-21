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
    
    # Anthropic Claude SDK & Unified Model Configuration
    anthropic_api_key: str = Field(default="", env="ANTHROPIC_API_KEY")
    anthropic_model: str = Field(default="claude-sonnet-5-5", env="ANTHROPIC_MODEL")
    model_agent: str = Field(default="claude-sonnet-5-5", env="MODEL_AGENT")
    model_fast: str = Field(default="claude-haiku-5-5", env="MODEL_FAST")

    # Salesforce Connection
    sf_username: str = Field(default="", env="SF_USERNAME")
    sf_password: str = Field(default="", env="SF_PASSWORD")
    sf_security_token: str = Field(default="", env="SF_SECURITY_TOKEN")
    sf_client_id: str = Field(default="", env="SF_CLIENT_ID")
    sf_client_secret: str = Field(default="", env="SF_CLIENT_SECRET")
    sf_domain: str = Field(default="login", env="SF_DOMAIN")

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

    # Controlled AI Code Implementation (Phase 4C)
    ai_code_implementation_enabled: bool = Field(default=False, env="AI_CODE_IMPLEMENTATION_ENABLED")
    engineering_implementation_enabled: bool = Field(default=False, env="ENGINEERING_IMPLEMENTATION_ENABLED")
    implementation_max_steps: int = Field(default=15, env="IMPLEMENTATION_MAX_STEPS")
    implementation_max_file_changes: int = Field(default=10, env="IMPLEMENTATION_MAX_FILE_CHANGES")
    implementation_max_diff_bytes: int = Field(default=100000, env="IMPLEMENTATION_MAX_DIFF_BYTES")
    implementation_timeout_seconds: float = Field(default=180.0, env="IMPLEMENTATION_TIMEOUT_SECONDS")
    implementation_max_correction_retries: int = Field(default=2, env="IMPLEMENTATION_MAX_CORRECTION_RETRIES")

    backend_host: str = Field(default="0.0.0.0", env="BACKEND_HOST")
    backend_port: int = Field(default=8000, env="BACKEND_PORT")
    environment: str = Field(default="development", env="ENVIRONMENT")
    jwt_secret: str = Field(default="", env="JWT_SECRET")
    allowed_origins: str = Field(default="http://localhost:3000,http://localhost:3001,http://localhost:5173", env="ALLOWED_ORIGINS")
    allow_mocks: bool = Field(default=False, env="ALLOW_MOCKS")
    allow_dev_auth_fallback: bool = Field(default=False, env="ALLOW_DEV_AUTH_FALLBACK")
    allow_unsigned_webhooks: bool = Field(default=False, env="ALLOW_UNSIGNED_WEBHOOKS")

    # Redis Configuration
    redis_host: str = Field(default="localhost", env="REDIS_HOST")
    redis_port: int = Field(default=6379, env="REDIS_PORT")
    redis_password: str = Field(default="", env="REDIS_PASSWORD")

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

        known_insecure_defaults += [
            "cms_webhook_secret_secure_2026", "cms_postgres_password_secure_2026",
            "cms_redis_password_secure_2026", "your_jwt_secret_key_change_in_production",
            "your_jwt_signing_secret_min_32_chars",
        ]
        # Every environment except local development is treated as production-like.
        if str(self.environment).lower() != "development":
            if not self.jwt_secret or len(self.jwt_secret) < 32 or self.jwt_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JWT_SECRET must be a custom secret of at least 32 characters outside development.")
            if not self.jira_webhook_secret or self.jira_webhook_secret in known_insecure_defaults:
                raise ValueError("SECURITY BLOCKER: JIRA_WEBHOOK_SECRET must be configured outside development.")
            if self.allow_dev_auth_fallback or self.allow_unsigned_webhooks or self.allow_mocks:
                raise ValueError("SECURITY BLOCKER: ALLOW_DEV_AUTH_FALLBACK / ALLOW_UNSIGNED_WEBHOOKS / ALLOW_MOCKS must be false outside development.")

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
        "env_file": (os.path.join(os.path.dirname(__file__), "../../.env"), os.path.join(os.path.dirname(__file__), "../.env"), ".env"),
        "env_file_encoding": "utf-8",
        "extra": "ignore",
        "protected_namespaces": ("settings_",)
    }

settings = Settings()
settings.validate_secrets()
