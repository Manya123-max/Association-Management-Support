"""LLM outage handling: retry, fallback model, circuit breaker, and 'could not ask' never being treated as 'not applicable'."""
import asyncio
import types

import pytest

from app.config import settings
from app.services import llm_resilience as r
from app.services.access_extractor_service import access_extractor_service
from app.services.plain_guidance_service import plain_guidance_service

TICKET = {"key": "T-1", "fields": {"summary": "Grant Account Rating Edit Access to Sharma", "description": "cannot edit Rating on Account"}}


class _Err(Exception):
    def __init__(self, status):
        super().__init__(f"http {status}")
        self.status_code = status


def _install_fake_client(monkeypatch, behaviour):
    """behaviour(model, call_no) -> response or raises."""
    calls = []

    class _Messages:
        async def create(self, model, **kw):
            calls.append(model)
            return behaviour(model, len(calls))

    class _Client:
        def __init__(self, **kw):
            self.messages = _Messages()

    monkeypatch.setattr("anthropic.AsyncAnthropic", _Client)
    return calls


@pytest.fixture(autouse=True)
def _fast_settings(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "sk-test")
    monkeypatch.setattr(settings, "llm_retry_base_delay_seconds", 0.0)
    monkeypatch.setattr(settings, "llm_max_retries", 2)
    monkeypatch.setattr(settings, "llm_circuit_failure_threshold", 3)
    r.breaker.success()
    yield
    r.breaker.success()


def test_retries_transient_errors_then_succeeds(monkeypatch):
    def behaviour(model, n):
        if n < 3:
            raise _Err(529)
        return "ok"
    calls = _install_fake_client(monkeypatch, behaviour)
    assert asyncio.run(r.call_llm("execute", max_tokens=5, messages=[])) == "ok"
    assert len(calls) == 3


def test_falls_back_to_fast_model_when_primary_keeps_failing(monkeypatch):
    def behaviour(model, n):
        if model == settings.model_for_step("execute"):
            raise _Err(500)
        return "from-fallback"
    calls = _install_fake_client(monkeypatch, behaviour)
    assert asyncio.run(r.call_llm("execute", max_tokens=5, messages=[])) == "from-fallback"
    assert calls[-1] == settings.model_fast


def test_auth_error_is_not_retried(monkeypatch):
    calls = _install_fake_client(monkeypatch, lambda m, n: (_ for _ in ()).throw(_Err(401)))
    with pytest.raises(r.LLMUnavailableError):
        asyncio.run(r.call_llm("execute", max_tokens=5, messages=[]))
    assert len(calls) == 1


def test_circuit_breaker_opens_and_skips_calls(monkeypatch):
    calls = _install_fake_client(monkeypatch, lambda m, n: (_ for _ in ()).throw(_Err(503)))
    for _ in range(3):
        with pytest.raises(r.LLMUnavailableError):
            asyncio.run(r.call_llm("execute", max_tokens=5, messages=[]))
    made = len(calls)
    with pytest.raises(r.LLMUnavailableError, match="circuit breaker"):
        asyncio.run(r.call_llm("execute", max_tokens=5, messages=[]))
    assert len(calls) == made  # no new network attempt while open


def test_extractor_reports_unavailable_not_other(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    req = access_extractor_service.extract(TICKET)
    assert r.LLM_UNAVAILABLE_FLAG in req.missing_fields


def test_guide_is_unavailable_not_guessed_when_llm_down(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    guide = asyncio.run(plain_guidance_service.get_manual_guide("T-1", ticket_data=TICKET))
    assert guide["status"] == "unavailable"
    assert guide["steps"] == [] and guide["retry_after_seconds"]
