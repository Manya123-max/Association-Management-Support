# Per-User Source System Scoping Design (Jira & Salesforce)

> **Status:** Architecture Design Only (Not Implemented — Deferred per Phase 3 Plan)

## 1. Problem Statement
ResolveNow currently queries Jira and Salesforce using **shared tenant-level service credentials** (`jira_service` / `salesforce_service` populated from `PlatformConnection` or environment variables). Because PostgreSQL `tickets` and live API endpoints (`/tickets`, `/mcp/execute`, `/salesforce/*`) do not filter by the signed-in console user's own source permissions:
- A signed-in user with `viewer` or `operator` role in ResolveNow can read Jira issues from projects they cannot access in Jira.
- A signed-in user can view Salesforce records, fields, or debug logs via agent outputs or `/mcp/execute` that their own Salesforce `Profile`, `PermissionSet`, `UserRole`, or Sharing Rules would deny.

---

## 2. Identity Prerequisite
Every console account (`users`) must carry verified source identities in `user_identities`:
- **Salesforce identity**: `provider = "salesforce"`, `provider_user_id` (18-char `005...`), `provider_org_id` pinned to `PlatformConnection.external_org_id`, plus encrypted per-user OAuth `access_token` / `refresh_token`.
- **Jira identity**: `provider = "jira"`, `provider_user_id` (Atlassian `accountId`), plus encrypted per-user 3LO OAuth token (or cached project/issue permission bitmap where user-delegated OAuth is unavailable).

---

## 3. Target Enforcement Design

### A. Jira Scoping (Per-User Project & Issue Visibility)
1. **User-Delegated Queries (Preferred):**
   - For interactive API calls (`GET /tickets`, `GET /tickets/{key}`, `GET /tickets/{key}/attachments`), query Jira or validate access using the signed-in user's own Atlassian 3LO OAuth token rather than the service token.
2. **DB Queue Filtering (`GET /tickets`, `GET /tickets/{key}`):**
   - Maintain a short-TTL `(tenant_id, user_id, jira_project_key)` permission cache populated from Jira `/rest/api/3/project/search?action=browse` (and `/rest/api/3/mypermissions?permissions=BROWSE_PROJECTS&projectKey=...`) evaluated under the user's Jira token.
   - Restrict SQL queries on `Ticket` with `.where(Ticket.jira_project_key.in_(user_browsable_projects))`.
   - For Jira issues using issue-level security schemes (`fields.security`), store the `security_level_id` during sync and check `/rest/api/3/issue/{key}?fields=id` under the user's token (or cache user-visible issue keys) before returning details or guides.
3. **Fail-Closed Rule:** If a signed-in user has no linked Jira identity/token, deny live Jira reads (`[]` in queue / `403` on direct issue lookup) instead of falling back to platform-wide credentials.

### B. Salesforce Scoping (OLS / FLS / Record Sharing)
1. **User-Delegated OAuth Token + `WITH USER_MODE`:**
   - When executing interactive Salesforce queries on behalf of a console user (`/mcp/execute` SOQL, schema lookups, debug-log inspection, ticket context enrichment), instantiate a short-lived user-scoped `Salesforce` session from that user's `UserIdentity` OAuth token (validated against the pinned `external_org_id`).
   - Append `WITH USER_MODE` to interactive SOQL queries so Salesforce natively enforces **Object-Level Security (OLS)**, **Field-Level Security (FLS)**, and **Org-Wide Defaults / Sharing Rules / Role Hierarchy**.
2. **Fallback Sharing & FLS Pre-Check (When App Runs Async Coordinator):**
   - Before displaying pre-fetched Salesforce records on a ticket/plan to a user without a live user token:
     - Check record access via `SELECT RecordId, HasReadAccess, HasEditAccess FROM UserRecordAccess WHERE UserId = :sf_user_id AND RecordId IN :record_ids`.
     - Strip non-readable fields according to `FieldPermissions` for the user's `ProfileId` and assigned `PermissionSetIds`.
3. **Role Hierarchy Alignment for Approvals:**
   - Approval visibility and decision routes (`/approvals`, `/notifications`) continue using `UserRole` / `ManagerId` + explicit `ApprovalRecipient` rows rather than granting platform-wide visibility.

### C. Background Agent Execution Boundary
- Background webhook/scheduler runs still need a scoped integration service account to triage newly arrived tickets, **but** any data persisted to `AgentRun`, `GuideCache`, or `Ticket` remains invisible in user-facing APIs unless the caller passes both Jira issue visibility and Salesforce record/field access checks.
- Store only minimal redacted identifiers in shared notification summaries until the viewer opens the ticket and passes source-scope verification.

---

## 4. Incremental Rollout Plan
1. Persist per-user encrypted Jira/Salesforce OAuth tokens on `user_identities` (with `kms`/Fernet encryption and pinned `provider_org_id`).
2. Add a request-scoped `UserSourceScope` FastAPI dependency resolving `browsable_jira_projects` and `sf_user_session`.
3. Gate `GET /tickets`, `GET /tickets/{key}`, and `/mcp/execute` behind `UserSourceScope`, logging audit warnings first in shadow mode before enforcing fail-closed HTTP `403`.
4. Add cross-user isolation tests proving User A cannot view User B's restricted Jira project or Salesforce records.
