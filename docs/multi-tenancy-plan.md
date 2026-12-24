# Multi-tenant Salesforce and Jira — implementation plan

Written 23 December 2026. Everything in "What already exists" was read from the
working tree and the running containers, not from documentation.

## The question this answers

In production we cannot ship one Salesforce client id and secret that acts on
every customer's org. What has to change?

Short answer: **the client id stays, the tokens become per-tenant.** A Connected
App's consumer key is global to Salesforce — it is not tied to the org that
created it. Your own integration proves this today: it authenticates against
`4cecloudlab7-dev-ed` using an app defined in a different org entirely. What
cannot be shared is the *authorisation* each customer grants.

## What already exists

More than expected. The data model is largely right.

| Piece | State |
|---|---|
| `tenants` table | exists, one row: `tenant_default` |
| `PlatformConnection` model | exists, correct shape |
| `app/core/crypto.py` | Fernet encryption, `CONNECTOR_ENCRYPTION_KEY` |
| `app/api/v1/connectors.py` | OAuth connect endpoints |
| Token refresh writing back to the DB | implemented in `salesforce_service.py:107-126` |
| `GitHubInstallation` | fully per-tenant — the pattern to copy |

`PlatformConnection` already carries `tenant_id`, `user_id`, `provider`,
`environment`, `instance_url`, `external_org_id`, `encrypted_access_token`,
`encrypted_refresh_token`, `token_expires_at` and `scopes`. That is the right
set of columns. No schema redesign is needed.

The table currently holds **0 rows**, so none of this is exercised.

## The core problem

*Fixed by Phase 1 on 24 December 2026. Kept to explain why the design changed.*

`salesforce_service` and `jira_service` are **module-level singletons with
mutable tenant state**:

```python
# app/services/salesforce_service.py
self._runtime_tenant_id: str = "tenant_default"   # line 31
...
self._runtime_tenant_id = tenant_id or "tenant_default"   # line 48
salesforce_service = SalesforceService()                  # line 1955
```

`connectors.py` calls that setter whenever anyone connects or disconnects an
account, and it changes the one client the whole process shares. It has only
been harmless because every account so far belongs to `tenant_default`.

The moment two tenants exist, this is a **cross-tenant data leak**, not merely a
limitation. Request A sets the tenant to customer X; request B sets it to
customer Y a millisecond later; request A then reads customer Y's connection and
writes to customer Y's org. There is one process-wide client and no isolation.

This is the single most important thing to fix, and it must be fixed *before*
a second tenant is created, not after.

## Target design

```
Sign-in            one Connected App, any org
                   organization_id -> tenant lookup

Integration        one Connected App, per-tenant refresh token
                   token resolved per request, never cached globally

Jira               one OAuth 3LO app, per-tenant refresh token

GitHub             unchanged - already per-tenant
```

## Phase 1 — Request-scoped clients (done, 24 December 2026)

`salesforce_service` and `jira_service` keep their names, but each now forwards
to a separate client for the current tenant. The ~300 places that import them
did not have to change.

| Piece | Where |
|---|---|
| Which tenant the current work belongs to | `app/core/tenant_context.py` |
| One client per tenant behind the shared name | `app/core/tenant_client.py` |
| Loading a tenant's stored credentials | `app/services/tenant_connection_service.py` |
| Blocking calls moved to worker threads | `app/core/blocking.py` |
| Tests | `tests/test_tenant_isolation.py` |

Rules the code now enforces:

- **The tenant comes from the entry point.** The signed-in account for a
  request, the tenant recorded on a queued job, the approval itself for an
  emailed link. `_runtime_tenant_id` and its Jira twin are gone.
- **No tenant, no client.** Work without a tenant is refused, not treated as
  the default. New background jobs and scripts must use `tenant_session(...)`.
- **The `.env` credentials belong to `tenant_default` only.** Any other tenant
  that has not connected its own org has no org.
- **Changes reach other instances within 30 seconds**, because each one
  re-reads `platform_connections` that often.

97 blocking Salesforce calls inside async code now run in worker threads. One
is left: `ticket_classifier.py` plans an uploaded workbook from a non-async
function, which can still read Salesforce on the event loop.

## Phase 1b — Tenant on stored ticket data (done, 24 December 2026)

Two customers can now both have a `KAN-1` without sharing anything.

| Piece | Where |
|---|---|
| Limits every ORM query to the current tenant | `app/db/tenant_scope.py` |
| Upgrades an existing database, at startup | `app/db/tenant_schema.py` |
| Moves the old JSON files into Postgres, once | `app/db/json_state_import.py` |
| Tests | `tests/test_tenant_ticket_data.py` |

- **Projects, tickets, attachments, runs, approvals and sync state** carry a
  `tenant_id`, and foreign keys include it, so the database itself rejects a
  ticket that points at another tenant's project.
- **Staged plans, approvals, run history and notifications** moved from JSON
  files to the tables `staged_plans`, `plan_approvals`, `agent_run_log` and
  `console_notifications`. The old files are kept as `<name>.json.migrated`.
- **Live events** go only to the same tenant's open consoles.
- **A new model for tenant data must inherit `TenantOwned`.** Reads, updates and
  deletes are then limited automatically. Raw SQL is not covered.
- **Everyone on a shared database must update together.** The upgrade changes
  primary keys, and older code cannot save synced tickets afterwards.
- **There is no automatic downgrade.** Restore a backup instead.

Tests now create and drop their own database (`cms_pytest_<pid>`) on the local
Postgres, and never use `DATABASE_URL`.

Still in files on one machine: uploaded effort-benchmark sheets and their
predictions, and the resolution memory. They are separated by tenant, but a
second instance would not see them. Live events are also sent only by the
instance where they happen.

Also still tied to the default tenant: the Jira webhook (one shared secret), the
background scheduler (its search names project `KAN`), and new GitHub App
installations.

## Phase 2 — The connect flow

Per provider, a customer admin authorises once.

1. "Connect your Salesforce" in the console starts OAuth against the customer's
   own My Domain, requesting `refresh_token` in addition to the identity scopes.
2. On callback, store a `PlatformConnection` row: tenant, provider, the
   encrypted refresh token, `instance_url`, `external_org_id`.
3. Verify immediately — one read-only call — and record `last_verified_at`.
   A connection that has never been proven to work should not be shown as
   connected.
4. Show connection state per provider in the console, with a reconnect path for
   a revoked or expired token.

Restrict this to admins. Granting the platform write access to a production
Salesforce org is not an operator-level action.

## Phase 3 — Sign-in maps org to tenant

`salesforce_oauth_service.py:122` currently rejects any sign-in from an
organization other than the single connected one. Correct today; in production
it would reject every customer.

1. Look up the tenant by `organization_id` from the identity response.
2. No match: refuse, and do not create an account. Self-signup must mean
   "anyone in a *known* org", never "anyone with a Salesforce login".
3. Keep role derivation per tenant, so a System Administrator at customer X is
   not an admin at customer Y.

The existing `_same_org` 15/18-character comparison stays — it is still needed,
just against the matched tenant rather than a global.

## Phase 4 — Production hardening

- **Callback URL** must be HTTPS on a real domain. `http://localhost:3001` works
  only because Salesforce exempts localhost.
- **`CONNECTOR_ENCRYPTION_KEY`** must come from a secrets manager, not `.env`,
  and must differ per environment. Losing it means every stored token is
  unreadable and every customer must reconnect.
- **Key rotation**: decide now how a token is re-encrypted under a new key, or
  accept that rotation forces a mass reconnect.
- **Revocation**: a customer disconnecting must revoke at the provider, not just
  delete the row.

## Sequencing against AWS deployment

Phase 1 is a prerequisite for horizontal scaling regardless of multi-tenancy,
because process-wide mutable state breaks the moment there is more than one
task. It sits alongside the other scale-out blocker already identified: the
approvals, run history and notifications that were kept in JSON files. Both are
now fixed.

Suggested order:

1. Phase 1 request-scoped clients + async Salesforce calls *(done)*
2. ~~Phase 1b: JSON-file state into Postgres, with a tenant on it~~ *(done)*
3. Deploy to AWS single-tenant, prove it under load
4. Phases 2 and 3 *(adds customers)*
5. Phase 4 *(before the first external customer)*

More than one instance is now safe for approvals and runs, but see the end of
Phase 1b for what a second instance would not yet see.

## Decisions needed before coding

- **Tenant identification.** Subdomain per customer, or org id alone? This
  affects the callback URL and the sign-in lookup.
- **One Jira app or per-customer?** Atlassian 3LO allows one app across sites,
  same as Salesforce, but distribution requires review if it goes public.
- **Sandbox and production orgs for the same customer.** `PlatformConnection`
  has an `environment` column but no uniqueness rule — decide whether one tenant
  may hold two Salesforce connections, and which the agent uses.

## What not to do

- **Do not give each customer their own Connected App.** You would own a
  credential per customer with no benefit; the consumer key is not what isolates
  them, the token is.
- **Do not try to extend client credentials.** That flow needs an app with a Run
  As user inside each org, which you cannot create in a customer's org.
- **Do not store tokens unencrypted "for now".** `crypto.py` already exists;
  there is no shortcut worth taking.

## Known smaller issues found while writing this

- `requirements.txt` pins `cryptography>=42.0.0` twice, on lines 21 and 25.
- `app/db/session.py:15` falls back to the real Postgres password as a hardcoded
  default when the environment variable is missing.
- Several endpoints hardcode `environment="sandbox"` and treat the caller as
  their own approver, which bypasses production policy gates. This becomes a
  cross-tenant issue once there is more than one customer.
