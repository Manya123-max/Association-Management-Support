import os
import logging
from typing import Tuple, Dict

logger = logging.getLogger("prompt_loader")
logger.setLevel(logging.INFO)

PROMPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "prompts"))
_prompt_cache: Dict[str, str] = {}


def load_prompt(name: str, version: str = "v1") -> Tuple[str, str]:
    """
    Loads versioned system prompt from repository prompt files.
    Returns (prompt_text, version_tag).
    """
    key = f"{name}_{version}"
    if key in _prompt_cache:
        return _prompt_cache[key], version

    filename = f"{name}_{version}.txt"
    filepath = os.path.join(PROMPTS_DIR, filename)

    if not os.path.exists(filepath):
        # Fallback to without version suffix if missing
        fallback_path = os.path.join(PROMPTS_DIR, f"{name}.txt")
        if os.path.exists(fallback_path):
            filepath = fallback_path

    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                content = f.read().strip()
                _prompt_cache[key] = content
                return content, version
        except Exception as e:
            logger.warning(f"Failed to read prompt file {filepath}: {e}")

    # Default fallback prompt
    fallback_text = f"You are an enterprise AI Agent for Salesforce Operations ({name})."
    return fallback_text, version


def wrap_untrusted_data(content: str) -> str:
    """Wraps untrusted user/ticket content in standardized security boundary tags."""
    if not content:
        return "<untrusted_ticket_data></untrusted_ticket_data>"
    return f"<untrusted_ticket_data>\n{content}\n</untrusted_ticket_data>"
