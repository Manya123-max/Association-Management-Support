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

## Phase 2 — The connect flow (done, 24 December 2026)

An administrator signs in once to Salesforce and once to Jira, under
Profile > Connected Platforms. Tickets are then worked on in that org and site.

| Piece | Where |
|---|---|
| Signing in, checking, storing, renewing | `app/services/connector_oauth_service.py` |
| Endpoints | `app/api/v1/connectors.py` |
| Tests | `tests/test_connector_oauth.py` |

- **Administrators only**, and the sign-in must finish in the browser it began
  in. Otherwise a link could attach one company's org to another's workspace.
- **Checked before it is stored.** One read-only call must succeed, and lasting
  access must have been granted. A failed attempt leaves the old one in place.
- **One org, one customer.** Phase 3 finds the customer by their org.
- **Changing org or site discards plans that are still waiting**, because they
  were written for the old one. It is refused while a ticket is being worked on
  (checked on the server handling the request).
- **Renewed automatically.** If access is revoked, the card shows "Needs
  Reconnecting". A broken connection stops the work; it never falls back to the
  org in `.env`.

Setup on our side, once:

- Salesforce connected app: add the callback
  `<AMS_PUBLIC_URL>/api/v1/connectors/salesforce/callback` and the scopes `api`,
  `refresh_token` and `id`. It uses `SF_OAUTH_CLIENT_ID`, else `SF_CLIENT_ID`.
- Atlassian OAuth 2.0 (3LO) app: callback
  `<AMS_PUBLIC_URL>/api/v1/connectors/jira/callback`, then set
  `ATLASSIAN_CLIENT_ID` and `ATLASSIAN_CLIENT_SECRET`. Until then, Jira is
  connected with an API token.
- Set `CONNECTOR_ENCRYPTION_KEY`, the same on every machine that shares a
  database. Without it the key comes from `JWT_SECRET`, and a machine with a
  different one cannot use the stored connections.

GitHub installs are still assigned to the default tenant.

## Phase 3 — Sign-in finds the customer (done, 24 December 2026)

Everyone uses the same console address. Salesforce sign-in opens the workspace
whose connected org the person belongs to; email and password find it by the
account.

| Piece | Where |
|---|---|
| Org to workspace, creating and suspending customers | `app/services/identity/workspace_service.py` |
| Salesforce sign-in | `app/services/identity/salesforce_oauth_service.py` |
| One-time, browser-bound sign-in state (also used by Phase 2) | `app/core/oauth_state.py` |
| Command to add customers | `app/scripts/customers.py` |
| Tests | `tests/test_workspace_sign_in.py` |

- **An unknown org gets nothing**: no account and no workspace. If the org in
  `.env` cannot be reached, sign-in is refused, not allowed.
- **Portal and community users are refused.** They share the org's id.
- **An administrator reaches only their own workspace's accounts.** Before, the
  account id alone was enough.
- **Roles come from the person's own org.** If it cannot be read, roles stay as
  they are, so an administrator can still get in to reconnect it.
- **Disconnecting the org is refused** if no administrator has a password,
  because nobody could sign in afterwards.
- **Suspending a customer** ends their sessions, within 30 seconds on servers
  other than the one that handled it.
- **`AUTH_ALLOWED_EMAIL_DOMAINS` applies to the default workspace only.**

Adding a customer, on the server:

    docker exec -it cms_backend python -m app.scripts.customers create --name "Acme Corp" --admin-email pat@acme.com

It prints a starting password once. The administrator signs in, chooses their
own, and connects their org and Jira site. Their colleagues can then use Sign in
with Salesforce.

In production set `SF_OAUTH_LOGIN_URL=https://login.salesforce.com`. A customer
whose org only allows its own address can enter it on the sign-in page.

Still tied to the default workspace: new GitHub App installations, the Jira
webhook and the background scheduler. Password guesses are counted per server.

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
4. ~~Phase 2 and Phase 3~~ *(done)*
5. Phase 4 *(before the first external customer)*

More than one instance is now safe for approvals and runs, but see the end of
Phase 1b for what a second instance would not yet see.

## Decisions needed before coding

- ~~**Tenant identification.** Subdomain per customer, or org id alone?~~ Org id
  alone. One address for everyone, and one callback URL.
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
