# ResolveNow — Autonomous Managed Services (AMS) Platform

**ResolveNow** (by **4CECloud Labs**) is an autonomous and human-in-the-loop **Enterprise AI Managed Services (AMS)** orchestration platform. It connects **Jira Cloud**, **Salesforce CRM**, **GitHub**, **Confluence**, and **SharePoint** with **Anthropic Claude** and a deterministic **Policy & Governance Engine** to triage, diagnose, verify, and execute enterprise support tickets safely.

> **Deployment Scope (Single-Client)**: ResolveNow is engineered and supported as a **single-client (single-organization)** platform — one dedicated deployment per customer connecting that customer's Salesforce org, Jira Cloud workspace, and authorized GitHub repositories. Cross-organization multi-tenancy is intentionally deferred and not supported in this release.

---

## 1. What Is This Project?

ResolveNow is an end-to-end **Support & Application Operations (AIOps / AMS)** console built around a **Service-as-Agentic-Outcome (SAO)** architecture. Instead of treating AI as a passive chatbot, ResolveNow acts as a governed digital engineering workspace that:

- **Ingests & Classifies Tickets Automatically**: Connects to Jira Cloud via real-time HMAC-verified webhooks, Atlassian Rovo MCP, or manual intake to classify incoming tickets across **L1 (Autonomous)**, **L2 (Plan Approval Required)**, and **L3 (High-Risk / Architectural Escalation)**.
- **Orchestrates Domain Specialist Agents**: Routes work through dedicated agents covering Identity & Access Management, Salesforce Schema & Metadata DDL, Hierarchical Excel/CSV Bulk Data Loads, Apex/LWC Code Intelligence (via read-only GitHub App integration), Infrastructure/Certificates, Reporting, and Post-Execution SOQL Verification.
- **Enforces Human-in-the-Loop Governance**: Stages cryptographically hashed (**SHA-256**) execution plans before mutating production or sandbox environments, supports profile-based OAuth connectors (**Salesforce** & **Atlassian/Jira**), and streams live progress via Server-Sent Events (SSE).
- **Measures Real ROI**: Ships with an embedded **Effort Benchmark 2.0** analytics suite powered by a **Pure-NumPy Gradient Boosted Decision Tree (GBDT)** model trained on historical ticket benchmarks.

---

## 2. What Business Problem Does It Resolve?

Analysis of **15,000+ real-world Jira and ServiceNow enterprise support tickets** revealed a structural bottleneck in traditional AMS operations:

1. **High Volume of Repetitive Operational Work**: **72%** of enterprise CRM and support tickets consist of repeatable operational tasks—user onboarding/deactivation, password resets, profile and permission set assignments, license availability checks, picklist/custom field updates, queue routing, and bulk spreadsheet data loads.
2. **Slow Mean Time to Resolution (MTTR) & High Active Engineering Load**: Across traditional manual queues, end-to-end MTTR ranges from **4.8 to 26 hours**—mainly driven by queue wait times, approval ping-pong, and manual verification—even though the underlying Salesforce change often takes under 3 minutes. Across **4,375** benchmarked enterprise tickets in [`backend/data/effort_training_dataset.jsonl`](backend/data/effort_training_dataset.jsonl), active human effort averaged **37.85 minutes/ticket** (**2,760 human hours** total).
3. **Context Switching & Tribal Knowledge Silos**: Support engineers must manually cross-reference Jira comments, Confluence/SharePoint SOPs, GitHub repositories (to inspect Apex validation rules or LWC field-level security), and live Salesforce org state before taking action.
4. **Risk of Human Error & Compliance Gaps**: Unverified manual edits in Salesforce frequently trigger `FIELD_INTEGRITY_EXCEPTION` license errors, unintended Permission Set grants (`ModifyAllData` / `ViewAllData`), or broken audit trails without deterministic rollback verification.

ResolveNow eliminates queue latency for low-risk L1 operations while wrapping sensitive L2/L3 changes in deterministic pre-flight validation, cryptographic approval gates, and immutable PostgreSQL audit logs.

---

## 3. System Architecture

ResolveNow implements an **8-stage governed execution pipeline** backed by FastAPI async API and background worker processes, PostgreSQL persistence, Redis caching/rate-limiting/Pub-Sub, optional local Qdrant vector retrieval (`QDRANT_ENABLED=false` in production), and a React operations console behind Nginx / Caddy.

```mermaid
flowchart TD
    subgraph Intake["1. Multi-Channel Intake"]
        JW["Jira Cloud Webhooks / REST v3 / Rovo MCP"]
        UI["ResolveNow React Console / Raise Incident"]
        GH["GitHub App Webhooks & Repo Registry"]
    end

    subgraph Brain["2. Coordinator & Governance Core"]
        COORD["CoordinatorAgent (3-Basis L1/L2/L3 Classifier)"]
        POL["Deterministic PolicyEngine & Guardrails"]
        RAG["Golden KB & Playbooks (Optional Local Qdrant)"]
        FED["Federated MCP: Confluence, SharePoint, GitHub (Read-Only)"]
    end

    subgraph Gate["3. Governance & Approval Gate"]
        L1["Tier 1: Autonomous Execution"]
        L2["Tier 2/3: SHA-256 Plan Staging + Approval Modal"]
        SSE["Real-Time SSE Event Stream & Notification Center"]
    end

    subgraph Exec["4. Specialist Agents & Verification"]
        SPEC["8 Specialist Agents: IdentityAccess, SchemaAdmin, DataLoader,\nInfraCert, SfdcSync, AppFeature, Reporting, CodeEngineering"]
        SFDC["Salesforce Org (REST / Tooling / Metadata / Bulk APIs)"]
        SOQL["Post-Write SOQL Readback Verification"]
        AUDIT["PostgreSQL Immutable Audit Log + Jira Sync + Effort Benchmark"]
    end

    JW --> COORD
    UI --> COORD
    GH --> FED
    COORD <--> POL
    COORD <--> RAG
    COORD <--> FED
    COORD -->|Low Risk| L1
    COORD -->|Approval Required| L2
    L2 --> SSE
    SSE -->|Human Approve| SPEC
    L1 --> SPEC
    SPEC --> SFDC
    SFDC --> SOQL
    SOQL --> AUDIT
```

### Key Architectural Layers

1. **Multi-Channel Ticket & Event Ingestion**:
   - Real-time HMAC-SHA256 signed Jira webhooks (`/api/v1/webhooks/jira`), bidirectional Jira REST v3 & Atlassian Rovo MCP sync, Excel/CSV attachment extraction, and in-app ticket creation.
2. **Coordinator & 3-Basis Governance Classifier**:
   - Evaluates **Scope/Blast Radius**, **Reversibility**, and **Security Sensitivity** alongside deterministic `PolicyEngine` rules and environment awareness (e.g., Sandbox vs. Production rules).
3. **Knowledge Base & Federated Read-Only Retrieval**:
   - Uses curated Golden KB runbooks and PostgreSQL persistence by default (with optional **Qdrant** vector search in local dev when `QDRANT_ENABLED=true`), alongside **Federated MCP** lookups into **Confluence**, **SharePoint**, and **GitHub repositories** (strictly read-only code diagnosis for Apex/LWC/Validation Rules).
4. **Profile Settings & OAuth Connectors**:
   - Users manage persona/role settings (`/profile`) and authorize **Salesforce** and **Atlassian Jira** via OAuth 2.0 Web Server Flow with browser-bound CSRF `state` validation and **Fernet (AES-128-CBC + HMAC-SHA256)** encrypted token storage (`PlatformConnection`), falling back seamlessly to environment credentials when unlinked.
5. **Eight Specialist Agents + Post-Write SOQL Readback**:
   - `IdentityAccessAgent`, `SchemaAdminAgent`, `DataLoaderAgent`, `InfraCertAgent`, `SfdcSyncAgent`, `AppFeatureAgent`, `ReportingAgent`, and `CodeEngineeringAgent`.
   - Every Salesforce mutation is checked prior to execution (e.g., license capacity & FLS checks) and verified afterward via live SOQL readback before syncing results back to Jira.

---

## 4. Tech Stack

| Layer | Technologies & Verified Versions |
| :--- | :--- |
| **Frontend Console** | **React** `18.3.1`, **Vite** `5.4.1`, **Tailwind CSS** `3.4.10`, **React Router DOM** `6.26.1`, **Lucide React** `1.67.0` |
| **Reverse Proxy / Web Server** | **Nginx** (`nginx:alpine`) serving static build on port `3001` (`80` internal) with SSE-safe `/api/` proxying (`proxy_buffering off`, `86400s` read timeout); **Caddy** `2.8-alpine` HTTPS reverse proxy in production |
| **Backend API & Orchestration** | **Python** `3.11`, **FastAPI** `0.168.4`, **Uvicorn** `0.30.6`, **Pydantic** `2.14.4` / `pydantic-settings` `2.14.0`, **HTTPX** `0.27.2`, dedicated `app.worker` runner |
| **AI & Machine Learning** | **Anthropic Claude SDK** (`anthropic==0.34.0`), **Pure-NumPy GBDT + Ridge Regressor** (`effort_gbdt_model.py`, CPU `<2ms/ticket`, zero GPU required) |
| **Enterprise Connectors** | **Salesforce** (`simple-salesforce==1.12.6`, REST/Tooling/Metadata), **Atlassian Jira Cloud** (REST v3, OAuth 2.0 & Rovo MCP), **GitHub App** (RS256 JWT via `PyJWT==2.15.1` + installation tokens), **Confluence & SharePoint** |
| **Persistence, Cache & Vectors** | **PostgreSQL** `16.4-alpine` (`SQLAlchemy==2.0.35`, `asyncpg==0.29.0`, `alembic==1.13.2`), **Redis** `7.2-alpine` (`redis==5.0.8`), **Qdrant** `v1.11.1` *(optional local dev only)* |
| **Data Parsing & Security** | **Pandas** `2.2.2`, **OpenPyXL** `3.1.5`, **python-docx** `1.2.0`, **cryptography** (`51.0.1`, Fernet token encryption), HMAC webhook verification |
| **Containerization** | **Docker** & **Docker Compose** (Dev stack: `cms_frontend`, `cms_backend`, `cms_postgres`, `cms_redis`, `cms_qdrant`; Production stack [`docker-compose.prod.yml`](docker-compose.prod.yml): `caddy`, `cms_frontend`, `cms_backend`, `cms_worker`, `cms_postgres`, `cms_redis`) |

---

## 5. Business & Operational Outcomes

- **Autonomous L1 Ticket Deflection**: Routine access resets, license checks, user activations, and standard CRM lookups resolve end-to-end without tying up senior Salesforce administrators.
- **Zero Unreviewed Production Mutations**: High-risk schema DDL, bulk ingestion, and IAM/privilege changes are intercepted, staged with exact SOQL/API payloads, hashed (`SHA-256`), and routed for human sign-off.
- **Proactive Error Interception**: Pre-flight org validation prevents downstream Salesforce exceptions (for example, catching `license_mismatch` before attempting invalid profile/role changes).
- **Traceable End-to-End Auditability**: Every classification, KB citation, staged plan, approval timestamp, SOQL readback verification, and Jira comment is stored in PostgreSQL and surfaced in the **Audit History** and **Effort Benchmark** dashboards.
- **Role-Scoped Governance & Auditability**: Supports admin, approver, operator, and viewer roles with independent peer-approval enforcement, preventing unreviewed or self-approved production mutations.

---

## 6. Effort Reduction & Measured Benchmarks

Based on empirical analysis in [`docs/RESOLVENOW_SAO_ARCHITECTURE_STRATEGY.md`](docs/RESOLVENOW_SAO_ARCHITECTURE_STRATEGY.md), benchmark dataset telemetry in [`backend/data/effort_training_dataset.jsonl`](backend/data/effort_training_dataset.jsonl), and recorded pipeline runs in [`backend/data/agent_runs.json`](backend/data/agent_runs.json):

### Macro Operational & Dataset Benchmarks

| Metric | Traditional Manual AMS | ResolveNow Platform | Observed Improvement |
| :--- | :--- | :--- | :--- |
| **Repetitive Ticket Addressability** | Manual L1/L2 queue triage | **72%** of 15,000+ analyzed enterprise tickets eligible for autonomous/gated execution | Majority of routine backlog automated |
| **End-to-End Resolution Window (MTTR)** | **4.8 – 26 hours** *(queue + handoff + config)* | **Seconds-scale execution** *(1.4 – 30s API mutations; 5.01s – 50.12s multi-step recorded runs)* | **>98% reduction** in queue/execution wait |
| **Active Effort Across 4,375 Benchmarked Tickets** | **37.85 min/ticket** avg (**2,760.0 total human hrs**) | **1.02 min/ticket** avg (**74.2 total agent hrs**) | **97.31% active engineering effort reduction** |
| **Unit Economics** | **$35 – $75 / ticket** *(manual MSP overhead)* | **<$5 / ticket** *(wholesale BYOL LLM API cost)* | **Up to ~85–93% lower cost per ticket** |

### Recorded Runtime & Safety Telemetry (GBDT Model & Orchestration Runs)

- **PostgreSQL-Persisted Orchestration Telemetry**: All agent run timelines, staged approvals, notifications, undo logs, and benchmark datasets persist in PostgreSQL (`alembic upgrade head`).
- **Effort Benchmark 2.0 Predictor**: Powered by a **Pure-NumPy GBDT + Ridge Regressor** ([`backend/app/services/effort_gbdt_model.py`](backend/app/services/effort_gbdt_model.py)) trained on the **4,375-ticket dataset** ([`backend/data/effort_training_dataset.jsonl`](backend/data/effort_training_dataset.jsonl)), delivering **<2 ms/ticket CPU inference** with zero GPU requirement.

---

## 7. How to Start the Project

### Prerequisites

- **Docker Desktop** (recommended: starts Frontend, Backend, PostgreSQL, Redis, and optional local dev Qdrant)
- *Or for local development without Docker*: **Python 3.11+**, **Node.js 20+**, and running instances of **PostgreSQL** and **Redis** (Qdrant is optional unless `QDRANT_ENABLED=true`).
- Service credentials:
  - **Anthropic API Key** (`ANTHROPIC_API_KEY`)
  - **Jira Cloud** URL, Email, API Token (or Atlassian OAuth credentials)
  - **Salesforce** Connected App (`SF_CLIENT_ID`, `SF_CLIENT_SECRET`, username/password/token or OAuth)
  - *(Optional)* **GitHub App** credentials + `.pem` private key stored under `./secrets/`

---

### Option A: Quick Start with Docker Compose (Recommended)

> **Important**: `docker-compose.yml` reads environment variables from the **repository root `.env` file** (`./.env`), **not** `backend/.env`.

1. **Clone the repository and create your root `.env` file**:
   ```bash
   git clone https://github.com/Manya123-max/Customer-Management-Support.git
   cd Customer-Management-Support
   ```
   Copy the environment template to the **project root** and fill in your credentials:
   ```bash
   # Linux / macOS
   cp backend/.env.example .env
   ```
   ```powershell
   # Windows PowerShell
   Copy-Item backend\.env.example .env
   ```

2. **Verify key root `.env` variables**:
   Set your Anthropic, Jira, Salesforce, PostgreSQL (`POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL`), Redis (`REDIS_PASSWORD`), and security keys (`JWT_SECRET`, `CONNECTOR_ENCRYPTION_KEY`).
   - If using the **GitHub App integration**, place your `.pem` file in `./secrets/` (mounted read-only into `/app/secrets` inside `cms_backend`) and set `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_PATH=secrets/<your-key>.pem`, `GITHUB_WEBHOOK_SECRET`, and `GITHUB_APP_SLUG`.

3. **Build and start all 5 containers**:
   ```bash
   docker compose up -d --build
   ```

4. **Run database migrations** (ensure Alembic schema is at head):
   ```bash
   docker exec cms_backend alembic upgrade head
   ```

5. **Verify the deployment**:
   - **Frontend Console UI**: [http://localhost:3001](http://localhost:3001)
   - **Backend Swagger / OpenAPI Docs** *(development mode only; disabled when `ENVIRONMENT=production`)*: [http://127.0.0.1:8001/docs](http://127.0.0.1:8001/docs)
   - **Backend Health Check**: [http://127.0.0.1:8001/health](http://127.0.0.1:8001/health)
   - **PostgreSQL Host Port**: `127.0.0.1:5434`

   > **Production Deployment**: See [`DEPLOY.md`](DEPLOY.md) and [`docker-compose.prod.yml`](docker-compose.prod.yml) for HTTPS Caddy reverse proxy, dedicated `cms-worker`, S3 backups, and AWS Secrets Manager setup (without Qdrant).

   > **Safe Shutdown Note**: Use `docker compose down` to stop containers while preserving your PostgreSQL, Redis, and data volumes. **Never** pass `-v` (`docker compose down -v`) unless you intend to wipe all persistent storage.

---

### Option B: Local Development Mode (Without Docker)

Ensure PostgreSQL and Redis are running and update `backend/.env` with matching connection strings (enable Qdrant only if setting `QDRANT_ENABLED=true`).

1. **Start the Backend (`FastAPI`)**:
   ```bash
   cd backend
   python -m pip install -r requirements.txt
   alembic upgrade head
   python -m uvicorn app.main:app --reload --port 8000
   ```
   - Backend Swagger UI *(when `ENVIRONMENT=development`)*: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

2. **Start the Frontend (`Vite + React`)**:
   ```bash
   cd frontend
   npm install
   VITE_API_PROXY_TARGET=http://127.0.0.1:8000 npm run dev
   ```
   - Vite dev server runs on **`http://localhost:3000`** (configured in [`frontend/vite.config.js`](frontend/vite.config.js), proxying `/api` to `http://127.0.0.1:8001` by default or `VITE_API_PROXY_TARGET`).

---

## 8. Additional Documentation

- **[Production Deployment Guide](DEPLOY.md)** — Production single-node AWS EC2 deployment, Caddy TLS, worker service, backups, and admin bootstrap.
- **[SAO Architecture Strategy](docs/RESOLVENOW_SAO_ARCHITECTURE_STRATEGY.md)** — 3-tier governance taxonomy, Golden KB clusters, specialist agents, and empirical benchmarks.
- **[Technical & Product FAQ](docs/RESOLVENOW_TECHNICAL_AND_PRODUCT_FAQ.md)** — Answers covering System Architecture, LLMs & AI Cost Control, Ticketing Systems, and Knowledge Base Security.
- **[Profile Settings & OAuth Connectors Architecture](docs/PROFILE_SETTINGS_CONNECTORS_ARCHITECTURE.md)** — Fernet-encrypted Salesforce & Jira OAuth design.
- **[Salesforce Profile Hierarchy Multi-View Plan](docs/SALESFORCE_PROFILE_HIERARCHY_MULTI_VIEW_ARCHITECTURE.md)** — Role-based view partitioning and targeted approval routing blueprint.
