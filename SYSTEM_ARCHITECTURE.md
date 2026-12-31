# ResolveNow AI — Agent System Architecture Blueprint

This document describes the **live implemented architecture** of the **ResolveNow AI** (NexusOps / 4CECloud Labs) Autonomous Managed Services (AMS) platform based on the current codebase (`backend/` and `frontend/`). It details how tickets are ingested and analyzed by the multi-agent core, how plain-language **Solution Guides** are generated and verified, and how **both approval mechanisms**—**One-Click Console Approval** and **Directed Multi-Recipient Human Approval**—safely authorize and verify Salesforce and operational changes.

---

## 1. End-to-End Platform Architecture

ResolveNow AI runs as a **5-container microservices stack** (`cms_frontend`, `cms_backend`, `cms_postgres`, `cms_redis`, `cms_qdrant`) backed by Anthropic Claude (`anthropic==0.34.0`), Model Context Protocol (`mcp==1.1.2`), Salesforce APIs (`simple-salesforce`), Atlassian Jira Cloud REST v3 / Rovo MCP, and read-only GitHub App code intelligence.

```mermaid
flowchart TD
    subgraph Client["Frontend Console (React 18 + Vite + Tailwind + Nginx :3001)"]
        UI_WS["ResolutionWorkspacePage.jsx<br/>(One-Click Approve & Warning Modal)"]
        UI_GUIDE["ResolutionGuidanceCard.jsx<br/>(Verified Playbook + Manual Solution Guide)"]
        UI_APPR["ApprovalsPage.jsx & ApprovalReviewPage.jsx<br/>(Inbox + Email One-Time Link Review)"]
        UI_AUTH["AuthContext.jsx & ProfileSettingsPage.jsx<br/>(Session Cookie + Salesforce/Jira OAuth Connectors)"]
    end

    subgraph API["FastAPI Gateway (:8001 internal :8000) — 17 /api/v1 Routers"]
        R_WH["webhooks.py / jira.py / mcp.py"]
        R_TKT["tickets.py<br/>(/process, /approve, /reject, /guidance, /manual-guide)"]
        R_APPR["approvals.py<br/>(/directory, /mine, /link/exchange, /{id}/decision)"]
        R_AUTH["auth.py, profile.py, connectors.py"]
        R_EVT["events.py (SSE) & notifications.py"]
    end

    subgraph Core["Orchestration, Guidance & Approval Core"]
        JQ["JobQueueService (Redis Async Worker)"]
        COORD["CoordinatorAgent (coordinator_agent.py)<br/>& AgentOrchestrator (agent_orchestrator.py)"]
        CLS["TicketClassifier (3-Basis L1/L2/L3)<br/>& AccessExtractor/Resolver/PlanBuilder"]
        POL["PolicyEngine (policy.py) + Circuit Breaker (llm_resilience.py)"]
        GUIDE["PlainGuidanceService + guide_verifier.py<br/>+ ResolutionGuidanceService"]
        DIR["ApproverDirectoryService + ApprovalRequestService<br/>+ ApprovalStore (SHA-256) + ApprovalExecutionService"]
        SPEC["Specialist Agents (IdentityAccess, SchemaAdmin, DataLoader,<br/>DataOps, InfraCert, SfdcSync, AppFeature, Reporting, CodeEngineering)"]
    end

    subgraph Stores["Persistence & External Systems"]
        PG["PostgreSQL 16.4 (SQLAlchemy Async + Alembic head q3d4e5f6a7b8)<br/>users, approval_requests, guide_cache, email_outbox,<br/>license_compatibility_notes, platform_connections"]
        QDRANT["Qdrant Vector DB + Golden KB + Federated MCP<br/>(Confluence, SharePoint, GitHub App Read-Only)"]
        SFDC["Salesforce Org (REST / Tooling / Metadata / SOQL Readback)"]
        JIRA["Jira Cloud REST v3 + SMTP EmailOutbox Worker"]
    end

    UI_WS & UI_GUIDE & UI_APPR & UI_AUTH --> API
    R_WH & R_TKT --> JQ --> COORD
    COORD <--> CLS
    COORD <--> POL
    COORD <--> QDRANT
    R_TKT --> GUIDE
    GUIDE <--> PG
    COORD -->|Tier 1 Low Risk| SPEC
    COORD -->|Tier 2/3 Approval Needed| DIR
    UI_WS -->|One-Click /tickets/{key}/approve| R_TKT --> SPEC
    R_APPR -->|Human Decision /approvals/{id}/decision| DIR --> JQ --> SPEC
    SPEC --> SFDC
    SPEC -->|Post-Write SOQL Readback| SFDC
    DIR & SPEC --> PG & JIRA
    R_EVT -.->|Live SSE Progress & Alerts| Client
```

---

## 2. How the AI Agent Analyzes a Ticket

Ticket analysis is orchestrated by **`CoordinatorAgent.coordinate_ticket()`** ([`coordinator_agent.py`](backend/app/services/agents/coordinator_agent.py)) using deterministic pre-checks, resilient LLM calls, live org resolution, and policy enforcement—never blind prompt execution.

### Step-by-Step Analysis Pipeline

1. **Idempotency, Lifecycle & Subtask Guards (`Step 0`)**:
   - Normalizes the ticket key and fetches the live Jira issue via `jira_service.get_issue()`. If Jira status is already `Resolved`, `Done`, or `Closed`, processing short-circuits safely.
   - Inspects `approval_store` and `agent_run_store` for an existing staged plan:
     - Preserves active `APPROVED` / `APPROVED_EXECUTING` runs.
     - For `PENDING_APPROVAL` plans, computes a SHA-256 `content_hash` over `summary|description`; if unchanged, preserves the existing approval gate instead of creating duplicate approvals.
   - Discovers child Jira subtasks (`jira_service.get_subtasks()`); if present, routes to `process_parent_ticket_with_subtasks()`.

2. **Resilient LLM Call Wrapper ([`llm_resilience.py`](backend/app/services/llm_resilience.py))**:
   - Every LLM call uses `call_llm()` with bounded exponential-backoff retries (`llm_max_retries`), fast-model fallback (`MODEL_FAST` / `llm_fallback_model`), and a thread-safe `_CircuitBreaker` (`llm_circuit_failure_threshold`, `llm_circuit_cooldown_seconds`).
   - If the LLM cannot be reached, extractors emit `LLM_UNAVAILABLE_FLAG`. The coordinator immediately returns `status: retry_later` so `JobQueueService` retries later with **zero guessing, zero Jira transitions, and zero Salesforce mutations**.

3. **Code-Engineering vs. Access-Control Fast-Path Triage**:
   - Checks `code_engineering_agent.is_code_engineering_task(ticket)` first so Apex/LWC/repo bugs bypass IAM short-circuiting and route to `CodeEngineeringAgent` (Phase 1–4C Apex context + read-only GitHub inspection + engineering plan/sandbox patch).
   - Otherwise, runs `access_extractor_service.extract_async(ticket)` to extract structured parameters (`AccessRequest`: family, target user, permission set/license, environment, missing fields, ambiguities):
     - **Incomplete Info**: Missing required fields trigger a formatted Jira comment and transition to `Needs Info`.
     - **Ambiguity Clarification Gate**: `access_extractor_service.clarification_reasons(req)` pauses execution via `_request_clarification()` and asks the requester on Jira rather than guessing.
     - **Field-Level Security (FLS) Redirect**: `field_access` requests identify Profile-level Field Permissions (`manual_required`) and direct the user to the plain-language **Solution Guide** rather than automating unsafe profile mutations.

4. **Live Org Resolution & Learned License Compatibility Check (`coordinate_access_ticket`)**:
   - Resolves target Salesforce users, profiles, Permission Sets, and Permission Set Licenses against the live connected org via `access_resolver_service.resolve()`.
   - Queries `license_compatibility_service` (`LicenseCompatibilityNote` table scoped by `salesforce_org_id`): if historical Salesforce org refusals already proved a user license + permission set license pairing incompatible (`_licence_already_refused`), the agent **blocks before requesting approval** (`status: blocked_by_license`), comments on Jira, transitions to `Needs Human`, and avoids wasting approvers' time on a change Salesforce would reject.
   - Builds an operation-by-operation execution DAG via `access_plan_builder_service.build_plan()`.

5. **3-Basis Classification, Twin Routing & Federated RAG ([`ticket_classifier.py`](backend/app/services/agents/ticket_classifier.py))**:
   - Non-access operational tickets are classified across three dimensions into **L1**, **L2**, or **L3**:
     1. **Security Risk Score (1–10)**: privilege escalation flags (`is_privilege_escalation`), Metadata/Tooling DDL mutation (`is_ddl_mutation`), restricted object checks (`RESTRICTED_OBJECTS`: `User`, `PermissionSetAssignment`, `PermissionSetLicenseAssign`, `UserRole`, `Profile`, `GroupMember`, `Organization`), and restricted entitlements (`clm`, `docusign`).
     2. **Agent Technical Effort Score (1–10)**: step count, multi-object parent-child DAG complexity, sandbox dry-run or log diagnostic need.
     3. **Human Effort Optimization**: balances autonomous speed against human approval oversight.
   - **4-Layer Target Object Detection**: Detects custom API names (`*__c`), Standard Salesforce objects, keyword mappings (e.g., `Cycle_Plan__c`, `Equipment_Order__c`), or project defaults (`Case`).
   - **Hybrid Knowledge & Federated Zero-Copy MCP**: Queries **Qdrant** Golden KB twin tickets and fetches read-only Confluence, SharePoint, and GitHub context into `ephemeral_cache` (strictly purged in `finally` via `ephemeral_cache.clear_session(session_id)`).

6. **Deterministic Guardrails ([`policy.py`](backend/app/services/policy.py))**:
   - Every service mutation calls `PolicyEngine.guard(tool, args, ctx)`.
   - Enforces: `KNOWN_MCP_TOOLS` allowlisting, `PROMPT_INJECTION_KEYWORDS` / secret exfiltration blocking (`PROMPT_INJECTION_OR_SECRET_ACCESS_DENIED`), blocking AI models from executing `jira_transition_issue` directly (restricted to `actor="coordinator"` only after readback verification), and prohibiting unapproved writes or auto-deploy/auto-merge actions.

---

## 3. How the AI Agent Recommends & Verifies the Solution Guide

Before or alongside agent execution, users in `ResolutionWorkspacePage.jsx` receive **two complementary guidance artifacts** rendered in [`ResolutionGuidanceCard.jsx`](frontend/src/components/guidance/ResolutionGuidanceCard.jsx):

### A. Operational Guidance & Turnaround Intelligence (`GET /api/v1/tickets/{issue_key}/guidance`)
Implemented in [`resolution_guidance_service.py`](backend/app/services/guidance/resolution_guidance_service.py):
- Deterministically joins verified YAML **Playbooks** (`playbook_service`), required permissions/approver roles, **agent execution telemetry estimates**, and **historical human turnaround benchmarks** (median calendar days, P25–P75 IQR, sample size `n`, and top similar resolved tickets from `ingested_kb_fallback.json`).

### B. Verified Step-by-Step Human Solution Guide (`GET /api/v1/tickets/{issue_key}/manual-guide`)
Implemented in [`plain_guidance_service.py`](backend/app/services/plain_guidance_service.py) and [`guide_verifier.py`](backend/app/services/guide_verifier.py):

```mermaid
flowchart LR
    T["Jira Ticket + Comments + AccessExtractor Facts"] --> CTX["Similar Historical Tickets<br/>+ Read-Only GitHub Repo Files"]
    CTX --> HASH{"Check SHA-256 Cache<br/>(RAM -> Short TTL -> PostgreSQL guide_cache)"}
    HASH -->|Hit| OUT["Return Cached Verified Guide"]
    HASH -->|Miss| GEN["Claude LLM Generator<br/>(Plain English, Verified Setup URLs Only,<br/>Org Access Guidance Rules)"]
    GEN --> V1["Verify Stage 1: check_entity_grounding()<br/>(Zero-LLM string check for Object, Field, PermSet)"]
    V1 --> V2["Verify Stage 2: judge_guide()<br/>(Fast-Model LLM Judge vs Ticket & Org Rules)"]
    V2 -->|needs_review & retries left| GEN
    V2 -->|verified / unverified fail-open| SAN["Sanitize Links + Cache Result"]
    GEN -->|LLM Down & Known Pattern| DET["_build_deterministic_manual()<br/>(verified procedure fallback)"] --> SAN
```

1. **Fact Assembly & Grounding**:
   - Collects ticket fields + last 5 Jira comments, runs `access_extractor_service.extract_async()` + `_extract_ticket_facts()`, matches top similar historical tickets (`_find_similar_tickets()`), and—when a tenant GitHub repository is mapped—fetches relevant Apex/LWC/PermissionSet file snippets via `_fetch_repo_context_for_guide()`.
   - Supplies **only verified Salesforce/Jira Setup URLs** (`verified_setup_links`) and the organization's `<salesforce_access_guidance>` rules so the LLM cannot hallucinate Setup paths or invent non-existent permission sets.
2. **Two-Stage Guide Verification ([`guide_verifier.py`](backend/app/services/guide_verifier.py))**:
   - **Stage 1 — Entity Grounding (`check_entity_grounding`)**: Pure deterministic string check verifying every extracted target object, field, and permission set appears in the generated guide.
   - **Stage 2 — Fast-Model LLM Judge (`judge_guide`)**: Calls `call_llm("classify")` to check whether following the guide verbatim accomplishes *what the ticket requests and nothing else*.
   - **Corrective Retry Loop**: If `verdict.status == "needs_review"`, `get_manual_guide()` re-prompts the generator with the reviewer's exact issue list up to `settings.guide_verifier_max_retries` (default `1`).
   - **Fail-Open Reliability**: If the LLM judge is unreachable, the guide is returned marked `verification_status: "unverified"` so guide delivery is never blocked.
3. **Deterministic Fallback & Tiered Caching (`GuideCache`)**:
   - If `ANTHROPIC_API_KEY` is unavailable or fails *and* the ticket matches a verified operational pattern (access change, user creation/reactivation/deactivation, schema action, or repo context), `_build_deterministic_manual()` builds a pre-verified manual marked `verification_status: "not_applicable"`.
   - Verified guides persist in PostgreSQL **`guide_cache`** (keyed by SHA-256 over ticket content, comments count, repo, and facts). Unverified or flagged guides are held only in a short TTL in-memory cache (`guide_unverified_cache_seconds`) rather than persisted to PostgreSQL, allowing subsequent runs to regenerate a verified guide.

---

## 4. Ticket Resolution Execution & Dual Approval Architecture

ResolveNow separates execution into **Tier 1 Autonomous Resolution** and **Approval-Gated Resolution (L2/L3)**. Whenever human authorization is required, **both** approval mechanisms operate over the same cryptographic **`ApprovalStore`** execution gate ([`approval_store.py`](backend/app/services/approval_store.py)):

### 4.1 Execution Modes Overview

| Tier / Scenario | Trigger Conditions | Human Interaction | Execution Path & Verification |
| :--- | :--- | :--- | :--- |
| **Tier 1 (L1) Autonomous** | Low security risk (`1–3`), 1–2 API steps, non-restricted SObjects, no spreadsheet bulk attachment | **Zero human touch** | `_handle_l1_autonomous()` → `claude_agent_service.process_jira_ticket()` → `verify_salesforce_execution()` → Jira `Resolved` |
| **Tier 2 (L2) Console One-Click Approval** | Elevated risk (`4–7`), DDL custom fields/objects, elevated Permission Sets, Cycle Plan Excel bulk loads (auto-promoted from L1), or Sandbox-vs-Prod policy boundary | **Warning Pop-Up Modal / Workspace Banner** (`Approve & Execute Plan`) | `POST /api/v1/tickets/{issue_key}/approve` → verifies SHA-256 `plan_hash` → synchronous `agent_orchestrator.execute_approved_plan()` → SOQL readback verification |
| **Multi-Recipient Human Approval (Org Directory + Email/Inbox)** | Automatically dispatched alongside staged plans in `coordinate_access_ticket()` & `_handle_l2_warning_popup()` (or via `POST /api/v1/approvals/request`) | **Dedicated Approver Inbox (`/approvals`) or Per-Recipient Email One-Time Link (`/approvals/:requestId?t=...`)** | `POST /api/v1/approvals/{request_id}/decision` → live org re-check → unlocks `approval_store` → queues `APPROVED_EXECUTION` via `JobQueueService` → `ApprovalExecutionService.execute_after_approval()` |
| **Tier 3 (L3) Human Escalation** | Critical risk (`8–10`), Apex/LWC engineering tasks, complex cross-org/policy exceptions | **Senior Engineer / Architect Co-Pilot** | `_handle_l3_human_escalate()` posts diagnostic brief, KB matches, and recommended solution guide; awaits engineering implementation/review |

### 4.2 Cryptographic Plan Staging & Replay Prevention (`ApprovalStore`)

Before any approval button or email can authorize a mutation:
1. `approval_store.stage_pending_plan(issue_key, plan_data)` computes a deterministic **SHA-256 `plan_hash`** over `{issue_key, family, target_user_id, env, operations, proposed_plan}`.
2. The plan is persisted both to disk (`data/approval_store.json`) and PostgreSQL (`agent_run_store.save_pending_plan`), keyed in `PENDING_APPROVAL` state.
3. **Invariant Guards in `approval_store.record_approval()`**:
   - Rejects mismatched `plan_hash` (protects against TOCTOU / plan tampering after staging).
   - Blocks self-approval where requester equals approver.
   - Tracks `_used_hashes` to prevent single-use replay attacks, transitioning state `PENDING_APPROVAL` → `APPROVED_EXECUTING` → `EXECUTED_VERIFIED` (or `EXECUTED_FAILED` / `REJECTED`).

---

### 4.3 Mechanism 1 — One-Click Console Approval (`Approve & Execute Plan`)

Used by authenticated `approver` or `admin` console operators directly inside [`ResolutionWorkspacePage.jsx`](frontend/src/pages/ResolutionWorkspacePage.jsx):

```mermaid
sequenceDiagram
    actor Admin as Signed-In Approver / Admin
    participant UI as ResolutionWorkspacePage.jsx
    participant API as POST /api/v1/tickets/{key}/approve
    participant Store as ApprovalStore + PolicyContext
    participant Orch as AgentOrchestrator / Specialist Agents
    participant SF as Salesforce Org (REST/Tooling/Bulk)
    participant Jira as Jira Cloud

    Admin->>UI: Inspects Warning Details Modal & Dry-Run Diff
    Admin->>UI: Clicks "Approve & Execute Plan"
    UI->>API: POST /approve { plan_hash } (httpOnly session cookie)
    API->>API: require_role(["approver", "admin"])
    API->>Store: record_approval(issue_key, reviewer_email, plan_hash)
    API->>Store: set_execution_context(actor="coordinator", approver=reviewer_email)
    API->>Orch: execute_approved_plan(staged_plan)
    Orch->>SF: Execute Salesforce mutations (User / PermSet / DDL / Bulk DAG)
    Orch->>SF: Mandatory Post-Write SOQL Readback Verification
    alt success == True AND verified == True
        API->>Jira: transition Resolved + post audit comment with Plan Hash
        API-->>UI: 200 { verified: true, sf_id, url }
    else Unverified / Readback Mismatch / Error
        API->>Jira: transition Needs Human + post mismatch/failure summary
        API->>Store: mark_execution_result(verified=False) & clear ticket
        API-->>UI: 200 { status: "needs_human", verified: false, error }
    end
```

- **Rejection Path**: Clicking reject calls `POST /api/v1/tickets/{issue_key}/reject`, clears `approval_store`, marks the run rejected in `agent_run_store`, and posts the sanitized rejection reason to Jira.

---

### 4.4 Mechanism 2 — Multi-Recipient Human Approval Directory, Email Links & Queued Execution

Implemented by [`approver_directory_service.py`](backend/app/services/approver_directory_service.py), [`approval_request_service.py`](backend/app/services/approval_request_service.py), [`approvals.py`](backend/app/api/v1/approvals.py), [`approval_execution_service.py`](backend/app/services/approval_execution_service.py), and [`email_service.py`](backend/app/services/email_service.py):

```mermaid
sequenceDiagram
    participant Coord as CoordinatorAgent
    participant Dir as ApproverDirectoryService
    participant ReqSvc as ApprovalRequestService
    participant DB as PostgreSQL (ApprovalRequest/Recipient + EmailOutbox)
    actor Approver as Designated Approver
    participant RevUI as ApprovalsPage / ApprovalReviewPage
    participant ApprAPI as /api/v1/approvals/*
    participant Queue as JobQueueService (APPROVED_EXECUTION)
    participant Exec as ApprovalExecutionService

    Coord->>ReqSvc: request_approval(issue_key, plan_hash, required_level)
    ReqSvc->>Dir: resolve(project_key, requester_email)
    Dir-->>ReqSvc: Live Jira Project Leads/Admins + SFDC System Admins & Manager Chain
    ReqSvc->>ReqSvc: Exclude requester_email & supersede stale requests
    ReqSvc->>DB: Save ApprovalRequest + ApprovalRecipient (SHA-256 link_token_hash)
    ReqSvc->>DB: Queue per-recipient email in EmailOutbox (unique ?t= token URL)
    ReqSvc-->>Coord: Post Jira @mention comment + per-recipient in-app alert

    alt Option A: Email Link Review
        Approver->>RevUI: Opens /approvals/{request_id}?t={token}
        RevUI->>ApprAPI: POST /approvals/link/exchange (exchanges t for httpOnly LINK_COOKIE)
        Note over RevUI,ApprAPI: Opening link ONLY unlocks read-only review; URL strips ?t=
    else Option B: Console Approvals Inbox
        Approver->>RevUI: Signs in (/login) -> opens /approvals (GET /approvals/mine)
    end

    Approver->>RevUI: Deliberate Click: Approve / Reject (+ comments)
    RevUI->>ApprAPI: POST /approvals/{request_id}/decision { decision, expected_plan_hash }
    ApprAPI->>ReqSvc: Validate recipient, expiry, plan_hash, non-self-approval + _assert_still_authorised()
    ReqSvc->>DB: Commit APPROVED decision + Audit Event + Email requester
    ApprAPI->>Queue: approval_store.record_approval() + enqueue(task_type="APPROVED_EXECUTION")
    Queue->>Exec: execute_after_approval(issue_key, approver_email)
    Exec->>Exec: Execute plan + SOQL Readback + Learn LicenseCompatibilityNote
    Exec-->>DB: Update Jira (Resolved or Needs Human) + Email requester final outcome
```

Key architectural properties of the **Human Approval Routing** system:
1. **Dynamic Zero-Hardcoding Approver Resolution (`ApproverDirectoryService`)**:
   - Approvers are never hardcoded in source files or read from untrusted ticket text. Instead, `resolve()` queries the **connected Salesforce org** (active `System Administrator` users plus the requester's `Manager` / role hierarchy parent) and the **connected Jira project** (project lead and project administrator roles), filtering out app/bot/addon accounts and sandbox `.invalid` emails, cached against a live `ConnectionIdentity` fingerprint (`120s` identity TTL / `300s` directory TTL).
2. **Level Selection & Conflict-of-Interest Controls**:
   - `required_level=1` notifies L1/standard approvers; `required_level=2` (e.g., production environments, privilege escalation, security risk >= 8, Tier >= 3) escalates to higher-authority approvers.
   - `requester_email` is stripped from eligible recipients, and `record_decision()` enforces `(request.requested_by or "").lower() != approver_email` so a requester can never self-approve via API or email.
3. **Two-Step Safe Email Link Exchange (`/approvals/link/exchange`)**:
   - Each `ApprovalRecipient` receives a unique `32`-byte URL-safe token (only its SHA-256 `link_token_hash` is persisted in PostgreSQL).
   - Visiting `/approvals/:requestId?t=<token>` validates the token hash and expiry, sets a request-scoped `httpOnly` cookie (`nexus_approval_link`), logs `LINK_OPENED` in `audit_events`, and strips `?t=` from browser history. Link opening **never** auto-approves (safe against email security scanners/link prefetchers).
4. **Re-Authorization at Decision Time & Durable Outbox**:
   - Before recording `APPROVED`, `_assert_still_authorised()` re-queries Salesforce/Jira to ensure the approver has not been deactivated or stripped of admin rights since the request was issued (gracefully falling back to the snapshot recipients if an external API outage occurs).
   - Outgoing emails write to `email_outbox` with unique `dedupe_key` guarantees and are delivered asynchronously by `EmailService` with exponential backoff retries (`email_max_attempts`).
5. **Non-Blocking Queued Execution (`ApprovalExecutionService`)**:
   - Unlike the synchronous workspace one-click endpoint, `record_approval_decision()` unlocks `approval_store` and enqueues an `APPROVED_EXECUTION` job onto Redis `JobQueueService` (`timeout=180s`) so the approver gets an immediate confirmation response.
   - `execute_after_approval()` executes the plan, inspects Salesforce results to record empirical org compatibility in `license_compatibility_notes` (`_learn_from_licences`), performs SOQL readback verification, transitions Jira to `Resolved` (or `Needs Human` on verification failure), and queues a completion email to the original requester.

---

## 5. Authentication, Multi-Tenant Profile Settings & Connectors

1. **Console Identity & RBAC (`auth.py`, `user_service.py`, `role_sync_service.py`)**:
   - Supports local email/password sign-in (`bcrypt==4.2.1` + login throttling) and **Sign in with Salesforce (OAuth 2.0 Authorization Code + PKCE)**, issuing short-lived JWTs stored in `httpOnly` cookies (`nexus_session`) with `session_version` revocation.
   - `RoleSyncService` dynamically derives console roles (`admin`, `approver`, `operator`, `viewer`) from the user's live Salesforce/Jira roles (supporting admin overrides in `ConsoleUsersPage.jsx`). Local development can optionally enable `ALLOW_DEV_AUTH_FALLBACK=true` in `.env` (strictly blocked by `settings.validate_secrets()` outside `development`).
2. **Profile Settings & Encrypted Platform Connectors (`profile.py`, `connectors.py`, `crypto.py`)**:
   - `ProfileSettingsPage.jsx` allows users to manage profile metadata/preferences (`UserProfileSetting` with strict PATCH field allowlists preventing client-side privilege escalation) and connect tenant **Salesforce** or **Atlassian Jira Cloud** accounts via OAuth 2.0 Web Server Flow or API token.
   - OAuth tokens are encrypted at rest in `platform_connections` using **Fernet (AES-128-CBC + HMAC-SHA256)** via `CONNECTOR_ENCRYPTION_KEY`, restored into `salesforce_service` / `jira_service` at startup, auto-refreshed on `401` expiry, and fall back to `.env` defaults when unconfigured.

---

## 6. Specialist Agents, Data Layer & ML Effort Engine

| Subsystem | Implemented Modules & Responsibilities |
| :--- | :--- |
| **Specialist Agent Pool** (`backend/app/services/agents/`) | `IdentityAccessAgent` (users, roles, perm sets, licenses), `SchemaAdminAgent` (Tooling/Metadata DDL), `DataLoaderAgent` + `topological_data_planner.py` + `relational_*` (DAG-sorted parent/child Excel/CSV bulk loads & cascading deletes), `DataOpsAgent`, `InfraCertAgent`, `SfdcSyncAgent`, `AppFeatureAgent`, `ReportingAgent`, `CodeEngineeringAgent` (read-only GitHub App + Apex/LWC diagnosis & sandbox planning), `LogSanitizerAgent`. |
| **Knowledge & Memory** | `GoldenKBService` + Qdrant hybrid RAG, `FederatedMCPService` (in-situ zero-copy Confluence, SharePoint, GitHub), `EpisodicMemoryService`, and `GuideCache` (PostgreSQL). |
| **Effort Benchmark 2.0** | `effort_analysis_service.py`, `prediction_engine_service.py`, and `effort_gbdt_model.py` (**Pure-NumPy GBDT + Ridge Regressor** trained on 4,375 benchmark tickets, `<2 ms` CPU inference). |
| **Persistence & Queue** | PostgreSQL `16.4-alpine` (`SQLAlchemy 2.0.35` asyncpg + `Alembic` head `q3d4e5f6a7b8`), Redis `7.2-alpine` (`JobQueueService` + OAuth CSRF state), Qdrant `v1.11.1`, plus atomic JSON audit stores (`agent_runs.json`, `approval_store.json`, `notifications.json`). |
