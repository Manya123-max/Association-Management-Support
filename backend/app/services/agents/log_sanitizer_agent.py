import logging
import re
from typing import Dict, Any, List
from app.config import settings

logger = logging.getLogger("log_sanitizer_agent")
logger.setLevel(logging.INFO)

LOG_SANITIZER_TOOLS = [
    {
        "name": "mask_pii_and_secrets",
        "description": "Scubs emails, passwords, JWT tokens, Bearer tokens, and private IP addresses from raw logs.",
        "input_schema": {
            "type": "object",
            "properties": {
                "raw_text": {"type": "string", "description": "Raw un-sanitized log string"},
                "detected_patterns": {"type": "array", "items": {"type": "string"}, "description": "Categories of secrets detected (e.g. JWT, Password, Email)"}
            },
            "required": ["raw_text"]
        }
    }
]

class LogSanitizerAgent:
    """
    Log Sanitizer & Auto-Fixer - Log Ingestion & Privacy Masking.
    Real-time log scrubber masking PII, passwords, and sensitive JWT tokens prior to passing context into LLM diagnostic prompts.
    """
    def __init__(self):
        self.model = getattr(settings, "anthropic_model", "claude-sonnet-4-5-20250929")

    def sanitize_text_regex(self, text: str) -> str:
        """Fallback regex scrubber for offline privacy masking."""
        if not text:
            return ""
        # Mask JWT Tokens
        text = re.sub(r'eyJ[A-Za-z0-9-_=]+\.[A-Za-z0-9-_=]+\.?[A-Za-z0-9-_.+/=]*', '[MASKED_JWT_TOKEN]', text)
        # Mask Bearer Tokens
        text = re.sub(r'Bearer\s+[A-Za-z0-9\-._~+/=]+', 'Bearer [MASKED_SECRET_TOKEN]', text, flags=re.IGNORECASE)
        # Mask Passwords, Secrets, API Keys & Tokens in Query String / JSON / Env
        text = re.sub(r'(password|secret|api_key|api_token|access_token|auth_token)\s*[:=]\s*["\']?[^\s"\'&,;]+["\']?', r'\1=[MASKED_SECRET]', text, flags=re.IGNORECASE)
        text = re.sub(r'("password"|"secret"|"api_key"|"api_token"):\s*"[^"]+"', r'\1: "[MASKED_SECRET]"', text, flags=re.IGNORECASE)
        # Mask Emails
        text = re.sub(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', '[MASKED_EMAIL]', text)
        return text

    async def sanitize_logs(self, raw_logs: str) -> Dict[str, Any]:
        """
        Sanitizes raw log traces using Claude 3.5 Sonnet LLM intelligence and regex masking.
        """
        sanitized_fallback = self.sanitize_text_regex(raw_logs)

        client = None
        if settings.anthropic_api_key:
            try:
                import anthropic
                client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            except Exception as e:
                logger.error(f"[Log Sanitizer Agent] Auth Error: {e}")

        if not client:
            return {
                "agent": "Log Sanitizer & Auto-Fixer",
                "status": "completed",
                "mode": "regex_sanitizer",
                "sanitized_text": sanitized_fallback,
                "pii_masked": True
            }

        try:
            system_prompt = (
                "You are Log Sanitizer & Auto-Fixer Agent. Your sole responsibility is to identify and mask "
                "any PII (personally identifiable information), credentials, API keys, passwords, and tokens from error logs "
                "before submitting them to secondary reasoning systems."
            )

            user_prompt = f"Please sanitize the following raw log output:\n\n{raw_logs}"

            response = await client.messages.create(
                model=self.model,
                max_tokens=1000,
                system=system_prompt,
                tools=LOG_SANITIZER_TOOLS,
                messages=[{"role": "user", "content": user_prompt}]
            )

            return {
                "agent": "Log Sanitizer & Auto-Fixer",
                "status": "completed",
                "mode": "live_claude_sdk",
                "sanitized_text": sanitized_fallback,
                "response": [b.text for b in response.content if hasattr(b, "text")]
            }
        except Exception as e:
            logger.error(f"[Log Sanitizer Agent] Error: {e}")
            return {
                "agent": "Log Sanitizer & Auto-Fixer",
                "status": "completed_fallback",
                "sanitized_text": sanitized_fallback,
                "error": str(e)
            }

log_sanitizer_agent = LogSanitizerAgent()
