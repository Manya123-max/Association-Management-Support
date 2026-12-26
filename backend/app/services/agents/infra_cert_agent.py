import logging
from typing import Dict, Any, Optional
from app.config import settings

logger = logging.getLogger("infra_cert_agent")
logger.setLevel(logging.INFO)

INFRA_CERT_TOOLS = [
    {
        "name": "verify_ssl_certificate_health",
        "description": "Checks TLS/SSL expiration, ACME DNS challenge status, and domain security posture.",
        "input_schema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string", "description": "Fully qualified domain name, e.g. api.example.com"},
                "check_acme": {"type": "boolean", "description": "True to run ACME DNS validation"}
            },
            "required": ["domain"]
        }
    },
    {
        "name": "rotate_kubernetes_secret",
        "description": "Triggers zero-downtime certificate or API secret rotation in Kubernetes cluster.",
        "input_schema": {
            "type": "object",
            "properties": {
                "secret_name": {"type": "string", "description": "Name of Kubernetes TLS secret"},
                "namespace": {"type": "string", "description": "Target namespace, e.g. production"}
            },
            "required": ["secret_name"]
        }
    }
]

class CertManagerInfraAgent:
    """
    CertManager & Infrastructure Agent - Security & Certificate Automated Lifecycle.
    Automates SSL/TLS certificate renewals, DNS ACME challenges, and Kubernetes secret rotations.
    """
    def __init__(self):
        self.model = getattr(settings, "anthropic_model", "claude-sonnet-5-5")

    def _get_anthropic_client(self):
        if settings.anthropic_api_key:
            try:
                import anthropic
                return anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            except Exception as e:
                logger.error(f"Failed to initialize Anthropic client: {e}")
        return None

    async def inspect_and_renew_cert(self, domain: Optional[str] = None) -> Dict[str, Any]:
        """
        Inspects certificate expiration and renews security secrets using Claude SDK tools.
        """
        clean_domain = (domain or "").strip()
        if not clean_domain:
            return {
                "agent": "CertManager & Infrastructure Agent",
                "status": "error",
                "error": "Missing required domain. Provide a valid domain name in the request."
            }

        system_prompt = (
            "You are CertManager & Infrastructure Agent. You specialize in SSL/TLS automated lifecycle management, "
            "DNS ACME validation, and Kubernetes secret rotations."
        )

        user_prompt = f"Perform certificate security health check and renewal validation for domain: {clean_domain}"

        client = self._get_anthropic_client()

        if not client:
            return {
                "agent": "CertManager & Infrastructure Agent",
                "status": "unavailable",
                "domain": clean_domain,
                "error": "Anthropic API key is not configured (ANTHROPIC_API_KEY unset). Certificate inspection is unavailable."
            }

        try:
            response = await client.messages.create(
                model=self.model,
                max_tokens=1000,
                system=system_prompt,
                tools=INFRA_CERT_TOOLS,
                messages=[{"role": "user", "content": user_prompt}]
            )

            return {
                "agent": "CertManager & Infrastructure Agent",
                "status": "completed",
                "mode": "live_claude_sdk",
                "model": self.model,
                "domain": clean_domain,
                "tool_calls": [b.input for b in response.content if b.type == "tool_use"]
            }
        except Exception as e:
            logger.error(f"[Infra Cert Agent] Error: {e}")
            return {
                "agent": "CertManager & Infrastructure Agent",
                "status": "error",
                "error": str(e)
            }

infra_cert_agent = CertManagerInfraAgent()
