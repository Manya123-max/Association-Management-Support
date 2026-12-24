"""
Centralized structured JSON logging and operational alerting for ResolveNow.
Captures unhandled HTTP 500 errors, exhausted background job failures,
and service downtime alerts with per-key cooldown deduplication.
"""
import json
import logging
import re
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx

from app.config import settings

logger = logging.getLogger("resolvenow.monitoring")

_REDACT_PATTERNS = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE),
    re.compile(r"(sk-ant-[A-Za-z0-9\-_]{10,})"),
    re.compile(r"(gh[pousr]_[A-Za-z0-9_]{12,})"),
)


def _redact(text: str) -> str:
    out = text or ""
    for pat in _REDACT_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON log formatter compatible with CloudWatch Logs, Loki, and Docker json-file."""

    def __init__(self, service_name: str = "cms-backend"):
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "message": _redact(record.getMessage()),
        }
        if hasattr(record, "event_type"):
            payload["event_type"] = getattr(record, "event_type")
        if hasattr(record, "ticket_id"):
            payload["ticket_id"] = getattr(record, "ticket_id")
        if record.exc_info:
            payload["exception"] = _redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(service_name: str = "cms-backend") -> None:
    """Configures root logging cleanly; emits JSON in production or when LOG_FORMAT=json."""
    log_format = str(getattr(settings, "log_format", "text") or "text").strip().lower()
    use_json = log_format == "json" or (str(getattr(settings, "environment", "development")).lower() != "development" and log_format != "text-only")

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    if use_json:
        handler.setFormatter(JsonLogFormatter(service_name=service_name))
    else:
        handler.setFormatter(logging.Formatter(f"%(asctime)s [%(levelname)s] [{service_name}] %(name)s: %(message)s"))

    root.handlers.clear()
    root.addHandler(handler)


class MonitoringAlertService:
    """Emits structured operational alerts for errors, failed jobs, and downtime with cooldown deduplication."""

    def __init__(self, cooldown_seconds: float = 300.0):
        self.cooldown_seconds = cooldown_seconds
        self._last_sent: Dict[str, float] = {}

    def _should_send(self, dedupe_key: str) -> bool:
        now = time.monotonic()
        last = self._last_sent.get(dedupe_key)
        if last is not None and (now - last) < self.cooldown_seconds:
            return False
        self._last_sent[dedupe_key] = now
        return True

    async def send_alert(
        self,
        event_type: str,
        title: str,
        severity: str = "critical",
        details: Optional[Dict[str, Any]] = None,
        dedupe_key: Optional[str] = None,
    ) -> bool:
        key = dedupe_key or f"{event_type}:{title}"
        if not self._should_send(key):
            return False

        payload = {
            "service": "ResolveNow",
            "environment": getattr(settings, "environment", "development"),
            "event_type": event_type,
            "severity": severity,
            "title": title,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "details": details or {},
        }
        logger.error(f"[ALERT:{event_type}] {title} | details={json.dumps(payload['details'], default=str)}")

        webhook_url = (getattr(settings, "alert_webhook_url", "") or "").strip()
        if not webhook_url:
            return False

        try:
            async with httpx.AsyncClient() as client:
                resp = await client.post(webhook_url, json=payload, timeout=5.0)
            if 200 <= resp.status_code < 300:
                return True
            logger.warning(f"[MonitoringAlert] Alert webhook returned HTTP {resp.status_code}")
            return False
        except Exception as e:
            logger.warning(f"[MonitoringAlert] Failed delivering alert webhook: {e}")
            return False

    async def record_http_error(self, path: str, method: str, error_detail: str) -> bool:
        return await self.send_alert(
            event_type="http_500",
            title=f"Unhandled HTTP 500 on {method} {path}",
            severity="critical",
            details={"path": path, "method": method, "error": _redact(error_detail)[:500]},
            dedupe_key=f"http_500:{method}:{path}",
        )

    async def record_job_failure(self, ticket_key: str, task_id: str, error_detail: str, attempts: int) -> bool:
        return await self.send_alert(
            event_type="failed_job",
            title=f"Background job exhausted {attempts} attempts for {ticket_key}",
            severity="error",
            details={"ticket_key": ticket_key, "task_id": task_id, "attempts": attempts, "error": _redact(error_detail)[:500]},
            dedupe_key=f"failed_job:{ticket_key}:{task_id}",
        )

    async def record_downtime(self, component: str, detail: str) -> bool:
        return await self.send_alert(
            event_type="downtime",
            title=f"Service health check failed for {component}",
            severity="critical",
            details={"component": component, "detail": _redact(detail)[:500]},
            dedupe_key=f"downtime:{component}",
        )


monitoring_service = MonitoringAlertService()
