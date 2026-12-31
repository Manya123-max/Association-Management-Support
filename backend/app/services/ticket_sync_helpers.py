"""
Shared ticket persistence (PostgreSQL upsert) and API response formatting helpers.
"""
from typing import Any, Dict, List, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.db_models import Ticket, utc_now
from app.services.jira_service import jira_service


async def upsert_ticket_from_parsed(session: AsyncSession, parsed: Dict[str, Any]) -> None:
    """Upsert a parsed Jira issue payload into the PostgreSQL tickets table."""
    stmt = pg_insert(Ticket).values(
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
    await session.execute(stmt)


def build_ticket_response(
    *,
    ticket_id: str,
    title: Optional[str],
    project_key: Optional[str],
    project_name: Optional[str],
    priority: Optional[str],
    ticket_status: Optional[str],
    assignee: Optional[str],
    reporter: Optional[str],
    description: Optional[str],
    classification: Dict[str, Any],
    sfdc_case_id: str = "",
    sfdc_url: str = "",
    created_at: str = "",
    updated_at: str = "",
    tags: Optional[List[Any]] = None,
    include_decision_details: bool = False,
) -> Dict[str, Any]:
    """Format a normalized ResolveNow ticket payload for list and detail endpoints."""
    c_id = classification.get("cluster_id", 1)
    c_name = classification.get("cluster_name", "Cluster 1: Identity, Access & User Lifecycle")
    agent_name = classification.get("specialist_agent", "IdentityAccessAgent")
    tier_code = classification.get("tier", "L1")
    subtype = classification.get("subtype", "general_operational")
    sub_name = classification.get("sub_cluster_name")
    prio = priority or "Medium"
    st = ticket_status or ""

    payload: Dict[str, Any] = {
        "id": ticket_id,
        "jiraUrl": f"{jira_service.web_url}/browse/{ticket_id}",
        "title": title,
        "projectKey": project_key,
        "projectName": project_name,
        "severity": prio if prio in ["Highest", "High", "Medium", "Low"] else "Medium",
        "operationalPriority": "P1" if prio in ["Highest", "High"] else "P2",
        "requiresApproval": st in ["Awaiting Approval", "Pending Approval"],
        "status": st,
        "assignee": assignee or "Unassigned",
        "reporter": reporter or "Jira User",
        "agentAssigned": agent_name,
        "specialistAgent": agent_name,
        "clusterId": c_id,
        "clusterName": c_name,
        "subtype": subtype,
        "subClusterName": sub_name,
        "tier": tier_code,
        "governanceTier": (
            f"{tier_code} Autonomous"
            if tier_code == "L1"
            else f"{tier_code} Gated"
            if tier_code == "L2"
            else f"{tier_code} Escalated"
        ),
        "source": "Jira Support Sync",
        "sfdcCaseId": sfdc_case_id or "",
        "sfdcUrl": sfdc_url or "",
        "createdAt": created_at,
        "updatedAt": updated_at,
        "tags": tags if tags is not None else ["Support-Ticket"],
        "summary": description or title,
        "isResolvedByClaude": st in ["Resolved", "Done", "Closed"],
    }
    if include_decision_details:
        payload["decisionExplanation"] = classification.get("decision_explanation", "")
        payload["basisBreakdown"] = classification.get("basis_breakdown", {})
    return payload
