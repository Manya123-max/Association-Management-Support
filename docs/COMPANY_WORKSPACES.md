# Company workspaces

Several companies share one installation. Each one sees only its own tickets, people, Jira and Salesforce.

## How a company's data is kept apart

| What | Where | How it is separated |
| :--- | :--- | :--- |
| Tickets, runs, plans, approvals, notifications, guides, benchmarks | One Postgres schema per company | `public` holds the first company (`tenant_default`). Others use `co_<name>`, with the same tables. |
| Accounts, connections, companies, GitHub installations, outgoing email | Shared tables listed in `SHARED_TABLES` | A `tenant_id` column. |
| Credentials, caches, state in memory | `PerTenant` in `app/core/tenant_context.py` | One service object per company. |
| Files | `backend/data/companies/<id>/` | One folder per company. The first company keeps the original paths. |
| Queue, locks, live events | Redis | The company is part of every task, lock name and event. |

The current company comes from the signed-in account, the queued task or the signed link, never from a request
parameter. **Database or service work with no company set raises an error** rather than using the first company.

## Rules when changing the code

- New background loops, webhooks and public endpoints must set a company with `tenant_scope()` or `set_current_tenant()`.
- `asyncio.to_thread` and `create_task` keep the company. `run_in_executor` and `threading.Thread` do not.
- Wrap a service that remembers anything between calls in `PerTenant`.
- Read `.env` logins only for the first company (`is_default_tenant()`).
- A new table belongs to each company unless it is added to `SHARED_TABLES`, and then it needs a `tenant_id`.
- Migrations run for `public` and then once per company. Skip changes to shared tables when `is_company_migration()` is true.
- `tests/test_company_isolation.py` runs without a default company. Add to it when adding an endpoint or service.

## Managing companies

Administrators of the first company run the platform. They add companies on the **Companies** page, which creates the
storage and the first administrator. That administrator adds their own team under **Console Accounts** and connects
Jira and Salesforce under **Profile Settings**. An email address can belong to only one company.

## Signing in with Salesforce

The org a person comes from decides their company. Only a company's **default** org counts, because whoever runs a side
sandbox could give a user there an administrator's email address. The person still needs an account in that company.
Sandboxes use `/api/v1/auth/salesforce/start?sandbox=true`.

## Linking GitHub

An installation number does not prove who owns it, and it opens that account's code. The person linking it signs in to
GitHub (`github_link_service.py`), and only their own account or organizations where they are an active owner are
offered. An installation belongs to one company. The GitHub token is revoked straight after the check and never stored.
Every endpoint that links an installation must call `require_may_link()` or use a confirmed choice.

## Not available to other companies yet

- Jira webhooks: `/api/v1/webhooks/jira` uses the `.env` secret, so it serves the first company. Others get new tickets when the queue is refreshed.
- Confluence and the knowledge base of past tickets, which contain the first company's data.
