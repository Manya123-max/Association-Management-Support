#!/bin/sh
# Restore ResolveNow PostgreSQL database and persistent Docker volumes from an S3 backup timestamp.
# Usage: S3_BACKUP_BUCKET=my-bucket ./scripts/restore-from-s3.sh 20261224T020000Z
set -eu

STAMP="${1:?Usage: restore-from-s3.sh <BACKUP_TIMESTAMP>}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
S3_BUCKET="${S3_BACKUP_BUCKET:?Set S3_BACKUP_BUCKET (e.g. my-resolvenow-backups)}"
S3_PREFIX="${S3_BACKUP_PREFIX:-resolvenow/backups}"
AWS_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-ap-south-1}}"

POSTGRES_USER="${POSTGRES_USER:-cms_user}"
POSTGRES_DB="${POSTGRES_DB:-cms_db}"
CMS_DATA_VOLUME="${CMS_DATA_VOLUME:-$(basename "$(pwd)" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')_cms_data}"
REDIS_DATA_VOLUME="${REDIS_DATA_VOLUME:-$(basename "$(pwd)" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')_redis_data}"

SRC="s3://${S3_BUCKET}/${S3_PREFIX}/${STAMP}"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "[Restore] Downloading backup ${SRC}/ ..."
aws s3 cp "${SRC}/" "${WORK_DIR}/" --recursive --region "$AWS_REGION"

echo "[Restore] Verifying SHA-256 checksums..."
(cd "$WORK_DIR" && sha256sum -c SHA256SUMS)

echo "[Restore] Stopping application tier before restore..."
docker compose -f "$COMPOSE_FILE" stop caddy cms-frontend cms-backend redis

echo "[Restore] Ensuring PostgreSQL is running..."
docker compose -f "$COMPOSE_FILE" up -d cms-db
sleep 5

echo "[Restore] Restoring PostgreSQL database ($POSTGRES_DB)..."
cat "$WORK_DIR/postgres_${POSTGRES_DB}.dump" | docker compose -f "$COMPOSE_FILE" exec -T cms-db \
  pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-privileges

echo "[Restore] Restoring cms_data volume ($CMS_DATA_VOLUME)..."
docker run --rm -v "${CMS_DATA_VOLUME}:/target" -v "${WORK_DIR}:/backup:ro" alpine:3.20 \
  sh -c 'rm -rf /target/* && tar -xzf /backup/cms_data.tar.gz -C /target'

echo "[Restore] Restoring redis_data volume ($REDIS_DATA_VOLUME)..."
docker run --rm -v "${REDIS_DATA_VOLUME}:/target" -v "${WORK_DIR}:/backup:ro" alpine:3.20 \
  sh -c 'rm -rf /target/* && tar -xzf /backup/redis_data.tar.gz -C /target'

echo "[Restore] Running Alembic migrations and starting all services..."
docker compose -f "$COMPOSE_FILE" up -d redis
docker compose -f "$COMPOSE_FILE" run --rm --no-deps cms-backend python -m app.db.migrate
docker compose -f "$COMPOSE_FILE" up -d

echo "[Restore] Completed successfully from ${SRC}/"
