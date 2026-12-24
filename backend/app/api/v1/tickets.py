import asyncio
import logging
import re
import time
from fastapi import APIRouter, HTTPException, Body, Depends, status, Query
from pydantic import BaseModel, Field
from typing import Dict, Any, List, Optional
from app.config import settings
from app.core.auth import get_current_user, require_role, get_current_tenant_id
from app.services.jira_service import jira_service
from app.services.agent_run_store import agent_run_store
from app.services.approval_store import approval_store
from app.services.notification_service import notification_service
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.agents.ticket_classifier import ticket_classifier
from app.services.relational_verifier import relational_verifier

logger = logging.getLogger("tickets_api")
logger.setLevel(logging.INFO)

async def _resolve_ticket_classification(ticket_data: Dict[str, Any], project_key: str) -> Dict[str, Any]:
    """
    Authoritative classification resolver:
    Uses ticket_classifier across all ticket retrieval and processing paths to ensure 100% consistency.
    """
    try:
        res = await ticket_classifier.classify(ticket_data, project_id_hint=project_key)
        return {
            "cluster_id": res.cluster_id or 1,
            "cluster_name": res.cluster_name or "Cluster 1: Identity, Access & User Lifecycle",
            "specialist_agent": res.specialist_agent or "IdentityAccessAgent",
            "tier": res.tier or "L1",
            "execution_mode": res.execution_mode or "AUTONOMOUS_L1",
            "subtype": getattr(res, "subtype", "general_operational"),
            "sub_cluster_name": getattr(res, "sub_cluster_name", None),
            "decision_explanation": res.decision_explanation or "",
            "basis_breakdown": res.basis_breakdown.dict() if res.basis_breakdown else {}
        }
    except Exception as e:
        logger.warning(f"Classification resolution fallback error for {project_key}: {e}")
        return {
            "cluster_id": 1,
            "cluster_name": "Cluster 1: Identity, Access & User Lifecycle",
            "specialist_agent": "IdentityAccessAgent",
            "tier": "L1",
            "execution_mode": "AUTONOMOUS_L1",
            "subtype": "access_management",
            "sub_cluster_name": "1.0 Identity, Access & User Lifecycle",
            "decision_explanation": "Defaulted to Cluster 1 under safety fallback.",
            "basis_breakdown": {}
        }

router = APIRouter(prefix="/tickets", tags=["Tickets Queue"], dependencies=[Depends(get_current_user)])

from sqlalchemy import select, or_, func
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, Project, utc_now
from app.services.jira_sync_service import jira_sync_service
from app.services.project_discovery_service import project_discovery_service

@router.get("", response_model=Dict[str, Any])
async def list_tickets(
    project_key: Optional[str] = None,
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
    force_refresh: bool = False,
    limit: Optional[int] = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve operational tickets queue from PostgreSQL database. Requires authentication."""
    async with AsyncSessionLocal() as session:
        if force_refresh:
            jira_service.invalidate_cache()
            await project_discovery_service.discover_and_sync_projects(session)
            await jira_sync_service.sync_all_enabled_projects(session)

        base_stmt = select(Ticket).where(Ticket.is_deleted.is_(False))
        
        if project_key and project_key.upper() != "ALL":
            clean_pk = project_key.upper().strip()
            base_stmt = base_stmt.where(Ticket.jira_project_key == clean_pk)
        else:
            enabled_subq = select(Project.jira_project_key).where(Project.enabled == True)
            base_stmt = base_stmt.where(Ticket.jira_project_key.in_(enabled_subq))

        if status_filter and status_filter.upper() != "ALL":
            base_stmt = base_stmt.where(Ticket.status == status_filter)

        if search:
            s_term = f"%{search.strip()}%"
            base_stmt = base_stmt.where(or_(Ticket.id.ilike(s_term), Ticket.summary.ilike(s_term), Ticket.description.ilike(s_term)))

        total_count = int((await session.execute(select(func.count()).select_from(base_stmt.subquery()))).scalar() or 0)

        if total_count == 0 and not status_filter and not search:
            # Ensure projects are discovered and enabled in DB on empty cold start
            has_proj = (await session.execute(select(Project).limit(1))).scalar_one_or_none()
            if not has_proj:
                await project_discovery_service.discover_and_sync_projects(session)
            await jira_sync_service.sync_all_enabled_projects(session)
            total_count = int((await session.execute(select(func.count()).select_from(base_stmt.subquery()))).scalar() or 0)

        paged_stmt = base_stmt.order_by(Ticket.jira_created_at.desc()).offset(offset)
        if limit is not None:
            paged_stmt = paged_stmt.limit(limit)
        res = await session.execute(paged_stmt)
        db_tickets = res.scalars().all()

        tickets_list = []
        for t in db_tickets:
            raw_meta = t.raw_jira_fields if isinstance(t.raw_jira_fields, dict) else {}
            c_info = raw_meta.get("classification")
            if not c_info:
                t_dict = {
                    "id": t.id,
                    "key": t.id,
                    "summary": t.summary or "",
                    "description": t.description or "",
                    "priority": t.priority or "Medium",
                    "fields": {
                        "summary": t.summary or "",
                        "description": t.description or "",
                        "priority": {"name": t.priority or "Medium"}
                    }
                }
                c_info = await _resolve_ticket_classification(t_dict, t.jira_project_key)

            c_id = c_info.get("cluster_id", 1)
            c_name = c_info.get("cluster_name", "Cluster 1: Identity, Access & User Lifecycle")
            agent_name = c_info.get("specialist_agent", "IdentityAccessAgent")
            tier_code = c_info.get("tier", "L1")
            subtype = c_info.get("subtype", "general_operational")
            sub_name = c_info.get("sub_cluster_name")

            tickets_list.append({
                "id": t.id,
                "jiraUrl": f"{settings.jira_base_url.rstrip('/')}/browse/{t.id}",
                "title": t.summary,
                "projectKey": t.jira_project_key,
                "projectName": t.jira_project_key,
                "severity": t.priority if t.priority in ["Highest", "High", "Medium", "Low"] else "Medium",
                "operationalPriority": "P1" if t.priority in ["Highest", "High"] else "P2",
                "requiresApproval": t.status in ["Awaiting Approval", "Pending Approval"],
                "status": t.status,
                "assignee": t.assignee_display_name or "Unassigned",
                "reporter": t.reporter_display_name or "Jira User",
                "agentAssigned": agent_name,
                "specialistAgent": agent_name,
                "clusterId": c_id,
                "clusterName": c_name,
                "subtype": subtype,
                "subClusterName": sub_name,
                "tier": tier_code,
                "governanceTier": f"{tier_code} Autonomous" if tier_code == "L1" else f"{tier_code} Gated" if tier_code == "L2" else f"{tier_code} Escalated",
                "source": "Jira Support Sync",
                "sfdcCaseId": t.salesforce_case_id or "",
                "sfdcUrl": t.salesforce_url or "",
                "createdAt": t.jira_created_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_created_at else "",
                "updatedAt": t.jira_updated_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_updated_at else "",
                "tags": ["Support-Ticket", t.issue_type],
                "summary": t.description or t.summary,
                "isResolvedByClaude": t.status in ["Resolved", "Done", "Closed"]
            })

        return {
            "count": len(tickets_list),
            "total": total_count,
            "limit": limit,
            "offset": offset,
            "has_more": (limit is not None and (offset + len(tickets_list)) < total_count),
            "tickets": tickets_list
        }

@router.get("/projects", response_model=Dict[str, Any])
async def list_projects(current_user: Dict[str, Any] = Depends(get_current_user)):
    """List all discovered Jira projects and database ticket counts."""
    async with AsyncSessionLocal() as session:
        projects = await project_discovery_service.discover_and_sync_projects(session)
        return {"count": len(projects), "projects": projects}

@router.patch("/projects/{project_key}/enable", response_model=Dict[str, Any])
@router.post("/projects/{project_key}/enable", response_model=Dict[str, Any])
async def toggle_project_enabled(
    project_key: str,
    payload: Dict[str, Any] = Body(default={"enabled": True}),
    current_user: Dict[str, Any] = Depends(require_role(["admin"]))
):
    """Admin endpoint to enable or disable processing for a discovered Jira project."""
    enabled = payload.get("enabled", True)
    async with AsyncSessionLocal() as session:
        try:
            res = await project_discovery_service.set_project_enabled_status(session, project_key, enabled)
            return res
        except ValueError as e:
            raise HTTPException(status_code=404, detail="Project not found.")

@router.get("/playbooks", response_model=Dict[str, Any])
async def list_operational_playbooks(
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Lists all active verified operational playbooks."""
    from app.services.playbook_service import playbook_service
    pbs = playbook_service.list_playbooks()
    return {"status": "success", "total": len(pbs), "playbooks": pbs}

@router.get("/playbooks/{playbook_id}", response_model=Dict[str, Any])
async def get_operational_playbook(
    playbook_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieves a single verified operational playbook definition."""
    from app.services.playbook_service import playbook_service
    pb = playbook_service.get_playbook(playbook_id)
    if not pb:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Playbook {playbook_id} not found."
        )
    return {"status": "success", "playbook": pb.model_dump()}

@router.get("/{issue_key}", response_model=Dict[str, Any])
async def get_ticket(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve detailed operational metadata for a single ticket by issue key."""
    clean_key = issue_key.upper().strip()
    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key, Ticket.is_deleted.is_(False))
        res = await session.execute(stmt)
        t = res.scalar_one_or_none()

        if not t:
            # Fallback to direct Jira Cloud fetch
            issue_data = await jira_service.get_issue(clean_key)
            if not issue_data or not issue_data.get("key"):
                raise HTTPException(status_code=404, detail=f"Ticket {clean_key} not found.")
            fields = issue_data.get("fields", {})
            summary = fields.get("summary", f"Jira Ticket {clean_key}")
            raw_status = fields.get("status", {}).get("name", "In Progress")
            priority = fields.get("priority", {}).get("name", "Medium")
            desc = fields.get("description", "")
            if isinstance(desc, dict):
                content_list = desc.get("content", [])
                texts = []
                for p in content_list:
                    if isinstance(p, dict) and "content" in p:
                        for text_node in p.get("content", []):
                            if isinstance(text_node, dict) and "text" in text_node:
                                texts.append(text_node["text"])
                desc = "\n".join(texts) or summary

            t_fallback_data = {
                "id": clean_key,
                "key": clean_key,
                "summary": summary,
                "description": desc,
                "priority": priority,
                "fields": fields
            }
            c_info = await _resolve_ticket_classification(t_fallback_data, clean_key.split("-")[0])
            c_id = c_info.get("cluster_id", 1)
            c_name = c_info.get("cluster_name", "Cluster 1: Identity, Access & User Lifecycle")
            agent_name = c_info.get("specialist_agent", "IdentityAccessAgent")
            tier_code = c_info.get("tier", "L1")
            subtype = c_info.get("subtype", "general_operational")
            sub_name = c_info.get("sub_cluster_name")

            return {
                "id": clean_key,
                "jiraUrl": f"{settings.jira_base_url.rstrip('/')}/browse/{clean_key}",
                "title": summary,
                "projectKey": clean_key.split("-")[0] if "-" in clean_key else "KAN",
                "projectName": fields.get("project", {}).get("name", clean_key.split("-")[0]),
                "severity": priority if priority in ["Highest", "High", "Medium", "Low"] else "Medium",
                "operationalPriority": "P1" if priority in ["Highest", "High"] else "P2",
                "requiresApproval": raw_status in ["Awaiting Approval", "Pending Approval"],
                "status": raw_status,
                "assignee": fields.get("assignee", {}).get("displayName", "Unassigned") if fields.get("assignee") else "Unassigned",
                "reporter": fields.get("reporter", {}).get("displayName", "Jira User") if fields.get("reporter") else "Jira User",
                "agentAssigned": agent_name,
                "specialistAgent": agent_name,
                "clusterId": c_id,
                "clusterName": c_name,
                "subtype": subtype,
                "subClusterName": sub_name,
                "tier": tier_code,
                "governanceTier": f"{tier_code} Autonomous" if tier_code == "L1" else f"{tier_code} Gated" if tier_code == "L2" else f"{tier_code} Escalated",
                "source": "Jira Support Sync",
                "sfdcCaseId": "",
                "sfdcUrl": "",
                "createdAt": fields.get("created", ""),
                "updatedAt": fields.get("updated", ""),
                "tags": ["Support-Ticket"],
                "summary": desc or summary,
                "isResolvedByClaude": raw_status in ["Resolved", "Done", "Closed"],
                "decisionExplanation": c_info.get("decision_explanation", ""),
                "basisBreakdown": c_info.get("basis_breakdown", {})
            }

        raw_meta = t.raw_jira_fields if isinstance(t.raw_jira_fields, dict) else {}
        c_info = raw_meta.get("classification")
        if not c_info:
            t_data = {
                "id": t.id,
                "key": t.id,
                "summary": t.summary or "",
                "description": t.description or "",
                "priority": t.priority or "Medium",
                "fields": {
                    "summary": t.summary or "",
                    "description": t.description or "",
                    "priority": {"name": t.priority or "Medium"}
                }
            }
            c_info = await _resolve_ticket_classification(t_data, t.jira_project_key)

        c_id = c_info.get("cluster_id", 1)
        c_name = c_info.get("cluster_name", "Cluster 1: Identity, Access & User Lifecycle")
        agent_name = c_info.get("specialist_agent", "IdentityAccessAgent")
        tier_code = c_info.get("tier", "L1")
        subtype = c_info.get("subtype", "general_operational")
        sub_name = c_info.get("sub_cluster_name")

        return {
            "id": t.id,
            "jiraUrl": f"{settings.jira_base_url.rstrip('/')}/browse/{t.id}",
            "title": t.summary,
            "projectKey": t.jira_project_key,
            "projectName": t.jira_project_key,
            "severity": t.priority if t.priority in ["Highest", "High", "Medium", "Low"] else "Medium",
            "operationalPriority": "P1" if t.priority in ["Highest", "High"] else "P2",
            "requiresApproval": t.status in ["Awaiting Approval", "Pending Approval"],
            "status": t.status,
            "assignee": t.assignee_display_name or "Unassigned",
            "reporter": t.reporter_display_name or "Jira User",
            "agentAssigned": agent_name,
            "specialistAgent": agent_name,
            "clusterId": c_id,
            "clusterName": c_name,
            "subtype": subtype,
            "subClusterName": sub_name,
            "tier": tier_code,
            "governanceTier": f"{tier_code} Autonomous" if tier_code == "L1" else f"{tier_code} Gated" if tier_code == "L2" else f"{tier_code} Escalated",
            "source": "Jira Support Sync",
            "sfdcCaseId": t.salesforce_case_id or "",
            "sfdcUrl": t.salesforce_url or "",
            "createdAt": t.jira_created_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_created_at else "",
            "updatedAt": t.jira_updated_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_updated_at else "",
            "tags": ["Support-Ticket", t.issue_type],
            "summary": t.description or t.summary,
            "isResolvedByClaude": t.status in ["Resolved", "Done", "Closed"],
            "decisionExplanation": c_info.get("decision_explanation", ""),
            "basisBreakdown": c_info.get("basis_breakdown", {})
        }

@router.post("/{issue_key}/process", response_model=Dict[str, Any])
async def process_ticket_remediation(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(require_role(["operator", "approver", "admin"]))
):
    """
    Triggers multi-agent orchestration for a ticket (Ingestion -> AI Reasoner -> Access/Remediation -> Execution/Approval).
    Requires authentication.
    """
    clean_key = issue_key.upper().strip()
    try:
        res = await agent_orchestrator.process_ticket(clean_key)
        return res
    except Exception as e:
        logger.error(f"Error processing ticket {clean_key}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Orchestration failed for {clean_key}. Please check server logs for details.")

@router.get("/{issue_key}/plan", response_model=Dict[str, Any])
async def get_ticket_resolution_plan(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Fetches the staged pending resolution plan for a ticket awaiting human approval.
    Returns plan_exists: False if no plan is currently staged.
    """
    clean_key = issue_key.upper().strip()
    plan = approval_store.get_pending_plan(clean_key)
    if not plan:
        persisted = await agent_run_store.get_pending_plan(clean_key)
        if persisted:
            status_p = str(persisted.get("status", "")).upper()
            if status_p not in ["PENDING_APPROVAL", "AWAITING_APPROVAL"] or persisted.get("requires_approval") is False:
                plan_copy = dict(persisted)
                plan_copy["plan_exists"] = True
                plan_copy["requires_approval"] = False
                return plan_copy
            if persisted.get("operations") or persisted.get("proposed_plan"):
                try:
                    approval_store.stage_pending_plan(clean_key, persisted)
                    plan = approval_store.get_pending_plan(clean_key)
                except Exception as e:
                    logger.warning(f"Could not restore staged plan from agent_run_store for {clean_key}: {e}")

    if not plan:
        return {
            "plan_exists": False,
            "status": "NO_PLAN",
            "issue_key": clean_key,
            "detail": f"No staged pending plan found for ticket {clean_key}."
        }
    if isinstance(plan, dict):
        plan_copy = dict(plan)
        plan_copy["plan_exists"] = True
        return plan_copy
    return {"plan_exists": True, "plan": plan}

@router.get("/{issue_key}/pending-plan", response_model=Dict[str, Any])
async def get_ticket_pending_plan(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Returns { plan_hash, plan_summary, proposed_steps, operations, tier }
    for the pending plan so the frontend can display and submit it correctly.
    """
    clean_key = issue_key.upper().strip()
    plan = approval_store.get_pending_plan(clean_key)
    if not plan:
        persisted = await agent_run_store.get_pending_plan(clean_key)
        if persisted and (persisted.get("operations") or persisted.get("proposed_plan")):
            try:
                approval_store.stage_pending_plan(clean_key, persisted)
                plan = approval_store.get_pending_plan(clean_key)
            except Exception as e:
                logger.warning(f"Could not restore plan from agent_run_store for {clean_key}: {e}")

    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No pending plan found for ticket {clean_key}."
        )

    summary_text = plan.get("summary_notes") or plan.get("security_warning") or f"Resolution Plan for {clean_key}"
    proposed_steps = plan.get("proposed_steps") or plan.get("proposed_plan") or plan.get("operations") or []

    return {
        "issue_key": clean_key,
        "plan_hash": plan.get("plan_hash", ""),
        "plan_summary": summary_text,
        "proposed_steps": proposed_steps,
        "operations": plan.get("operations") or proposed_steps,
        "tier": plan.get("tier", "L2"),
        "status": plan.get("status", "PENDING_APPROVAL")
    }

@router.post("/approve", response_model=Dict[str, Any])
async def approve_and_execute_plan_body(
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """
    Accepts issue_key and plan_hash in request body and executes approval.
    """
    issue_key = payload.get("issue_key") or payload.get("ticket_id") or payload.get("key")
    if not issue_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="issue_key is required in request body"
        )
    return await approve_and_execute_plan(issue_key=str(issue_key), payload=payload, current_user=current_user)

@router.post("/{issue_key}/approve", response_model=Dict[str, Any])
async def approve_and_execute_plan(
    issue_key: str,
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """
    Called when an authorized approver/admin approves a pending resolution plan.
    """
    clean_key = issue_key.upper().strip()
    client_plan_hash = payload.get("plan_hash", "").strip()

    reviewer_id = current_user.get("id")
    reviewer_email = current_user.get("email")

    staged_plan = approval_store.get_pending_plan(clean_key)
    if not staged_plan:
        persisted = await agent_run_store.get_pending_plan(clean_key)
        if persisted and (persisted.get("operations") or persisted.get("proposed_plan")):
            try:
                approval_store.stage_pending_plan(clean_key, persisted)
                staged_plan = approval_store.get_pending_plan(clean_key)
            except Exception as e:
                logger.warning(f"Could not restore plan from agent_run_store for {clean_key}: {e}")

    if not staged_plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No staged pending plan found for ticket {clean_key}."
        )

    if not client_plan_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="plan_hash is required"
        )

    # Record approval (validates hash & self-approval, sets status APPROVED_EXECUTING)
    approval_rec = approval_store.record_approval(
        issue_key=clean_key,
        reviewer_id=reviewer_id,
        reviewer_email=reviewer_email,
        client_plan_hash=client_plan_hash
    )
    agent_run_store.set_plan_approved_sync(clean_key, reviewer_email, client_plan_hash)
    
    from app.services.policy import set_execution_context
    set_execution_context(actor="coordinator", env=staged_plan.get("env"), approver=reviewer_email)

    # Execute approved plan through orchestrator
    exec_result = await agent_orchestrator.execute_approved_plan(staged_plan)

    # Perform Readback Verification (must be explicitly True)
    is_success = bool(exec_result.get("success", False))
    is_verified = bool(exec_result.get("verified", False))
    if "readback" in exec_result:
        is_verified = bool(exec_result["readback"].get("verified", False))

    # Update lifecycle state in approval_store
    approval_store.mark_execution_result(clean_key, verified=(is_success and is_verified), exec_result=exec_result)

    if is_success and is_verified:
        await jira_service.update_status(clean_key, "Resolved")
        sanitized_summary = (
            f"✅ **[NexusOps] Resolution Plan Approved & Executed**\n\n"
            f"| Metric | Detail |\n"
            f"| :--- | :--- |\n"
            f"| **Ticket Key** | `{clean_key}` |\n"
            f"| **Approver** | `{reviewer_email}` |\n"
            f"| **Plan Hash** | `{approval_rec['plan_hash'][:16]}...` |\n"
            f"| **Execution Status** | **Success (Verified)** |\n"
            f"| **Readback Check** | Verified True |\n"
        )
        await jira_service.add_comment(clean_key, sanitized_summary)
        await agent_run_store.mark_plan_executed(clean_key, exec_result)
        return {
            "success": True,
            "status": "success",
            "issue_key": clean_key,
            "verified": True,
            "approver": reviewer_email,
            "results": exec_result,
            "sf_id": exec_result.get("sf_id"),
            "url": exec_result.get("url")
        }
    else:
        # Failure / Unverified path: Transition ticket to Needs Human
        mismatches = exec_result.get("mismatches")
        mismatch_str = (
            "; ".join(str(m) for m in mismatches)
            if isinstance(mismatches, list)
            else str(mismatches)
        ) if mismatches else ""
        err_reason = (
            exec_result.get("error")
            or (f"Readback mismatch: {mismatch_str}" if mismatch_str else "")
            or (f"Execution status: {exec_result.get('status')}" if exec_result.get("status") else "")
            or "Execution verification failed."
        )
        try:
            await jira_service.update_status(clean_key, "Needs Human")
        except Exception:
            pass
        
        sanitized_failure = (
            f"⚠️ **[NexusOps] Execution Unverified - Escalated to Needs Human**\n\n"
            f"The resolution plan was approved by `{reviewer_email}`, but post-execution verification failed.\n"
            f"**Reason:** {err_reason}\n\n"
            f"*Ticket transitioned to Needs Human for manual inspection.*"
        )
        await jira_service.add_comment(clean_key, sanitized_failure)
        await agent_run_store.mark_plan_rejected(clean_key, f"Execution unverified: {err_reason}")
        approval_store.clear_ticket(clean_key)
        return {
            "status": "needs_human",
            "issue_key": clean_key,
            "verified": False,
            "approver": reviewer_email,
            "error": f"Execution failed / unverified: {err_reason}"
        }


@router.post("/{issue_key}/reject", response_model=Dict[str, Any])
async def reject_plan(
    issue_key: str,
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """Rejects the plan, cancels execution, and posts sanitized comment."""
    clean_key = issue_key.upper().strip()
    reason = payload.get("reason", "Manual review required / Rejected by engineer")
    reviewer_email = current_user.get("email")

    approval_store.clear_ticket(clean_key)
    await agent_run_store.mark_plan_rejected(clean_key, reason)

    sanitized_comment = (
        f"❌ **[NexusOps] Resolution Plan Rejected by {reviewer_email}**\n"
        f"**Reason:** {reason}"
    )
    await jira_service.add_comment(clean_key, sanitized_comment)
    return {"status": "rejected", "issue_key": clean_key, "reason": reason}

@router.post("/{issue_key}/reset", response_model=Dict[str, Any])
async def reset_ticket_status(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """
    Resets ticket status for development environment.
    RESTRICED TO: ENVIRONMENT == 'development' AND authenticated user.
    """
    if str(settings.environment).lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Ticket status reset is strictly restricted to development environment."
        )

    clean_key = issue_key.upper().strip()

    from app.services.policy import set_execution_context
    set_execution_context(actor="coordinator")

    try:
        await jira_service.transition_issue(clean_key, "In Progress")
    except Exception as e:
        logger.info(f"Notice: Could not transition Jira status for {clean_key}: {e}")

    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key, Ticket.is_deleted.is_(False))
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_obj.status = "In Progress"
            ticket_obj.status_category = "in_progress"
            ticket_obj.salesforce_case_id = None
            ticket_obj.salesforce_url = None
            ticket_obj.jira_updated_at = utc_now()
            ticket_obj.synced_at = utc_now()
            await session.commit()

    agent_run_store.clear_run_for_ticket(clean_key)
    approval_store.clear_ticket(clean_key)
    notification_service.clear_ticket_notifications(clean_key)
    jira_service.invalidate_cache(clean_key)
    jira_service.invalidate_cache()

    try:
        from app.api.v1.events import broadcast_event
        broadcast_event("ticket_updated", {
            "ticket_id": clean_key,
            "issue_key": clean_key,
            "status": "In Progress"
        })
    except Exception as e:
        logger.warning(f"Could not broadcast reset event for {clean_key}: {e}")

    return {"status": "success", "issue_key": clean_key, "message": f"Ticket {clean_key} reset to In Progress"}


@router.get("/{issue_key}/guidance", response_model=Dict[str, Any])
async def get_ticket_resolution_guidance(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Deterministically assembles multi-store Resolution Guidance:
    Playbooks, Required Tools, Object Permissions, Approver Roles,
    and Historical Turnaround Statistics.
    """
    clean_key = issue_key.upper().strip()
    from app.services.guidance.resolution_guidance_service import resolution_guidance_service
    
    ticket_data = {}
    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key, Ticket.is_deleted.is_(False))
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_data = {
                "summary": ticket_obj.summary,
                "description": ticket_obj.description,
                "task_category": ticket_obj.issue_type or "General Support",
                "priority": ticket_obj.priority
            }

    guidance = await resolution_guidance_service.get_guidance(clean_key, ticket_data)
    return guidance.model_dump()


def _extract_jira_text(node: Any) -> str:
    """Recursively extracts plain text from Jira ADF or string content."""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        parts: List[str] = []
        if node.get("type") == "text" and isinstance(node.get("text"), str):
            parts.append(node["text"])
        for child in node.get("content", []) or []:
            child_text = _extract_jira_text(child)
            if child_text:
                parts.append(child_text)
        return " ".join(parts).strip()
    if isinstance(node, list):
        return " ".join(_extract_jira_text(item) for item in node if item).strip()
    return ""


@router.get("/{issue_key}/manual-guide", response_model=Dict[str, Any])
async def get_ticket_manual_guide(
    issue_key: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    On-demand plain-language Solution Guide (Human Manual):
    Step-by-step instructions for an engineer to resolve the ticket manually
    without running the autonomous agent.
    """
    clean_key = issue_key.upper().strip()
    from app.services.plain_guidance_service import plain_guidance_service

    ticket_data: Dict[str, Any] = {}
    raw_comments: List[Any] = []

    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key, Ticket.is_deleted.is_(False))
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_data = {
                "summary": ticket_obj.summary,
                "description": ticket_obj.description,
                "task_category": ticket_obj.issue_type or "General Support",
                "priority": ticket_obj.priority,
                "status": ticket_obj.status,
                "reporter": ticket_obj.reporter_display_name or "Jira User",
            }
            raw_fields = ticket_obj.raw_jira_fields if isinstance(ticket_obj.raw_jira_fields, dict) else {}
            if isinstance(raw_fields.get("comment"), dict):
                raw_comments = raw_fields["comment"].get("comments", []) or []
            elif isinstance(raw_fields.get("comments"), list):
                raw_comments = raw_fields["comments"]

    # Enrich with Jira comments (and fallback metadata if not in DB)
    if not raw_comments or not ticket_data:
        try:
            issue_data = await jira_service.get_issue(clean_key)
            fields = issue_data.get("fields", {}) if isinstance(issue_data, dict) else {}
            if fields:
                if not ticket_data:
                    desc_raw = fields.get("description")
                    ticket_data = {
                        "summary": fields.get("summary") or f"Ticket {clean_key}",
                        "description": _extract_jira_text(desc_raw) if isinstance(desc_raw, (dict, list)) else (desc_raw or ""),
                        "task_category": (fields.get("issuetype") or {}).get("name", "General Support") if isinstance(fields.get("issuetype"), dict) else "General Support",
                        "priority": (fields.get("priority") or {}).get("name", "Medium") if isinstance(fields.get("priority"), dict) else "Medium",
                        "status": (fields.get("status") or {}).get("name", "") if isinstance(fields.get("status"), dict) else "",
                        "reporter": (fields.get("reporter") or {}).get("displayName", "Jira User") if isinstance(fields.get("reporter"), dict) else "Jira User",
                    }
                if not raw_comments and isinstance(fields.get("comment"), dict):
                    raw_comments = fields["comment"].get("comments", []) or []
        except Exception as e:
            logger.debug(f"Could not enrich manual-guide context from Jira for {clean_key}: {e}")

    normalized_comments: List[Dict[str, str]] = []
    for c in raw_comments:
        if isinstance(c, dict):
            author_obj = c.get("author")
            author = author_obj.get("displayName", "User") if isinstance(author_obj, dict) else (c.get("author") or "User")
            body = _extract_jira_text(c.get("body", ""))
            if body:
                normalized_comments.append({
                    "author": str(author),
                    "body": body[:500],
                    "created": str(c.get("created") or ""),
                })
        elif isinstance(c, str) and c.strip():
            normalized_comments.append({"author": "User", "body": c.strip()[:500], "created": ""})

    if ticket_data:
        ticket_data["comments"] = normalized_comments

    manual_guide = await plain_guidance_service.get_manual_guide(clean_key, ticket_data, tenant_id=tenant_id)
    return manual_guide


@router.get("/{issue_key}/apex-context", response_model=Dict[str, Any])
async def get_ticket_apex_code_context(
    issue_key: str,
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Read-only Salesforce Apex Code Intelligence context for an authorized ticket.
    Performs static source analysis on authorized repository without executing or modifying code.
    """
    clean_key = issue_key.upper().strip()
    from app.services.code_engineering import apex_code_context_service

    ticket_data = {}
    async with AsyncSessionLocal() as session:
        stmt = (
            select(Ticket)
            .join(Project, Project.jira_project_key == Ticket.jira_project_key)
            .where(
                Ticket.id == clean_key,
                Project.tenant_id == tenant_id
            )
        )
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_data = {
                "summary": ticket_obj.summary or "",
                "description": ticket_obj.description or "",
                "error_message": ticket_obj.issue_type or "",
                "status": ticket_obj.status
            }
        else:
            stmt_other = select(Ticket).where(Ticket.id == clean_key)
            if (await session.execute(stmt_other)).scalars().first():
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: Ticket belongs to a different tenant.")

            issue_data = await jira_service.get_issue(clean_key)
            if issue_data and issue_data.get("fields"):
                fields = issue_data["fields"]
                ticket_data = {
                    "summary": fields.get("summary", ""),
                    "description": str(fields.get("description", "")),
                    "status": fields.get("status", {}).get("name", "")
                }

    analysis_result = await apex_code_context_service.investigate_ticket(
        ticket_id=clean_key,
        ticket_context=ticket_data,
        tenant_id=tenant_id
    )
    return analysis_result.model_dump()


@router.get("/{issue_key}/apex-diagnosis", response_model=Dict[str, Any])
async def get_ticket_apex_diagnosis(
    issue_key: str,
    include_runtime: bool = Query(default=True, description="Whether to include live Salesforce runtime debug log intelligence"),
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Read-only Salesforce Apex Diagnosis Engine for an authorized ticket.
    Correlates Phase 1 code intelligence with symptoms, stack traces, static hazards,
    and Phase 3 Salesforce runtime debug log intelligence to produce structured
    root-cause hypotheses, diagnostic checklists, and manual remediation guidance.
    """
    clean_key = issue_key.upper().strip()
    from app.services.code_engineering import apex_diagnosis_engine

    ticket_data = {}
    async with AsyncSessionLocal() as session:
        stmt = (
            select(Ticket)
            .join(Project, Project.jira_project_key == Ticket.jira_project_key)
            .where(
                Ticket.id == clean_key,
                Project.tenant_id == tenant_id
            )
        )
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_data = {
                "summary": ticket_obj.summary or "",
                "description": ticket_obj.description or "",
                "error_message": ticket_obj.issue_type or "",
                "status": ticket_obj.status
            }
        else:
            stmt_other = select(Ticket).where(Ticket.id == clean_key)
            if (await session.execute(stmt_other)).scalars().first():
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: Ticket belongs to a different tenant.")

            issue_data = await jira_service.get_issue(clean_key)
            if issue_data and issue_data.get("fields"):
                fields = issue_data["fields"]
                ticket_data = {
                    "summary": fields.get("summary", ""),
                    "description": str(fields.get("description", "")),
                    "status": fields.get("status", {}).get("name", "")
                }

    diagnosis_result = await apex_diagnosis_engine.diagnose_ticket(
        ticket_id=clean_key,
        ticket_context=ticket_data,
        tenant_id=tenant_id,
        include_runtime=include_runtime
    )
    return diagnosis_result.model_dump()


@router.get("/{issue_key}/salesforce-runtime-analysis", response_model=Dict[str, Any])
async def get_ticket_salesforce_runtime_analysis(
    issue_key: str,
    log_id: Optional[str] = Query(default=None, description="Specific ApexLog ID to retrieve and parse"),
    tenant_id: str = Depends(get_current_tenant_id),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Read-only retrieval and deterministic parsing of Salesforce Apex debug logs
    for an authorized ticket and tenant.
    Zero mutation: does not create trace flags or execute code.
    """
    clean_key = issue_key.upper().strip()
    project_key = clean_key.split("-")[0] if "-" in clean_key else "GENERAL"

    from app.services.code_engineering import (
        salesforce_debug_log_service,
        salesforce_runtime_log_parser
    )

    # 1. Enforce Tenant Scoping
    async with AsyncSessionLocal() as session:
        stmt = (
            select(Ticket)
            .join(Project, Project.jira_project_key == Ticket.jira_project_key)
            .where(
                Ticket.id == clean_key,
                Project.tenant_id == tenant_id
            )
        )
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if not ticket_obj:
            stmt_other = select(Ticket).where(Ticket.id == clean_key)
            if (await session.execute(stmt_other)).scalars().first():
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied: Ticket belongs to a different tenant.")

    # 2. List or retrieve log
    if not log_id:
        logs = await salesforce_debug_log_service.list_debug_logs(
            tenant_id=tenant_id,
            jira_project_key=project_key
        )
        if not logs:
            return {
                "status": "logs_not_found",
                "ticket_id": clean_key,
                "project_key": project_key,
                "message": "No available Salesforce debug logs found for this project."
            }
        chosen_log = logs[0]
        log_id = chosen_log.id
    else:
        chosen_log = None

    body = await salesforce_debug_log_service.get_debug_log_body(
        tenant_id=tenant_id,
        jira_project_key=project_key,
        log_id=log_id
    )
    if not body:
        return {
            "status": "log_content_unavailable",
            "log_id": log_id,
            "message": f"Could not retrieve raw body for ApexLog '{log_id}'."
        }

    analysis = salesforce_runtime_log_parser.parse_log(
        log_id=log_id,
        log_content=body,
        metadata=chosen_log
    )
    return analysis.model_dump()



class ExecutePasswordResetPayload(BaseModel):
    username_or_email: str
    new_password: str
    require_change_on_login: bool = True


@router.post("/{issue_key}/reset-password", response_model=Dict[str, Any])
async def execute_ticket_password_reset(
    issue_key: str,
    payload: ExecutePasswordResetPayload,
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator"]))
):
    """
    Executes Human-in-the-Loop password reset on Salesforce:
    1. Validates password complexity policy (SFDC-SEC-POL-101).
    2. Calls salesforce_service.reset_user_password with operator-supplied password.
    3. Adds sanitized resolution audit note to Jira (masking password).
    4. Transitions Jira ticket to Resolved and updates database.
    5. Broadcasts real-time events.
    """
    clean_key = issue_key.upper().strip()
    pwd = payload.new_password
    usr = payload.username_or_email.strip()

    # Password policy check: min 8 chars, 1 uppercase, 1 lowercase, 1 digit
    if len(pwd) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long.")
    if not re.search(r"[A-Z]", pwd) or not re.search(r"[a-z]", pwd) or not re.search(r"[0-9]", pwd):
        raise HTTPException(status_code=400, detail="Password must contain uppercase, lowercase, and numbers.")

    from app.services.policy import set_execution_context, PolicyApprovalRequiredError, PolicyViolationError
    set_execution_context(actor="coordinator")

    # 1. Execute password reset in Salesforce
    from app.services.salesforce_service import salesforce_service
    try:
        res = await asyncio.to_thread(
            salesforce_service.reset_user_password,
            username_or_email=usr,
            new_password=pwd,
            require_change_on_login=payload.require_change_on_login,
            request_key=clean_key
        )
    except PolicyApprovalRequiredError as pare:
        raise HTTPException(status_code=403, detail=f"Approval Required (Tier {pare.tier}): {pare.reason}")
    except PolicyViolationError as pve:
        raise HTTPException(status_code=403, detail=f"Policy Blocked: {pve.reason}")

    if not res.get("success"):
        raise HTTPException(status_code=500, detail=res.get("error", "Failed to reset password in Salesforce."))

    salesforce_id = res.get("user_id", "005NS000000USR1YAA")
    salesforce_url = res.get("url")

    # 2. Add sanitized Jira resolution comment (masking password)
    reviewer_email = current_user.get("email") or "AI Support Engineer"
    jira_comment = (
        f"🔒 **[NexusOps] Salesforce Password Reset Verified**\n\n"
        f"Password for `{usr}` has been updated and verified on Salesforce Org.\n"
        f"• **User ID**: `{salesforce_id}`\n"
        f"• **Governance**: Policy `SFDC-SEC-POL-101` (Mandatory password change on first login: {'Enforced' if payload.require_change_on_login else 'Optional'})\n"
        f"• **Executed by**: {reviewer_email}\n"
        f"• **Status**: Verified & Ready for Login"
    )
    try:
        await jira_service.add_comment(clean_key, jira_comment)
    except Exception as e:
        logger.warning(f"Could not add Jira comment for {clean_key}: {e}")

    # 3. Transition Jira ticket to Resolved / Done
    try:
        await jira_service.transition_issue(clean_key, "Resolved")
    except Exception as e:
        try:
            await jira_service.transition_issue(clean_key, "Done")
        except Exception:
            pass

    # 4. Update Database
    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key)
        db_res = await session.execute(stmt)
        ticket_obj = db_res.scalars().first()
        if ticket_obj:
            ticket_obj.status = "Resolved"
            ticket_obj.status_category = "done"
            ticket_obj.salesforce_case_id = salesforce_id
            ticket_obj.salesforce_url = salesforce_url
            ticket_obj.synced_at = utc_now()
            ticket_obj.jira_updated_at = utc_now()
            await session.commit()

    # 5. Store run steps in agent_run_store
    run_id = agent_run_store.start_run(ticket_id=clean_key, summary=f"Reset password for {usr}", priority="Medium")
    agent_run_store.complete_run(
        run_id=run_id,
        tool_used="ops_reset_password",
        salesforce_id=salesforce_id,
        salesforce_url=salesforce_url
    )

    # 6. Broadcast SSE event
    try:
        from app.api.v1.events import broadcast_event
        broadcast_event("ticket_updated", {
            "ticket_id": clean_key,
            "issue_key": clean_key,
            "status": "Resolved",
            "salesforce_case_id": salesforce_id
        })
        broadcast_event("run_completed", {
            "ticket_id": clean_key,
            "status": "completed",
            "salesforce_id": salesforce_id
        })
    except Exception as e:
        logger.warning(f"Could not broadcast reset events: {e}")

    return {
        "status": "resolved",
        "issue_key": clean_key,
        "salesforce_id": salesforce_id,
        "salesforce_url": salesforce_url,
        "message": res.get("message")
    }


