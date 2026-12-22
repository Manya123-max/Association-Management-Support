"""
Resilient LLM calls: bounded retries with exponential backoff, a fallback model, and a circuit breaker.

Callers get either a real response or an LLMUnavailableError. They must treat the error as
"could not ask the model" (retry later), never as "the model said nothing / not applicable".
Nothing here is ticket- or domain-specific; every threshold comes from settings.
"""
import asyncio
import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from app.config import settings

logger = logging.getLogger("llm_resilience")

# Marker used in AccessRequest.missing_fields when the extractor could not reach the model.
LLM_UNAVAILABLE_FLAG = "llm_unavailable"


class LLMUnavailableError(Exception):
    """The model could not be reached (after retries / fallback) or the circuit breaker is open."""


class _CircuitBreaker:
    def __init__(self):
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: Optional[float] = None

    def allow(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return True
            if time.monotonic() - self._opened_at >= settings.llm_circuit_cooldown_seconds:
                return True  # half-open: let one attempt through
            return False

    def success(self):
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def failure(self):
        with self._lock:
            self._failures += 1
            if self._failures >= settings.llm_circuit_failure_threshold:
                if self._opened_at is None:
                    logger.error("[LLM] Circuit breaker OPEN after %d consecutive failures.", self._failures)
                self._opened_at = time.monotonic()

    def state(self) -> str:
        with self._lock:
            return "open" if self._opened_at is not None and time.monotonic() - self._opened_at < settings.llm_circuit_cooldown_seconds else "closed"


breaker = _CircuitBreaker()


def _classify(exc: Exception) -> str:
    """Returns 'retry' (transient), 'next_model' (this model is the problem) or 'fatal' (bad request/credentials)."""
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__
    if name in {"APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError", "OverloadedError"}:
        return "retry"
    if status in (408, 409, 429) or (isinstance(status, int) and status >= 500):
        return "retry"
    if status == 404 or name == "NotFoundError":
        return "next_model"
    if status in (400, 401, 403, 422):
        return "fatal"
    return "retry"


def _models(step: str) -> List[str]:
    primary = settings.model_for_step(step)
    fallback = settings.llm_fallback_model or settings.model_fast
    return [primary] + ([fallback] if fallback and fallback != primary else [])


def _api_key_ok() -> bool:
    key = settings.anthropic_api_key or ""
    return bool(key) and not key.startswith("your_")


async def call_llm(step: str, **create_kwargs: Any) -> Any:
    """Async messages.create with retry/fallback/breaker. `model` is chosen here; do not pass it."""
    if not _api_key_ok():
        raise LLMUnavailableError("ANTHROPIC_API_KEY is not configured.")
    if not breaker.allow():
        raise LLMUnavailableError("LLM circuit breaker is open; skipping call.")
    import anthropic
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=settings.llm_request_timeout_seconds)
    last: Optional[Exception] = None
    for model in _models(step):
        for attempt in range(settings.llm_max_retries + 1):
            try:
                resp = await client.messages.create(model=model, **create_kwargs)
                breaker.success()
                return resp
            except Exception as e:  # noqa: BLE001
                last = e
                kind = _classify(e)
                logger.warning("[LLM] %s attempt %d/%d on %s failed (%s): %s", step, attempt + 1, settings.llm_max_retries + 1, model, kind, e)
                if kind == "fatal":
                    breaker.failure()
                    raise LLMUnavailableError(f"LLM request rejected: {e}") from e
                if kind == "next_model":
                    break
                if attempt < settings.llm_max_retries:
                    await asyncio.sleep(settings.llm_retry_base_delay_seconds * (2 ** attempt))
    breaker.failure()
    raise LLMUnavailableError(f"LLM unavailable after retries and fallback: {last}") from last


def call_llm_sync(step: str, **create_kwargs: Any) -> Any:
    """Blocking variant for sync callers. Run it via asyncio.to_thread from async code."""
    if not _api_key_ok():
        raise LLMUnavailableError("ANTHROPIC_API_KEY is not configured.")
    if not breaker.allow():
        raise LLMUnavailableError("LLM circuit breaker is open; skipping call.")
    import anthropic
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=settings.llm_request_timeout_seconds)
    last: Optional[Exception] = None
    for model in _models(step):
        for attempt in range(settings.llm_max_retries + 1):
            try:
                resp = client.messages.create(model=model, **create_kwargs)
                breaker.success()
                return resp
            except Exception as e:  # noqa: BLE001
                last = e
                kind = _classify(e)
                logger.warning("[LLM] %s attempt %d/%d on %s failed (%s): %s", step, attempt + 1, settings.llm_max_retries + 1, model, kind, e)
                if kind == "fatal":
                    breaker.failure()
                    raise LLMUnavailableError(f"LLM request rejected: {e}") from e
                if kind == "next_model":
                    break
                if attempt < settings.llm_max_retries:
                    time.sleep(settings.llm_retry_base_delay_seconds * (2 ** attempt))
    breaker.failure()
    raise LLMUnavailableError(f"LLM unavailable after retries and fallback: {last}") from last
