import logging
import re
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional
from sqlalchemy import select, func, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.session import AsyncSessionLocal
from app.models.db_models import Project, Ticket, TicketEvent, Attachment, SyncState, utc_now
from app.services.jira_service import jira_service

logger = logging.getLogger("jira_sync_service")
logger.setLevel(logging.INFO)

def parse_iso_datetime(dt_str: Optional[str]) -> datetime:
    """Safely parse Jira ISO-8601 timestamps into UTC datetime objects."""
    if not dt_str:
        return datetime.now(timezone.utc)
    try:
        # Normalize timezone offsets e.g. +0530 to +05:30
        cleaned = dt_str.replace("Z", "+00:00")
        if re.search(r"[+-]\d{4}$", cleaned):
            cleaned = cleaned[:-2] + ":" + cleaned[-2:]
        return datetime.fromisoformat(cleaned).astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)

def extract_adf_text(content_obj: Any) -> str:
    """Extract plain text from Atlassian Document Format (ADF) via centralized parser."""
    return jira_service.parse_adf_text(content_obj)

def extract_salesforce_refs(text: str, comments: List[Dict[str, Any]]) -> (Optional[str], Optional[str]):
    """Extract Salesforce Case ID (e.g., 500NS...) and URL from text/comments."""
    combined = text or ""
    for c in comments:
        body = extract_adf_text(c.get("body"))
        combined += "\n" + body

    sf_id = None
    sf_url = None

    id_match = re.search(r"(500[A-Za-z0-9]{12,15}|01I[A-Za-z0-9]{12,15}|a04[A-Za-z0-9]{12,15}|001[A-Za-z0-9]{12,15})", combined)
    if id_match:
        sf_id = id_match.group(1)

    url_match = re.search(r"(https://[a-zA-Z0-9\.-]+\.salesforce\.com/lightning/[^\s\)\n]+|https://[a-zA-Z0-9\.-]+\.trailblaze\.my\.salesforce\.com/[^\s\)\n]+)", combined)
    if url_match:
        sf_url = url_match.group(1)

    return sf_id, sf_url

class JiraSyncService:
    """
    Deterministic Ticket Sync Engine using Jira REST API / MCP tools.
    Supports Initial Backfill, Incremental Sync, and Idempotent DB Upsert.
    Enforces Hard Rule: Only enabled projects (enabled=True) are synced.
    """

    def parse_issue_payload(self, issue: Dict[str, Any]) -> Dict[str, Any]:
        """Map raw Jira REST API / MCP issue payload to database dictionary schema."""
        key = issue.get("key", "").upper()
        jira_id = str(issue.get("id", key))
        fields = issue.get("fields", {})

        proj_dict = fields.get("project", {})
        proj_key = (proj_dict.get("key") or key.split("-")[0]).upper()

        summary = fields.get("summary") or f"Jira Issue {key}"
        description = extract_adf_text(fields.get("description"))

        status_obj = fields.get("status") or {}
        status_name = status_obj.get("name", "Open") if isinstance(status_obj, dict) else (str(status_obj) if status_obj else "Open")
        status_cat = (status_obj.get("statusCategory") or {}).get("key", "to_do") if isinstance(status_obj, dict) else "to_do"

        priority_obj = fields.get("priority") or {}
        priority_name = priority_obj.get("name", "Medium") if isinstance(priority_obj, dict) else (str(priority_obj) if priority_obj else "Medium")
        if not priority_name or priority_name == "None":
            priority_name = "Medium"

        type_obj = fields.get("issuetype") or {}
        type_name = type_obj.get("name", "Task") if isinstance(type_obj, dict) else (str(type_obj) if type_obj else "Task")
        if not type_name or type_name == "None":
            type_name = "Task"

        assignee_obj = fields.get("assignee") or {}
        assignee_name = assignee_obj.get("displayName", "Unassigned") if isinstance(assignee_obj, dict) else "Unassigned"

        reporter_obj = fields.get("reporter") or {}
        reporter_name = reporter_obj.get("displayName", "Jira User") if isinstance(reporter_obj, dict) else "Jira User"

        created_at = parse_iso_datetime(fields.get("created"))
        updated_at = parse_iso_datetime(fields.get("updated"))

        is_resolved_status = status_name.lower() in ["resolved", "done", "closed"]
        comments = fields.get("comment", {}).get("comments", []) if isinstance(fields.get("comment"), dict) else []
        sf_id, sf_url = extract_salesforce_refs(description, comments if is_resolved_status else [])

        return {
            "id": key,
            "jira_issue_id": jira_id,
            "jira_project_key": proj_key,
            "summary": summary,
            "description": description,
            "status": status_name,
            "status_category": status_cat,
            "priority": priority_name,
            "issue_type": type_name,
            "reporter_display_name": reporter_name,
            "assignee_display_name": assignee_name,
            "salesforce_case_id": sf_id,
            "salesforce_url": sf_url,
            "jira_created_at": created_at,
            "jira_updated_at": updated_at,
            "raw_jira_fields": {
                "customfields": {k: v for k, v in fields.items() if k.startswith("customfield_") and v is not None}
            }
        }

    async def _classify_parsed_ticket(self, parsed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Compute deterministic/AI ticket classification at sync time to persist alongside Jira fields."""
        try:
            from app.services.agents.ticket_classifier import ticket_classifier

            t_dict = {
                "id": parsed.get("id"),
                "key": parsed.get("id"),
                "summary": parsed.get("summary") or "",
                "description": parsed.get("description") or "",
                "priority": parsed.get("priority") or "Medium",
                "fields": {
                    "summary": parsed.get("summary") or "",
                    "description": parsed.get("description") or "",
                    "priority": {"name": parsed.get("priority") or "Medium"},
                },
            }
            res = await ticket_classifier.classify(t_dict, project_id_hint=parsed.get("jira_project_key"))
            return {
                "cluster_id": res.cluster_id or 1,
                "cluster_name": res.cluster_name or "Cluster 1: Identity, Access & User Lifecycle",
                "specialist_agent": res.specialist_agent or "IdentityAccessAgent",
                "tier": res.tier or "L1",
                "execution_mode": res.execution_mode or "AUTONOMOUS_L1",
                "subtype": getattr(res, "subtype", "general_operational"),
                "sub_cluster_name": getattr(res, "sub_cluster_name", None),
                "decision_explanation": res.decision_explanation or "",
                "basis_breakdown": res.basis_breakdown.dict() if getattr(res, "basis_breakdown", None) else {},
            }
        except Exception as e:
            logger.debug(f"[JiraSync] Sync-time classification skipped for {parsed.get('id')}: {e}")
            return None

    async def _upsert_issues(
        self,
        session: AsyncSession,
        issues: List[Dict[str, Any]],
        include_attachments: bool = False,
        latest_cursor: Optional[datetime] = None,
    ) -> tuple[int, Optional[datetime]]:
        """Upsert Jira issues into Ticket rows, restoring any previously soft-deleted tickets."""
        synced = 0
        for raw_issue in issues:
            parsed = self.parse_issue_payload(raw_issue)
            if not parsed.get("id"):
                continue

            raw_fields = dict(parsed.get("raw_jira_fields") or {})
            classification = await self._classify_parsed_ticket(parsed)
            if classification:
                raw_fields["classification"] = classification
            parsed["raw_jira_fields"] = raw_fields

            ticket_stmt = pg_insert(Ticket).values(
                id=parsed["id"],
                jira_issue_id=parsed["jira_issue_id"],
                jira_project_key=parsed["jira_project_key"],
                summary=parsed["summary"],
                description=parsed["description"],
                status=parsed["status"],
                status_category=parsed["status_category"],
                priority=parsed["priority"],
                issue_type=parsed["issue_type"],
                reporter_display_name=parsed["reporter_display_name"],
                assignee_display_name=parsed["assignee_display_name"],
                salesforce_case_id=parsed["salesforce_case_id"],
                salesforce_url=parsed["salesforce_url"],
                jira_created_at=parsed["jira_created_at"],
                jira_updated_at=parsed["jira_updated_at"],
                synced_at=utc_now(),
                is_deleted=False,
                deleted_at=None,
                raw_jira_fields=parsed["raw_jira_fields"],
            ).on_conflict_do_update(
                index_elements=["id"],
                set_={
                    "summary": parsed["summary"],
                    "description": parsed["description"],
                    "status": parsed["status"],
                    "status_category": parsed["status_category"],
                    "priority": parsed["priority"],
                    "assignee_display_name": parsed["assignee_display_name"],
                    "salesforce_case_id": parsed["salesforce_case_id"],
                    "salesforce_url": parsed["salesforce_url"],
                    "jira_updated_at": parsed["jira_updated_at"],
                    "synced_at": utc_now(),
                    "is_deleted": False,
                    "deleted_at": None,
                    "raw_jira_fields": parsed["raw_jira_fields"],
                },
            )
            await session.execute(ticket_stmt)

            if include_attachments:
                raw_attachments = raw_issue.get("fields", {}).get("attachment", [])
                for att in raw_attachments:
                    att_id = str(att.get("id"))
                    if att_id:
                        att_stmt = pg_insert(Attachment).values(
                            id=att_id,
                            ticket_id=parsed["id"],
                            filename=att.get("filename", "file"),
                            mime_type=att.get("mimeType"),
                            size_bytes=att.get("size", 0),
                            content_url=att.get("content"),
                        ).on_conflict_do_nothing(index_elements=["id"])
                        await session.execute(att_stmt)

            synced += 1
            if not latest_cursor or parsed["jira_updated_at"] > latest_cursor:
                latest_cursor = parsed["jira_updated_at"]

        return synced, latest_cursor

    async def _reconcile_soft_deleted(
        self,
        session: AsyncSession,
        project_key: str,
        live_ticket_ids: set[str],
    ) -> int:
        """
        Mark active DB tickets missing from a complete live Jira response as soft-deleted.
        Never marks anything deleted when live_ticket_ids is empty.
        """
        if not live_ticket_ids:
            logger.warning(
                f"[Sync Reconciliation] Skipping soft-delete reconciliation for project '{project_key}': empty live response."
            )
            return 0

        db_tickets_stmt = select(Ticket.id).where(
            Ticket.jira_project_key == project_key,
            Ticket.is_deleted.is_(False),
        )
        db_res = await session.execute(db_tickets_stmt)
        db_ticket_ids = set(db_res.scalars().all())
        stale_ids = db_ticket_ids - live_ticket_ids
        if stale_ids:
            logger.info(
                f"[Sync Reconciliation] Marking {len(stale_ids)} tickets deleted for project '{project_key}': {stale_ids}"
            )
            await session.execute(
                update(Ticket)
                .where(Ticket.id.in_(stale_ids), Ticket.is_deleted.is_(False))
                .values(is_deleted=True, deleted_at=utc_now())
            )
        return len(stale_ids)

    async def backfill_project(self, session: AsyncSession, project_key: str) -> Dict[str, Any]:
        """Perform full backfill ingestion of all tickets for an enabled Jira project."""
        key = project_key.upper().strip()
        stmt = select(Project).where(Project.jira_project_key == key)
        res = await session.execute(stmt)
        proj = res.scalar_one_or_none()

        if not proj:
            raise ValueError(f"Project '{key}' does not exist in database.")
        if not proj.enabled:
            logger.warning(f"Skipping backfill for disabled project '{key}'.")
            return {"success": False, "reason": "Project is disabled (read-only discovery mode)."}

        logger.info(f"Starting initial backfill for enabled project '{key}'...")

        # Update sync_state status
        sync_st_stmt = select(SyncState).where(SyncState.jira_project_key == key)
        sync_res = await session.execute(sync_st_stmt)
        sync_st = sync_res.scalar_one_or_none()
        if not sync_st:
            sync_st = SyncState(jira_project_key=key, last_sync_status="syncing", total_tickets_synced=0)
            session.add(sync_st)
        else:
            sync_st.last_sync_status = "syncing"
        await session.commit()

        jql = f"project = '{key}' ORDER BY created ASC"
        try:
            issues = await jira_service.search_all_issues(jql=jql, page_size=100, force_refresh=True)
        except Exception as exc:
            logger.error(f"[Sync] Backfill failed for '{key}': {exc}")
            sync_st.last_sync_status = "error"
            sync_st.last_sync_error = str(exc)
            await session.commit()
            return {"success": False, "project_key": key, "reason": str(exc)}

        ingested_count, latest_cursor = await self._upsert_issues(
            session, issues, include_attachments=True
        )

        # Reconcile safely using soft-delete; skipped automatically on empty responses
        live_ticket_ids = {raw_issue.get("key", "").upper() for raw_issue in issues if raw_issue.get("key")}
        await self._reconcile_soft_deleted(session, key, live_ticket_ids)

        # Update sync_state cursor
        sync_st.last_sync_status = "success"
        sync_st.last_sync_error = None
        sync_st.last_synced_at = utc_now()
        sync_st.total_tickets_synced = ingested_count
        if latest_cursor:
            sync_st.last_sync_cursor = latest_cursor

        await session.commit()
        logger.info(f"Completed initial backfill for project '{key}': {ingested_count} tickets ingested.")
        return {
            "success": True,
            "project_key": key,
            "tickets_synced": ingested_count,
            "last_sync_cursor": sync_st.last_sync_cursor.isoformat() if sync_st.last_sync_cursor else None,
        }

    async def incremental_sync_project(self, session: AsyncSession, project_key: str) -> Dict[str, Any]:
        """Perform incremental sync for an enabled project using JQL updated >= cursor."""
        key = project_key.upper().strip()
        stmt = select(Project).where(Project.jira_project_key == key)
        res = await session.execute(stmt)
        proj = res.scalar_one_or_none()

        if not proj or not proj.enabled:
            return {"success": False, "reason": f"Project '{key}' is disabled or not found."}

        sync_st_stmt = select(SyncState).where(SyncState.jira_project_key == key)
        sync_res = await session.execute(sync_st_stmt)
        sync_st = sync_res.scalar_one_or_none()

        if not sync_st or not sync_st.last_sync_cursor:
            # Fall back to full backfill if no cursor exists
            return await self.backfill_project(session, key)

        # 2-minute overlap to catch clock drift
        cursor = sync_st.last_sync_cursor - timedelta(minutes=2)
        cursor_jql_str = cursor.strftime("%Y-%m-%d %H:%M")
        jql = f"project = '{key}' AND updated >= '{cursor_jql_str}' ORDER BY updated ASC"

        logger.info(f"Running incremental sync for '{key}' with JQL: {jql}")
        try:
            issues = await jira_service.search_all_issues(jql=jql, page_size=100, force_refresh=True)
            all_live_issues = await jira_service.search_all_issues(
                jql=f"project = '{key}'", page_size=100, force_refresh=True
            )
        except Exception as exc:
            logger.error(f"[Sync] Incremental sync failed for '{key}': {exc}")
            sync_st.last_sync_status = "error"
            sync_st.last_sync_error = str(exc)
            await session.commit()
            return {"success": False, "project_key": key, "reason": str(exc)}

        synced_count, latest_cursor = await self._upsert_issues(
            session, issues, include_attachments=False, latest_cursor=sync_st.last_sync_cursor
        )

        # Reconcile using complete paged Jira result; skipped automatically on empty responses
        live_keys = {i.get("key", "").upper() for i in all_live_issues if i.get("key")}
        await self._reconcile_soft_deleted(session, key, live_keys)

        # Update sync_state
        sync_st.last_sync_status = "success"
        sync_st.last_sync_error = None
        sync_st.last_synced_at = utc_now()
        sync_st.total_tickets_synced = (sync_st.total_tickets_synced or 0) + synced_count

        await session.commit()
        return {
            "success": True,
            "project_key": key,
            "tickets_updated": synced_count,
            "last_sync_cursor": sync_st.last_sync_cursor.isoformat() if sync_st.last_sync_cursor else None
        }

    async def sync_all_enabled_projects(self, session: AsyncSession) -> List[Dict[str, Any]]:
        """Find all enabled projects in DB and run incremental sync."""
        stmt = select(Project).where(Project.enabled == True)
        res = await session.execute(stmt)
        enabled_projects = res.scalars().all()

        results = []
        for p in enabled_projects:
            res_item = await self.incremental_sync_project(session, p.jira_project_key)
            results.append(res_item)
        return results

jira_sync_service = JiraSyncService()
