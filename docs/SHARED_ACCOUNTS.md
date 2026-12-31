# The same login on every PC

Each PC runs its own copy of the console with its own database, so an account made on one PC does not
exist on the others. Shared accounts fix that without sharing anything else.

| Shared | Stays on each PC |
|---|---|
| Email, name and password (scrambled) | Tickets, plans, approvals and files |
| Role chosen by an administrator, active or deactivated | Salesforce, Jira and GitHub connections |
| Company names, and whether a company is paused | Roles worked out from the connected Salesforce or Jira |

To share tickets as well, use one database for everything instead: see [shared-database.md](shared-database.md).

## Set it up

1. **Create an empty Postgres database online**, for example on Neon, and copy its connection string. The
   connection is always encrypted and the server's certificate is checked, so the host needs a publicly
   trusted certificate.
2. **On the PC whose accounts everyone should use**, add this to `.env`, then recreate the backend container
   (a plain restart does not read `.env` again):

   ```
   SHARED_ACCOUNTS_DATABASE_URL=postgresql://user:password@host/database?sslmode=require
   ```

3. **On that same PC, share the existing accounts once.** The first command only lists them:

   ```powershell
   docker exec cms_backend python -m app.services.identity.share_accounts --dry-run
   docker exec cms_backend python -m app.services.identity.share_accounts
   ```

4. **On every other PC**, get this version of the code, add the same line to `.env` and recreate the backend.

Everyone can then sign in with the same email and password. Accounts created later, on any PC, are shared
automatically.

## How it behaves

- **Same address on two PCs:** the account shared first wins, so do step 3 before the other PCs join. An
  account that belongs to a different company on a PC is left alone there.
- **Changes** to a password, role or active state are used at the next sign-in anywhere, and reach people
  already signed in within about a minute of someone using that PC.
- **If the shared database is down**, people still sign in with the last copy on their PC, but accounts
  cannot be created or changed until it is back.
- **Roles:** someone whose role comes from Salesforce or Jira may be an operator on a PC without that
  connection. Choose their role in **Console Accounts** to make it the same everywhere.
- **To remove someone, deactivate them.** Deleting their row leaves the copies on each PC working.

## Who may have the address

Whoever has the connection string can change any shared account, including making themselves an
administrator on every PC. Give it only to people trusted with that, never by git or email, and never to
customers. For customers, run one hosted console instead.
