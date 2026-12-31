# Sharing one database across the team

Accounts created in **Console Accounts** are rows in Postgres. By default each
person's `docker compose up` starts their own Postgres, so those accounts exist
only on the machine that created them. Pointing everyone at one database makes
accounts — and tickets, approvals and agent runs — shared.

To share only the logins and keep tickets separate, see [SHARED_ACCOUNTS.md](SHARED_ACCOUNTS.md).

## 1. Create a database everyone can reach

Any managed Postgres 16 works. Neon and Supabase both have a free tier that is
enough for a small team. Copy the connection string it gives you.

Your local Postgres cannot be used for this: compose binds it to
`127.0.0.1:5434` so it is not reachable from other machines, and that is
deliberate.

## 2. Move the existing data across — once

Run this from the machine whose data you want to keep, **before** anyone
switches over. It overwrites matching tables at the destination.

```powershell
.\scripts\copy-db-to-shared.ps1 -Target "postgresql://user:pass@host/db?sslmode=require"
```

### Pooled or direct?

Neon gives two host names. The pooled one has `-pooler` in it and runs PgBouncer
in transaction mode, which collides with the prepared statements asyncpg creates.
The code detects a `-pooler` host and turns the statement cache off automatically,
so either works, but the **direct** host (no `-pooler`) is the simpler choice for
a handful of developers.

## 3. Point each machine at it

In `.env` on **every** machine, including yours:

```
DATABASE_URL=postgresql+asyncpg://user:pass@host/db?sslmode=require
```

Then restart the backend. `docker compose restart` is not enough — it reuses the
environment captured when the container was created:

```powershell
docker compose up -d --no-deps cms-backend
```

The schema is created automatically on first start, so a brand-new empty
database needs no preparation.

## What your colleagues need

1. The repository
2. A copy of `.env` — it is gitignored and holds live credentials, so hand it
   over through something other than git or email
3. Docker Desktop

They then run `docker compose up -d` and sign in with any account in the shared
database, or with **Sign in with Salesforce** if they have a login in the
connected org.

## Trade-offs worth knowing

- **No isolation.** Everyone reads and writes the same tickets, approvals and
  runs. One person testing a resolution acts against the live Salesforce org and
  Jira, and the others see it.
- **Connection limits.** Free tiers cap total connections. Each console opens up
  to `DB_POOL_SIZE + DB_MAX_OVERFLOW`. With several people, lower both.
- **It is now a single point of failure.** If the hosted database is down,
  nobody's console works, not just one person's.

If you want per-developer isolation instead, leave `DATABASE_URL` unset and have
people sign in with Salesforce, which needs no shared accounts at all.
