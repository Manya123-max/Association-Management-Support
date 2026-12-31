import json
import logging
import os
import pathlib
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REPO_ROOT = pathlib.Path(BACKEND_DIR).parent
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


def test_p9_ci_workflow_has_all_required_checks():
    wf_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert wf_path.exists(), "CI workflow .github/workflows/ci.yml must exist"
    raw = wf_path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    assert isinstance(data, dict)
    assert "jobs" in data and len(data["jobs"]) >= 3

    low = raw.lower()
    for required_token in ("ruff", "mypy", "eslint", "pytest", "vite", "pip-audit", "gitleaks", "docker"):
        assert required_token in low, f"CI workflow must include '{required_token}'"


def test_p9_structured_json_logging_formats_records_safely():
    from app.core.monitoring import JsonLogFormatter

    formatter = JsonLogFormatter(service_name="cms-backend")
    rec = logging.LogRecord(
        name="resolvenow.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=42,
        msg="Ticket processing failed for KAN-9",
        args=(),
        exc_info=None,
    )
    rendered = formatter.format(rec)
    parsed = json.loads(rendered)
    assert parsed["level"] == "ERROR"
    assert parsed["service"] == "cms-backend"
    assert parsed["logger"] == "resolvenow.test"
    assert "KAN-9" in parsed["message"]
    assert "timestamp" in parsed


@pytest.mark.asyncio
async def test_p9_monitoring_alerts_on_errors_failed_jobs_and_downtime():
    from app.core.monitoring import MonitoringAlertService

    svc = MonitoringAlertService(cooldown_seconds=60.0)
    sent_payloads = []

    async def fake_post(url, json=None, timeout=None):
        sent_payloads.append({"url": url, "json": json})
        resp = MagicMock()
        resp.status_code = 200
        return resp

    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(side_effect=fake_post)

    with patch("app.core.monitoring.settings") as mock_settings, \
         patch("httpx.AsyncClient", return_value=mock_client):
        mock_settings.alert_webhook_url = "https://hooks.example.test/alerts"
        mock_settings.environment = "production"

        ok1 = await svc.record_job_failure("KAN-104", "task-1", "Salesforce timeout", attempts=3)
        ok_dup = await svc.record_job_failure("KAN-104", "task-1", "Salesforce timeout", attempts=3)
        ok2 = await svc.record_http_error("/api/v1/tickets", "GET", "Unhandled crash")
        ok3 = await svc.record_downtime("cms-backend", "Health endpoint returned 503")

        assert ok1 is True
        assert ok_dup is False, "Duplicate alert within cooldown window should be suppressed"
        assert ok2 is True
        assert ok3 is True
        assert len(sent_payloads) == 3
        assert sent_payloads[0]["json"]["event_type"] == "failed_job"
        assert sent_payloads[1]["json"]["event_type"] == "http_500"
        assert sent_payloads[2]["json"]["event_type"] == "downtime"


def test_p9_monitoring_script_and_compose_logging_exist():
    mon_script = REPO_ROOT / "scripts" / "health-monitor.sh"
    assert mon_script.exists(), "scripts/health-monitor.sh must exist"
    compose_prod = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "json-file" in compose_prod
