# Architecture Plan: Profile Settings & Platform Connectors Page (Frontend + Backend)

> **Status**: Proposed Architecture Plan (**Not Executed — Awaiting Approval**)  
> **Scope**: User Profile, Role & Authority View, General Information & Preferences, and OAuth/Redirect Connectors for **Salesforce**, **Jira Cloud**, and **GitHub**

---

## 1. Executive Summary & Current State Gap Analysis

### What Exists Today
- **Frontend Placeholder**: [`frontend/src/pages/SpecialistProfilePage.jsx`](../frontend/src/pages/SpecialistProfilePage.jsx) currently renders a static hardcoded card (`Authenticated Tier-2 Reviewer Context / L2_Engineer`) at route `/profile`.
- **Hardcoded Sidebar Profile**: [`frontend/src/components/shared/Sidebar.jsx`](../frontend/src/components/shared/Sidebar.jsx) displays a static non-clickable footer badge (`Alex Chen — L1 Support Engineer`).
- **Static Backend Auth**: [`backend/app/core/auth.py`](../backend/app/core/auth.py) validates API keys / JWT tokens against a static `USER_DATABASE` dictionary (`admin`, `approver`, `operator`, `viewer`), with **no** `/profile` GET/PATCH endpoints.
- **Static `.env` Connectors for Salesforce & Jira**:
  - [`backend/app/services/salesforce_service.py`](../backend/app/services/salesforce_service.py) and [`backend/app/api/v1/salesforce.py`](../backend/app/api/v1/salesforce.py) read global `.env` credentials (`SF_CLIENT_ID`, `SF_CLIENT_SECRET`, `SF_USERNAME`, `SF_PASSWORD`) — no per-user/tenant OAuth Web Server Flow (`authorize` + `callback`).
  - [`backend/app/services/jira_service.py`](../backend/app/services/jira_service.py) and [`backend/app/api/v1/jira.py`](../backend/app/api/v1/jira.py) read global `.env` credentials (`JIRA_BASE_URL`, `JIRA_USER_EMAIL`, `JIRA_API_TOKEN`) — no OAuth 2.0 (3LO) or UI connector setup flow.
  - **Reference Pattern Already Built**: [`backend/app/api/v1/github_integration.py`](../backend/app/api/v1/github_integration.py) + [`frontend/src/pages/GitHubIntegrationPage.jsx`](../frontend/src/pages/GitHubIntegrationPage.jsx) already implement `/status`, `/setup-url`, OAuth redirect/popup with `state={tenant_id}`, and DB persistence (`github_installations`).

### Target Experience
A unified **Profile Settings (`/profile`)** page accessible by clicking the user profile card at the bottom of the Sidebar, featuring:
1. **Basic & General Information** (Editable display name, job title, timezone, avatar, read-only login email & tenant ID).
2. **Role & Governance Authority** (System role, mapped Salesforce Profile/Role, allowed approval tiers `L1/L2/L3`, capability permissions).
3. **Platform Connectors Hub** (Live connection cards for **Salesforce**, **Jira Cloud**, and **GitHub** with connection status, connected org/site metadata, **Connect / Reconnect** OAuth redirection buttons, **Test Connection**, and **Disconnect**).
4. **General Preferences** (Default notification channels and workspace preferences).

---

## 2. End-to-End OAuth Redirection Flow (Salesforce / Jira)

```mermaid
sequenceDiagram
    actor User
    participant UI as ProfileSettingsPage (React)
    participant API as FastAPI Backend (/api/v1/connectors)
    participant Redis as Redis (CSRF State Store)
    participant Ext as Salesforce / Atlassian OAuth
    participant DB as PostgreSQL (platform_connections)

    User->>UI: Clicks "Connect Salesforce" or "Connect Jira"
    UI->>API: GET /connectors/{provider}/authorize (env=sandbox|production)
    API->>Redis: SET oauth:state:{nonce} -> {user_id, tenant_id, provider, env} (TTL 600s)
    API-->>UI: { authorize_url: "https://login.salesforce.com/services/oauth2/authorize?..." }
    UI->>Ext: Redirects window (or opens OAuth popup) to authorize_url
    User->>Ext: Logs in & grants Consent (Allow)
    Ext->>API: GET /connectors/{provider}/callback?code=...&state={nonce}
    API->>Redis: GET & DEL oauth:state:{nonce} (Verify CSRF & bind user/tenant)
    API->>Ext: POST /oauth/token (exchange code for access_token + refresh_token)
    API->>Ext: Fetch org/site metadata (Org ID, Instance URL / Cloud ID, Identity)
    API->>DB: Upsert encrypted tokens & metadata in platform_connections
    API-->>UI: Redirect to /profile?connected={provider}&status=success (or postMessage to opener)
    UI->>API: GET /api/v1/profile/me & GET /api/v1/connectors
    API-->>UI: Updated user profile & "Connected" platform badge
```

---

## 3. Backend Architecture Changes

### 3.1 Database Models (`backend/app/models/db_models.py` + Alembic Migration)

Add two tables to PostgreSQL:

1. **`user_profiles_settings`** (stores editable general info & preferences keyed by user/tenant):
   - `id` (String PK, matches `current_user["id"]`)
   - `tenant_id` (String FK -> `tenants.id`, indexed)
   - `email` (String, unique/indexed)
   - `full_name` (String)
   - `job_title` (String, nullable)
   - `department` (String, nullable)
   - `timezone` (String, default `"UTC"`)
   - `avatar_url` (String, nullable)
   - `role` (String: `admin` | `approver` | `operator` | `viewer`)
   - `salesforce_profile_name` (String, nullable — e.g. `"System Administrator"`, `"Security Lead"`)
   - `preferences` (JSON: `{ "email_notifications": true, "sse_alerts": true, "default_env": "sandbox" }`)
   - `updated_at` (DateTime with timezone)

2. **`platform_connections`** (unified encrypted connector store for `salesforce`, `jira`, `github`):
   - `id` (String PK, UUID)
   - `tenant_id` (String FK -> `tenants.id`, indexed)
   - `user_id` (String, indexed — tracks who connected/authorized it)
   - `provider` (String: `"salesforce"` | `"jira"` | `"github"`)
   - `auth_method` (String: `"oauth2"` | `"api_token"`)
   - `environment` (String: `"sandbox"` | `"production"` | `"cloud"`)
   - `instance_url` (String — e.g. `https://4cecloudlab7-dev-ed.my.salesforce.com` or `https://team.atlassian.net`)
   - `external_org_id` (String, nullable — Salesforce `OrganizationId` or Jira `cloudId`)
   - `external_account_email` (String, nullable — connected SFDC/Atlassian account)
   - `encrypted_access_token` (Text — encrypted via Fernet/AES-GCM; **never returned in API responses**)
   - `encrypted_refresh_token` (Text, nullable — encrypted)
   - `token_expires_at` (DateTime, nullable)
   - `scopes` (JSON list of granted scopes)
   - `status` (String: `"connected"` | `"expired"` | `"error"` | `"disconnected"`)
   - `last_verified_at` (DateTime, nullable)
   - `created_at` / `updated_at` (DateTime)

### 3.2 Token Encryption & Security (`backend/app/core/crypto.py`)
- Add `cryptography` to `backend/requirements.txt`.
- Create a small helper `encrypt_secret(plaintext)` / `decrypt_secret(ciphertext)` using `Fernet` backed by a new `.env` secret `CONNECTOR_ENCRYPTION_KEY`.
- Enforce CSRF protection on all OAuth redirects using a single-use random `state` token stored in Redis (with automatic in-memory fallback if Redis is offline, matching [`job_queue_service.py`](../backend/app/services/job_queue_service.py)).
- Ensure `GET` endpoints **never** expose decrypted tokens, client secrets, or raw API keys to the frontend — return only `is_connected`, `instance_url`, `external_account_email`, `scopes`, and `last_verified_at`.

### 3.3 New API Routers

#### A. Profile Router (`backend/app/api/v1/profile.py`, prefix `/api/v1/profile`)
| Method & Path | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /me` | `get_current_user` | Returns user basic info, role, derived capability matrix (e.g. `can_approve_l2`, `can_execute_l1`, `can_manage_connectors`), general preferences, and summary status of all connectors. Auto-seeds row from `current_user` if first visit. |
| `PATCH /me` | `get_current_user` | Updates editable fields (`full_name`, `job_title`, `department`, `timezone`, `avatar_url`, `preferences`). Rejects attempts to self-escalate `role` or `tenant_id`. |

#### B. Connectors Router (`backend/app/api/v1/connectors.py`, prefix `/api/v1/connectors`)
| Method & Path | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /` | `get_current_user` | Lists connection cards for `salesforce`, `jira`, and `github` (checking DB `platform_connections`, `github_installations`, plus `.env` fallback indicator if configured globally). |
| `GET /salesforce/authorize` | `require_role(["operator", "approver", "admin"])` | Accepts `?env=sandbox\|production`, creates Redis CSRF `state`, returns `{ authorize_url }` pointing to `login.salesforce.com` or `test.salesforce.com`. |
| `GET /salesforce/callback` | Public (validated via `state`) | Validates `state` in Redis, exchanges `code` at `/services/oauth2/token`, fetches SFDC identity, stores encrypted tokens in `platform_connections`, and redirects to `${AMS_PUBLIC_URL}/profile?connected=salesforce&status=success`. |
| `GET /jira/authorize` | `require_role(["operator", "approver", "admin"])` | Creates Redis CSRF `state`, returns `{ authorize_url }` pointing to `https://auth.atlassian.com/authorize` with `offline_access` + Jira scopes. |
| `GET /jira/callback` | Public (validated via `state`) | Validates `state`, exchanges `code` at `https://auth.atlassian.com/oauth/token`, queries `accessible-resources` for `cloudId` & site URL, encrypts & persists connection, redirects to `${AMS_PUBLIC_URL}/profile?connected=jira&status=success`. |
| `POST /jira/token` | `require_role(["admin", "approver"])` | Optional fallback form for Jira Cloud API Token (`site_url`, `email`, `api_token`) — validates live connection via `jira_service` before encrypting & saving. |
| `POST /{provider}/test` | `get_current_user` | Executes live connectivity check (`salesforce_service.test_connection()`, `jira_service.test_connection()`, or GitHub App check) and updates `last_verified_at` and `status`. |
| `DELETE /{provider}` | `require_role(["admin", "approver"])` | Revokes/marks connection `disconnected` and wipes stored encrypted tokens for the tenant. |

#### C. Several orgs and sites per workspace
A workspace can save several Salesforce orgs and Jira sites. **Only the default one per provider processes tickets**; with no default, the `.env` credentials are used. Routing each ticket to its own org is not built yet.

| Method & Path | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /{provider}/authorize?connection_id=` | as above | Signs in to a saved org or site again. Signing in to a different one changes nothing. |
| `GET`, `POST /jira/sites/{selection}` | operator, approver, admin | Lists and saves the sites of a finished Atlassian sign-in. Used when the account can reach more than one site. |
| `GET /salesforce/org-request`, `POST /salesforce/request-org-change`, `POST /salesforce/approve-org-change` | admin | A second admin must approve each Salesforce org after the first. Approval adds the org; it does not replace the default. |
| `POST /{provider}/default` | admin for Salesforce; approver, admin for Jira | Chooses what tickets use (`connection_id: null` means `.env`). Refused while a ticket is being processed. |
| `POST /connections/{id}/test`, `PATCH`, `DELETE /connections/{id}` | see `connectors.py` | Checks, renames or disconnects one saved connection. |

- The first connection saved for a provider becomes the default. Later ones do not.
- `platform_oauth_grants` holds one token pair per Atlassian account, because the sites of one sign-in share it and the refresh token changes on every use.
- Each process reloads the defaults every 20 seconds and before each queued ticket, and renews the Jira token 10 minutes before it expires (`platform_connection_service.py`).
- A plan records the org and site it was prepared for, and cannot be approved or run while a different one is the default.
- Each project records the Jira site it came from (`projects.jira_site`). Only the projects of the site in use are synced, listed or processed; the others keep their tickets (`jira_site_service.py`). A project whose key is already taken by another site is not imported.

### 3.4 Runtime Connector Resolution & Config (`config.py`, `salesforce_service.py`, `jira_service.py`, `main.py`)
- Add env variables to `backend/app/config.py`:
  - `CONNECTOR_ENCRYPTION_KEY`
  - `SF_REDIRECT_URI` (default `${AMS_PUBLIC_URL}/api/v1/connectors/salesforce/callback`)
  - `ATLASSIAN_CLIENT_ID`, `ATLASSIAN_CLIENT_SECRET`, `JIRA_REDIRECT_URI` (default `${AMS_PUBLIC_URL}/api/v1/connectors/jira/callback`)
- Update `salesforce_service.py` & `jira_service.py` token lookup helper:
  1. First check active `platform_connections` row in PostgreSQL for `tenant_id`.
  2. If Salesforce/Jira OAuth access token is expired and `refresh_token` exists, refresh silently and update `encrypted_access_token`.
  3. Fall back to `.env` credentials (`SF_*` / `JIRA_*`) if no DB override exists, keeping existing workflows 100% backward-compatible.
- Register `profile.router` and `connectors.router` in `backend/app/main.py`.

---

## 4. Frontend Architecture Changes

### 4.1 Wireframe Layout (`/profile`)

```
┌────────────────────────────────────────────────────────────────────────────┐
│ Profile Settings                                                           │
│ Manage your account details, role permissions, and external platform links │
├──────────────────────────────────────┬─────────────────────────────────────┤
│  1. Basic & General Information      │  2. Role & Access Authority         │
│  ┌────┐                              │                                     │
│  │ AC │ Alex Chen                    │  App Role: [ APPROVER ]             │
│  └────┘ alex.chen@company.com        │  SFDC Profile: Security Ops Lead    │
│                                      │  Tenant ID: tenant_default          │
│  Full Name:   [ Alex Chen        ]   │                                     │
│  Job Title:   [ Support Engineer ]   │  Capabilities:                      │
│  Department:  [ Cloud Operations ]   │  • Execute L1 Autonomous:  [✓ Yes]  │
│  Timezone:    [ Asia/Kolkata   ▼ ]   │  • Approve L2/L3 Gates:    [✓ Yes]  │
│                                      │  • Manage Org Connectors:  [✓ Yes]  │
│               [ Save General Info ]  │                                     │
├──────────────────────────────────────┴─────────────────────────────────────┤
│  3. Platform Connectors & Redirects                                        │
│  ┌──────────────────────┐ ┌──────────────────────┐ ┌─────────────────────┐ │
│  │ ☁️ Salesforce        │ │ 🔷 Jira Cloud        │ │ 🐙 GitHub App       │ │
│  │ ● Connected (Sandbox)│ │ ● Connected          │ │ ○ Not Connected     │ │
│  │ Org: 00DNS00000...   │ │ Site: team.atlassian │ │ Slug: ams-code-eng  │ │
│  │ URL: 4cecloudlab7... │ │ User: admin@...      │ │                     │ │
│  │                      │ │                      │ │                     │ │
│  │ [Test] [Reconnect ↗] │ │ [Test] [Reconnect ↗] │ │ [Connect GitHub ↗]  │ │
│  └──────────────────────┘ └──────────────────────┘ └─────────────────────┘ │
├────────────────────────────────────────────────────────────────────────────┤
│  4. General Workspace Preferences                                          │
│  [x] Real-time SSE browser alerts     [x] Email approval notifications     │
│  Default Target Environment: (•) Sandbox   ( ) Production                  │
└────────────────────────────────────────────────────────────────────────────┘
```

### 4.2 Component & Service Architecture

1. **API Client Methods (`frontend/src/services/apiService.js`)**:
   - `getMyProfile()` -> `GET /profile/me`
   - `updateMyProfile(payload)` -> `PATCH /profile/me`
   - `getPlatformConnectors()` -> `GET /connectors`
   - `getSalesforceAuthUrl(env)` -> `GET /connectors/salesforce/authorize?env=${env}`
   - `getJiraAuthUrl()` -> `GET /connectors/jira/authorize`
   - `saveJiraTokenConnection(payload)` -> `POST /connectors/jira/token`
   - `testPlatformConnector(provider)` -> `POST /connectors/${provider}/test`
   - `disconnectPlatformConnector(provider)` -> `DELETE /connectors/${provider}`

2. **Frontend Components (`frontend/src/components/profile/` + `frontend/src/pages/`)**:
   - **`ProfileSettingsPage.jsx`** (or upgrade [`SpecialistProfilePage.jsx`](../frontend/src/pages/SpecialistProfilePage.jsx)):
     - Loads `getMyProfile()` and `getPlatformConnectors()` in parallel.
     - Reads URL query params (`?connected=salesforce&status=success` or `?error=...`) after OAuth redirect back to `/profile` and displays a success/error toast banner, then cleans URL query params with `useSearchParams`.
   - **`BasicInfoCard.jsx`**:
     - Form for `full_name`, `job_title`, `department`, `timezone` (with read-only `email` and `tenant_id` chips), submitting to `updateMyProfile`.
   - **`RoleAuthorityCard.jsx`**:
     - Read-only RBAC badge (`admin`, `approver`, `operator`, `viewer`), mapped Salesforce profile label, and a clear checklist of what tiers/actions this role can perform.
   - **`PlatformConnectorsSection.jsx` & `ConnectorCard.jsx`**:
     - Renders cards for **Salesforce** (with Sandbox/Production environment selector before redirect), **Jira Cloud** (with **Connect via Atlassian OAuth ↗** redirect button + optional **API Token** modal fallback), and **GitHub** (linking/reusing [`getGitHubSetupUrl`](../backend/app/api/v1/github_integration.py#L95) or navigating to `/integrations`).
     - Supports **Redirect flow** (`const { authorize_url } = await apiService.getSalesforceAuthUrl(env); window.location.href = authorize_url;`) or **Popup + polling** (matching [`GitHubIntegrationPage.jsx`](../frontend/src/pages/GitHubIntegrationPage.jsx)).
     - Includes **Test Connection** (spinner + live latency/status feedback) and **Disconnect** (confirmation modal).
   - **`GeneralPreferencesCard.jsx`**:
     - Toggles for SSE alerts, email digests, and default execution environment preference.

3. **Routing & Sidebar Integration**:
   - **[`frontend/src/App.jsx`](../frontend/src/App.jsx)**: Map `/profile` and `/settings/profile` to `ProfileSettingsPage`.
   - **[`frontend/src/components/shared/Sidebar.jsx`](../frontend/src/components/shared/Sidebar.jsx)**:
     - Wrap the bottom user profile block (`Alex Chen / L1 Support Engineer`) in `<NavLink to="/profile">` so clicking your profile in the sidebar opens Profile Settings.
     - Hydrate the sidebar name/role dynamically from `apiService.getMyProfile()` (falling back gracefully if not yet loaded).

---

## 5. Implementation Checklist & Prerequisites

### External Prerequisites (Before Testing OAuth Redirections)
1. **Salesforce Connected App**: Enable OAuth Settings in Salesforce Setup, add Callback URL (`{AMS_PUBLIC_URL}/api/v1/connectors/salesforce/callback`), enable scopes `Access the identity URL service (id)`, `Manage user data via APIs (api)`, and `Perform requests at any time (refresh_token)`.
2. **Atlassian OAuth 2.0 (3LO) App** *(optional if using Jira API Token)*: Register app in Atlassian Developer Console with Callback URL `{AMS_PUBLIC_URL}/api/v1/connectors/jira/callback` and Jira API scopes (`read:jira-work`, `write:jira-work`, `read:jira-user`, `offline_access`).

### Ordered Implementation Phases
- **Phase 1 — Backend Foundation**: Add `cryptography` dep, `crypto.py`, `UserProfileSetting` + `PlatformConnection` DB models, Alembic migration, and `CONNECTOR_ENCRYPTION_KEY` config.
- **Phase 2 — Profile & Connector APIs**: Implement `api/v1/profile.py` and `api/v1/connectors.py` (authorize, callback, token test, disconnect) and register routers in `main.py`.
- **Phase 3 — Service Dynamic Token Lookup**: Wire `salesforce_service.py` and `jira_service.py` to prefer DB-backed tenant tokens (with auto-refresh) and keep `.env` as fallback.
- **Phase 4 — Frontend Profile Settings UI**: Build `ProfileSettingsPage.jsx` + subcomponents, add `apiService.js` methods, wire `/profile` route in `App.jsx`, and make the Sidebar footer profile card clickable & dynamic.
- **Phase 5 — Verification**: Unit tests for token encryption, CSRF `state` validation, `/profile/me` PATCH boundaries, and end-to-end redirect test against Salesforce/Jira.
