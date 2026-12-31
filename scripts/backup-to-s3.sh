#!/bin/sh
# Back up ResolveNow PostgreSQL database and Docker persistent volumes (cms_data, redis_data) to S3.
set -eu

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
S3_BUCKET="${S3_BACKUP_BUCKET:?Set S3_BACKUP_BUCKET (e.g. my-resolvenow-backups)}"
S3_PREFIX="${S3_BACKUP_PREFIX:-resolvenow/backups}"
AWS_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-ap-south-1}}"

POSTGRES_USER="${POSTGRES_USER:-cms_user}"
POSTGRES_DB="${POSTGRES_DB:-cms_db}"
PG_VOLUME="${PG_VOLUME:-$(basename "$(pwd)" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')_postgres_data}"
CMS_DATA_VOLUME="${CMS_DATA_VOLUME:-$(basename "$(pwd)" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')_cms_data}"
REDIS_DATA_VOLUME="${REDIS_DATA_VOLUME:-$(basename "$(pwd)" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')_redis_data}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "[Backup] Dumping PostgreSQL database ($POSTGRES_DB)..."
docker compose -f "$COMPOSE_FILE" exec -T cms-db \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner --no-privileges \
  > "$WORK_DIR/postgres_${POSTGRES_DB}.dump"

echo "[Backup] Archiving persistent volume cms_data ($CMS_DATA_VOLUME)..."
docker run --rm -v "${CMS_DATA_VOLUME}:/source:ro" -v "${WORK_DIR}:/backup" alpine:3.20 \
  tar -czf /backup/cms_data.tar.gz -C /source .

echo "[Backup] Archiving persistent volume redis_data ($REDIS_DATA_VOLUME)..."
docker compose -f "$COMPOSE_FILE" exec -T redis \
  sh -c 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli BGSAVE || true' >/dev/null 2>&1 || true
sleep 2
docker run --rm -v "${REDIS_DATA_VOLUME}:/source:ro" -v "${WORK_DIR}:/backup" alpine:3.20 \
  tar -czf /backup/redis_data.tar.gz -C /source .

(
  cd "$WORK_DIR"
  sha256sum "postgres_${POSTGRES_DB}.dump" cms_data.tar.gz redis_data.tar.gz > SHA256SUMS
)

DEST="s3://${S3_BUCKET}/${S3_PREFIX}/${STAMP}"
echo "[Backup] Uploading verified backup set to ${DEST}/ ..."
aws s3 cp "$WORK_DIR/" "${DEST}/" --recursive --region "$AWS_REGION" --sse AES256

echo "[Backup] Completed successfully: ${DEST}/"
