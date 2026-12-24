# ResolveNow AI — Single-EC2 Production Deployment Guide

This guide deploys **ResolveNow AI** (single-client configuration) onto one AWS EC2 instance using Docker Compose, Caddy (automatic Let's Encrypt HTTPS with unbuffered Server-Sent Events), PostgreSQL, and Redis. Qdrant is omitted in this deployment profile.

---

## 1. Prerequisites

1. **AWS EC2 Instance**: Ubuntu 24.04 LTS / Amazon Linux 2023 (`t3.medium` or `t3.large`, 40+ GB EBS gp3 volume).
2. **EC2 Security Group (Firewall)**:
   - Allow inbound TCP **`80`** and **`443`** from authorized corporate CIDRs or `0.0.0.0/0` (Caddy redirects 80 -> 443 and terminates TLS).
   - **Do not** expose ports `8000`, `8001`, `3001`, `5432`, `5434`, or `6379` publicly.
3. **DNS**: Point an `A` record (e.g., `ops.yourcompany.com`) to the EC2 public/Elastic IP before starting Caddy so TLS certificate issuance succeeds.
4. **Software on EC2**:
   - Docker Engine & Docker Compose plugin (`docker compose version`)
   - AWS CLI v2 (`aws --version`), `python3`, and `git`
5. **IAM Instance Profile**: Attach an EC2 IAM role permitting:
   - `secretsmanager:GetSecretValue` on your secret ARN (e.g. `resolvenow/prod/env`)
   - `s3:PutObject`, `s3:GetObject`, `s3:ListBucket` on your backup bucket (`s3://<YOUR-BACKUP-BUCKET>`)

---

## 2. Clone Repository & Configure AWS Secrets Manager

Clone the repository onto the EC2 instance (e.g. `/opt/resolvenow`):

```bash
git clone https://github.com/Manya123-max/Customer-Management-Support.git /opt/resolvenow
cd /opt/resolvenow
```

Create a JSON secret named `resolvenow/prod/env` in **AWS Secrets Manager** containing all environment variables from `backend/.env.example`, including strong random secrets:

```json
{
  "ENVIRONMENT": "production",
  "ALLOW_MOCKS": "false",
  "ALLOW_DEV_AUTH_FALLBACK": "false",
  "ALLOW_UNSIGNED_WEBHOOKS": "false",
  "QDRANT_ENABLED": "false",
  "AMS_DOMAIN": "ops.yourcompany.com",
  "ACME_EMAIL": "devops@yourcompany.com",
  "AMS_PUBLIC_URL": "https://ops.yourcompany.com",
  "ALLOWED_ORIGINS": "https://ops.yourcompany.com",
  "APPROVAL_CONSOLE_BASE_URL": "https://ops.yourcompany.com",
  "SF_OAUTH_REDIRECT_URI": "https://ops.yourcompany.com/api/v1/auth/salesforce/callback",
  "SF_REDIRECT_URI": "https://ops.yourcompany.com/api/v1/connectors/salesforce/callback",
  "JIRA_REDIRECT_URI": "https://ops.yourcompany.com/api/v1/connectors/jira/callback",
  "POSTGRES_USER": "cms_user",
  "POSTGRES_PASSWORD": "<32+ char random password>",
  "POSTGRES_DB": "cms_db",
  "REDIS_PASSWORD": "<32+ char random password>",
  "JWT_SECRET": "<64-char random hex>",
  "CONNECTOR_ENCRYPTION_KEY": "<Fernet key: python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'>",
  "JIRA_WEBHOOK_SECRET": "<random hex>",
  "GITHUB_WEBHOOK_SECRET": "<random hex>",
  "ANTHROPIC_API_KEY": "sk-ant-...",
  "JIRA_BASE_URL": "https://your-company.atlassian.net",
  "JIRA_USER_EMAIL": "ops@your-company.com",
  "JIRA_API_TOKEN": "...",
  "SF_CLIENT_ID": "...",
  "SF_CLIENT_SECRET": "..."
}
```

Fetch secrets at deploy time into a `0600` `.env` file (never printed or committed):

```bash
chmod +x scripts/*.sh
AWS_REGION=ap-south-1 ./scripts/load-secrets.sh resolvenow/prod/env .env
```

If using a GitHub App `.pem` private key, also export `GITHUB_APP_PRIVATE_KEY_SECRET_ID=resolvenow/prod/github-pem` before running `./scripts/load-secrets.sh`.

---

## 3. Build & Launch Production Stack

Use `docker-compose.prod.yml` (runs `caddy`, `cms-frontend`, `cms-backend`, `cms-db`, `redis`; excludes Qdrant and source mounts):

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

The `cms-backend` entrypoint automatically runs Alembic migrations (`python -m app.db.migrate`) before starting Uvicorn and fails startup if PostgreSQL is unreachable or unmigrated.

Verify health:

```bash
docker compose -f docker-compose.prod.yml ps
curl -fsS https://ops.yourcompany.com/api/v1/auth/providers
```

And check the database + Redis readiness probe directly from inside the backend container:

```bash
docker compose -f docker-compose.prod.yml exec cms-backend curl -fsS http://localhost:8000/health
```

The dashboard System Health panel (`GET /api/v1/analytics/health`) reports `qdrant` as `disabled` (`Optional`) when `QDRANT_ENABLED=false` and keeps `overall_status: "operational"`.

---

## 4. Create the First Administrator

With `AUTH_ALLOW_SELF_SIGNUP=false` and `ALLOW_DEV_AUTH_FALLBACK=false`, create the initial administrator via CLI inside the running backend container:

```bash
docker compose -f docker-compose.prod.yml exec -it cms-backend \
  python -m app.services.identity.create_admin \
    --email admin@yourcompany.com \
    --full-name "Primary Administrator"
```

Sign in at `https://ops.yourcompany.com/login`. Because `must_change_password` defaults to enabled on CLI bootstrap accounts, you will be redirected to `/change-password` on first login before accessing the console (pass `--no-force-change` only if you prefer keeping the initial password).

---

## 5. S3 Backups & Tested Restore Procedure

### Automated Daily S3 Backup

Configure daily cron (or systemd timer) running [`scripts/backup-to-s3.sh`](scripts/backup-to-s3.sh):

```bash
export S3_BACKUP_BUCKET=your-resolvenow-backups
export S3_BACKUP_PREFIX=resolvenow/prod
export AWS_REGION=ap-south-1
./scripts/backup-to-s3.sh
```

Example crontab entry (`02:00 UTC` daily):

```cron
0 2 * * * cd /opt/resolvenow && S3_BACKUP_BUCKET=your-resolvenow-backups AWS_REGION=ap-south-1 /opt/resolvenow/scripts/backup-to-s3.sh >> /var/log/resolvenow-backup.log 2>&1
```

### Restore & Verification Drill

Test restores before go-live by running [`scripts/restore-from-s3.sh`](scripts/restore-from-s3.sh) with the target UTC timestamp folder printed by `backup-to-s3.sh`:

```bash
S3_BACKUP_BUCKET=your-resolvenow-backups \
S3_BACKUP_PREFIX=resolvenow/prod \
AWS_REGION=ap-south-1 \
  ./scripts/restore-from-s3.sh 20261224T020000Z
```

Then confirm database row counts, `/health` status `200`, and sign-in at `https://ops.yourcompany.com/login`.

---

## 6. Centralized Logs & Alerting

All containers in [`docker-compose.prod.yml`](docker-compose.prod.yml) use the bounded `json-file` logging driver (`25m` × 5 files), and `cms-backend` + `cms-worker` emit structured single-line JSON logs when `ENVIRONMENT=production` (or `LOG_FORMAT=json`):

1. **Central Log Aggregation**: Forward `/var/lib/docker/containers/*/*-json.log` with Amazon CloudWatch Agent, Fluent Bit, or Grafana Promtail, or inspect live streams directly via:
   ```bash
   docker compose -f docker-compose.prod.yml logs -f cms-backend cms-worker caddy
   ```
2. **Error & Failed-Job Alerts**: Configure `ALERT_WEBHOOK_URL` (Slack incoming webhook, PagerDuty bridge, or Amazon SNS HTTPS endpoint) in AWS Secrets Manager (`resolvenow/prod/env`). ResolveNow automatically dispatches deduplicated alerts on unhandled HTTP `500` responses and background worker job exhaustion.
3. **Downtime Monitoring Cron**: Schedule [`scripts/health-monitor.sh`](scripts/health-monitor.sh) every minute on the EC2 host to alert on `/health` failures and recoveries:
   ```cron
   * * * * * ALERT_WEBHOOK_URL="https://hooks.slack.com/services/..." /opt/resolvenow/scripts/health-monitor.sh >> /var/log/resolvenow-monitor.log 2>&1
   ```
