#!/usr/bin/env bash
# Periodic uptime/downtime check for ResolveNow production deployment.
# Run via cron every minute:
#   * * * * * /opt/resolvenow/scripts/health-monitor.sh >> /var/log/resolvenow-monitor.log 2>&1
set -euo pipefail

HEALTH_URL="${HEALTH_URL:-http://127.0.0.1/health}"
BACKEND_CONTAINER="${BACKEND_CONTAINER:-cms_backend}"
ALERT_WEBHOOK_URL="${ALERT_WEBHOOK_URL:-}"
STATE_FILE="${STATE_FILE:-/tmp/resolvenow_health_state}"

timestamp() {
  date -u +"%Y-%m-%dT%H:%M:%SZ"
}

send_webhook() {
  local event_type="$1"
  local severity="$2"
  local title="$3"
  local detail="$4"
  if [[ -z "${ALERT_WEBHOOK_URL}" ]]; then
    return 0
  fi
  curl -fsS -m 5 -X POST "${ALERT_WEBHOOK_URL}" \
    -H "Content-Type: application/json" \
    -d "{\"service\":\"ResolveNow\",\"event_type\":\"${event_type}\",\"severity\":\"${severity}\",\"title\":\"${title}\",\"timestamp\":\"$(timestamp)\",\"details\":{\"detail\":\"${detail}\"}}" >/dev/null || true
}

STATUS_OK=0
if docker exec "${BACKEND_CONTAINER}" curl -fsS -m 5 http://localhost:8000/health >/dev/null 2>&1; then
  STATUS_OK=1
elif curl -fsSk -m 5 "${HEALTH_URL}" >/dev/null 2>&1; then
  STATUS_OK=1
fi

PREV_STATE="up"
if [[ -f "${STATE_FILE}" ]]; then
  PREV_STATE="$(cat "${STATE_FILE}")"
fi

if [[ "${STATUS_OK}" -eq 0 ]]; then
  echo "$(timestamp) [CRITICAL] Health probe failed (${BACKEND_CONTAINER} / ${HEALTH_URL})"
  if [[ "${PREV_STATE}" != "down" ]]; then
    echo "down" > "${STATE_FILE}"
    send_webhook "downtime" "critical" "ResolveNow health probe failed" "Backend /health check unreachable or returning 503"
  fi
  exit 1
else
  if [[ "${PREV_STATE}" == "down" ]]; then
    echo "$(timestamp) [INFO] Service recovered (${BACKEND_CONTAINER})"
    send_webhook "recovery" "info" "ResolveNow service recovered" "Backend /health check is healthy again"
  fi
  echo "up" > "${STATE_FILE}"
fi
