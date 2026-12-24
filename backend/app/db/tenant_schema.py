"""
Upgrades a database created before ticket data had a tenant. Runs at startup and from Alembic.

Everything that already exists goes to the tenant that owns its Jira project, which until now has
always been the default tenant. It is one transaction: it either finishes or changes nothing.
"""
import logging

from sqlalchemy import text
from sqlalchemy.engine import Connection

logger = logging.getLogger("tenant_schema")
logger.setLevel(logging.INFO)

_LOCK_ID = 7_241_001  # any fixed number; keeps two starting servers from upgrading at once
_PROJECT_CHILDREN = ("project_config", "sync_state", "tickets", "project_repository_mappings")
_TICKET_CHILDREN = ("ticket_events", "attachments", "agent_runs", "approvals")
_NEW_COLUMN = ("project_config", "sync_state", "tickets") + _TICKET_CHILDREN


def add_tenant_to_ticket_data(conn: Connection) -> bool:
    """Returns True if the database was upgraded, False if there was nothing to do."""
    def run(sql: str) -> None:
        conn.execute(text(sql))

    run(f"SELECT pg_advisory_xact_lock({_LOCK_ID})")
    state = conn.execute(text("""
        SELECT to_regclass('tickets') IS NOT NULL,
               EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_schema = current_schema()
                         AND table_name = 'tickets' AND column_name = 'tenant_id')
    """)).one()
    if not state[0] or state[1]:
        return False  # a new database gets the right tables from the models

    logger.info("[Schema] Adding the tenant to stored ticket data...")

    # Links that identify a project or ticket by its key alone.
    for table, name in conn.execute(text("""
        SELECT conrelid::regclass::text, quote_ident(conname) FROM pg_constraint
        WHERE contype = 'f' AND (
            confrelid = 'tickets'::regclass
            OR (confrelid = 'projects'::regclass AND conrelid::regclass::text = ANY(:children))
        )
    """), {"children": list(_PROJECT_CHILDREN)}).all():
        run(f"ALTER TABLE {table} DROP CONSTRAINT {name}")

    for table in _NEW_COLUMN:
        run(f"ALTER TABLE {table} ADD COLUMN tenant_id VARCHAR(64)")
    for table in ("project_config", "sync_state", "tickets"):
        run(f"UPDATE {table} c SET tenant_id = p.tenant_id FROM projects p "
            f"WHERE p.jira_project_key = c.jira_project_key")
    for table in _TICKET_CHILDREN:
        run(f"UPDATE {table} c SET tenant_id = t.tenant_id FROM tickets t WHERE t.id = c.ticket_id")
    for table in _NEW_COLUMN:
        run(f"ALTER TABLE {table} ALTER COLUMN tenant_id SET NOT NULL")
        run(f"ALTER TABLE {table} ADD FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE")

    for index in ("ix_projects_jira_project_key", "ix_project_config_jira_project_key"):
        run(f"DROP INDEX IF EXISTS {index}")
    run("ALTER TABLE projects DROP CONSTRAINT IF EXISTS projects_jira_project_key_key")
    run("ALTER TABLE project_config DROP CONSTRAINT IF EXISTS project_config_jira_project_key_key")
    run("CREATE INDEX ix_projects_jira_project_key ON projects (jira_project_key)")
    run("CREATE INDEX ix_project_config_jira_project_key ON project_config (jira_project_key)")
    run("ALTER TABLE projects ADD CONSTRAINT uq_projects_tenant_key UNIQUE (tenant_id, jira_project_key)")
    run("ALTER TABLE project_config ADD CONSTRAINT uq_project_config_tenant_key UNIQUE (tenant_id, jira_project_key)")

    for table, key in (("tickets", "id"), ("attachments", "id"), ("sync_state", "jira_project_key")):
        name = conn.execute(text(
            "SELECT quote_ident(conname) FROM pg_constraint WHERE contype = 'p' AND conrelid = CAST(:t AS regclass)"
        ), {"t": table}).scalar_one()
        run(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
        run(f"ALTER TABLE {table} ADD CONSTRAINT {table}_pkey PRIMARY KEY ({key}, tenant_id)")
    for table in ("project_config", "ticket_events", "agent_runs", "approvals"):
        run(f"CREATE INDEX ix_{table}_tenant_id ON {table} (tenant_id)")

    for table in _PROJECT_CHILDREN:
        run(f"ALTER TABLE {table} ADD FOREIGN KEY (tenant_id, jira_project_key) "
            f"REFERENCES projects (tenant_id, jira_project_key) ON DELETE CASCADE")
    for table in _TICKET_CHILDREN:
        run(f"ALTER TABLE {table} ADD FOREIGN KEY (tenant_id, ticket_id) "
            f"REFERENCES tickets (tenant_id, id) ON DELETE CASCADE")
    logger.info("[Schema] Ticket data now belongs to a tenant.")
    return True
