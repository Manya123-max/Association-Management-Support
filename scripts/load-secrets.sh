#!/bin/sh
# Load ResolveNow production secrets from AWS Secrets Manager into a 0600 .env file at deploy time.
# Requires: aws CLI v2 (with EC2 IAM role permissions for secretsmanager:GetSecretValue) and python3.
set -eu

SECRET_ID="${1:-${AWS_SECRET_ID:-resolvenow/prod/env}}"
OUTPUT_ENV="${2:-.env}"
AWS_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-ap-south-1}}"

umask 077
TMP_JSON="$(mktemp)"
TMP_ENV="$(mktemp)"
trap 'rm -f "$TMP_JSON" "$TMP_ENV"' EXIT

aws secretsmanager get-secret-value \
  --region "$AWS_REGION" \
  --secret-id "$SECRET_ID" \
  --query SecretString \
  --output text > "$TMP_JSON"

python3 - "$TMP_JSON" "$TMP_ENV" <<'PY'
import json
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
with open(src_path, "r", encoding="utf-8") as f:
    raw = json.load(f)

if not isinstance(raw, dict):
    raise SystemExit("SecretString must be a JSON object of KEY=VALUE pairs.")

lines = []
for k, v in sorted(raw.items()):
    clean_k = str(k).strip()
    if not clean_k:
        continue
    val_str = "" if v is None else str(v)
    if "\n" in val_str or " " in val_str or "#" in val_str:
        escaped = val_str.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        lines.append(f'{clean_k}="{escaped}"')
    else:
        lines.append(f"{clean_k}={val_str}")

with open(dst_path, "w", encoding="utf-8") as out:
    out.write("\n".join(lines) + "\n")
PY

chmod 600 "$TMP_ENV"
mv "$TMP_ENV" "$OUTPUT_ENV"
echo "Loaded AWS Secrets Manager configuration into $OUTPUT_ENV (mode 600)."

if [ -n "${GITHUB_APP_PRIVATE_KEY_SECRET_ID:-}" ]; then
  mkdir -p secrets
  chmod 700 secrets
  PEM_OUT="${GITHUB_APP_PRIVATE_KEY_PATH:-secrets/github-app.private-key.pem}"
  TMP_PEM="$(mktemp)"
  aws secretsmanager get-secret-value \
    --region "$AWS_REGION" \
    --secret-id "$GITHUB_APP_PRIVATE_KEY_SECRET_ID" \
    --query SecretString \
    --output text > "$TMP_PEM"
  chmod 600 "$TMP_PEM"
  mv "$TMP_PEM" "$PEM_OUT"
  echo "Loaded GitHub App private key into $PEM_OUT (mode 600)."
fi
