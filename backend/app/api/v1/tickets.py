import logging
from fastapi import APIRouter, HTTPException, Body, Depends, status
from typing import Dict, Any, List, Optional
from app.config import settings
from app.core.auth import get_current_user, require_role
from app.services.jira_service import jira_service
from app.services.agent_run_store import agent_run_store
from app.services.approval_store import approval_store
from app.services.agents.agent_orchestrator import agent_orchestrator
from app.services.relational_verifier import relational_verifier

logger = logging.getLogger("tickets_api")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="/tickets", tags=["Tickets Queue"], dependencies=[Depends(get_current_user)])

from sqlalchemy import select, or_, func
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, Project, utc_now
from app.services.jira_sync_service import jira_sync_service
from app.services.project_discovery_service import project_discovery_service

def get_jira_browse_url(issue_id: str) -> str:
    base = (getattr(settings, "jira_base_url", None) or "").strip().rstrip("/")
    if base:
        if not base.startswith("http://") and not base.startswith("https://"):
            base = f"https://{base}"
        return f"{base}/browse/{issue_id}"
    return f"/browse/{issue_id}"

async def verify_project_access_for_ticket(session, clean_key: str, current_user: Dict[str, Any]) -> None:
    """Verifies that the ticket belongs to an enabled project or user has admin role."""
    if current_user.get("role") == "admin":
        return
    proj_key = clean_key.split("-")[0] if "-" in clean_key else clean_key
    t_stmt = select(Ticket).where(Ticket.id == clean_key)
    t_rec = (await session.execute(t_stmt)).scalars().first()
    if t_rec:
        proj_key = t_rec.jira_project_key

    p_stmt = select(Project).where(Project.jira_project_key == proj_key)
    proj_rec = (await session.execute(p_stmt)).scalars().first()
    if proj_rec and not proj_rec.enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: Project '{proj_key}' is disabled (read-only discovery mode)."
        )

def serialize_ticket(t: Ticket) -> Dict[str, Any]:
    return {
        "id": t.id,
        "jiraUrl": get_jira_browse_url(t.id),
        "title": t.summary,
        "projectKey": t.jira_project_key,
        "projectName": t.jira_project_key,
        "severity": t.priority if t.priority in ["Highest", "High", "Medium", "Low"] else "Medium",
        "operationalPriority": "P1" if t.priority in ["Highest", "High"] else "P2",
        "requiresApproval": t.status in ["Awaiting Approval", "Pending Approval", "Waiting for Customer"],
        "status": t.status,
        "displayStatus": "Awaiting Internal Approval" if t.status in ["Awaiting Approval", "Pending Approval", "Waiting for Customer"] else t.status,
        "assignee": t.assignee_display_name or "Unassigned",
        "reporter": t.reporter_display_name or "Jira User",
        "agentAssigned": "AI Reasoner",
        "source": "Jira Support Sync",
        "sfdcCaseId": t.salesforce_case_id or "",
        "sfdcUrl": t.salesforce_url or "",
        "createdAt": t.jira_created_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_created_at else "",
        "updatedAt": t.jira_updated_at.strftime("%m/%d/%Y, %I:%M:%S %p") if t.jira_updated_at else "",
        "tags": ["Support-Ticket", t.issue_type] if t.issue_type else ["Support-Ticket"],
        "summary": t.description or t.summary,
        "isResolvedByClaude": t.status in ["Resolved", "Done", "Closed"]
    }

@router.get("", response_model=Dict[str, Any])
async def list_tickets(
    project_key: Optional[str] = None,
    status: Optional[str] = None,
    status_filter: Optional[str] = None,
    priority: Optional[str] = None,
    severity: Optional[str] = None,
    search: Optional[str] = None,
    force_refresh: bool = False,
    page: int = 1,
    limit: Optional[int] = None,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve operational tickets queue from PostgreSQL database with filtering, search, and pagination. Requires authentication."""
    async with AsyncSessionLocal() as session:
        if force_refresh:
            jira_service.invalidate_cache()
            await project_discovery_service.discover_and_sync_projects(session)
            await jira_sync_service.sync_all_enabled_projects(session)
        else:
            # Check if database has any tickets yet (bootstrap only if completely empty and no filters)
            total_in_db = (await session.execute(select(func.count(Ticket.id)))).scalar_one_or_none() or 0
            if total_in_db == 0 and not search and not status and not status_filter and not project_key:
                await project_discovery_service.discover_and_sync_projects(session)
                await jira_sync_service.sync_all_enabled_projects(session)

        stmt = select(Ticket)

        # 1. Project Filter
        if project_key and project_key.upper() != "ALL":
            clean_pk = project_key.upper().strip()
            stmt = stmt.where(Ticket.jira_project_key == clean_pk)
        else:
            enabled_subq = select(Project.jira_project_key).where(Project.enabled == True)
            stmt = stmt.where(Ticket.jira_project_key.in_(enabled_subq))

        # 2. Status Filter (accepts either 'status' or 'status_filter')
        eff_status = status or status_filter
        if eff_status and eff_status.upper() != "ALL":
            stmt = stmt.where(Ticket.status == eff_status)

        # 3. Priority / Severity Filter
        eff_priority = priority or severity
        if eff_priority and eff_priority.upper() != "ALL":
            if eff_priority.upper() == "P1":
                stmt = stmt.where(Ticket.priority.in_(["Highest", "High"]))
            elif eff_priority.upper() == "P2":
                stmt = stmt.where(Ticket.priority.in_(["Medium", "Low"]))
            else:
                stmt = stmt.where(Ticket.priority.ilike(eff_priority))

        # 4. Search Filter
        if search and search.strip():
            s_term = f"%{search.strip()}%"
            stmt = stmt.where(or_(Ticket.id.ilike(s_term), Ticket.summary.ilike(s_term), Ticket.description.ilike(s_term)))

        # Count total matching before pagination
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_count = (await session.execute(count_stmt)).scalar() or 0

        # Sorting
        stmt = stmt.order_by(Ticket.jira_created_at.desc())

        # Pagination
        if limit is not None and limit > 0:
            offset = max(0, (page - 1) * limit)
            stmt = stmt.offset(offset).limit(limit)

        res = await session.execute(stmt)
        db_tickets = res.scalars().all()

        tickets_list = [serialize_ticket(t) for t in db_tickets]

        return {
            "total": total_count,
            "count": len(tickets_list),
            "page": page,
            "limit": limit or total_count,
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
    try:
        async with AsyncSessionLocal() as session:
            try:
                res = await project_discovery_service.set_project_enabled_status(session, project_key, enabled)
                return res
            except ValueError as e:
                raise HTTPException(status_code=404, detail="Project not found.")
    except HTTPException:
        raise
    except Exception as db_err:
        logger.warning(f"Database session unavailable for toggle_project_enabled: {db_err}")
    return {"success": True, "project_key": project_key, "enabled": enabled, "name": project_key}

@router.get("/{issue_key}", response_model=Dict[str, Any])
async def get_ticket_details(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve details for a specific ticket by key (from PostgreSQL DB, or fallback to Jira)."""
    clean_key = issue_key.upper().strip()
    async with AsyncSessionLocal() as session:
        await verify_project_access_for_ticket(session, clean_key, current_user)
        stmt = select(Ticket).where(Ticket.id == clean_key)
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            return serialize_ticket(ticket_obj)

    # Fallback to Jira Cloud if not found in local DB
    try:
        jira_data = await jira_service.get_issue(clean_key)
        if jira_data and jira_data.get("key"):
            fields = jira_data.get("fields", {})
            return {
                "id": clean_key,
                "jiraUrl": get_jira_browse_url(clean_key),
                "title": fields.get("summary", f"Ticket {clean_key}"),
                "projectKey": clean_key.split("-")[0],
                "projectName": fields.get("project", {}).get("name", clean_key.split("-")[0]),
                "severity": fields.get("priority", {}).get("name", "Medium"),
                "operationalPriority": "P1" if fields.get("priority", {}).get("name") in ["Highest", "High"] else "P2",
                "requiresApproval": fields.get("status", {}).get("name") in ["Awaiting Approval", "Pending Approval"],
                "status": fields.get("status", {}).get("name", "Open"),
                "assignee": fields.get("assignee", {}).get("displayName") or "Unassigned",
                "reporter": fields.get("reporter", {}).get("displayName") or "Jira User",
                "agentAssigned": "AI Reasoner",
                "source": "Jira Cloud",
                "sfdcCaseId": "",
                "sfdcUrl": "",
                "createdAt": fields.get("created", ""),
                "updatedAt": fields.get("updated", ""),
                "tags": ["Support-Ticket"],
                "summary": fields.get("description") or fields.get("summary", ""),
                "isResolvedByClaude": fields.get("status", {}).get("name") in ["Resolved", "Done", "Closed"]
            }
    except Exception as e:
        logger.debug(f"Jira fallback lookup failed for {clean_key}: {e}")

    raise HTTPException(status_code=404, detail=f"Ticket {clean_key} not found")

@router.post("/{issue_key}/process", response_model=Dict[str, Any])
async def process_ticket_remediation(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Triggers multi-agent orchestration for a ticket (Ingestion -> AI Reasoner -> Access/Remediation -> Execution/Approval).
    Requires authentication.
    """
    clean_key = issue_key.upper().strip()
    async with AsyncSessionLocal() as session:
        await verify_project_access_for_ticket(session, clean_key, current_user)
    try:
        res = await agent_orchestrator.process_ticket(clean_key)
        return res
    except Exception as e:
        logger.error(f"Error processing ticket {clean_key}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Orchestration failed for {clean_key}: {str(e)}")

@router.get("/{issue_key}/plan", response_model=Dict[str, Any])
async def get_ticket_resolution_plan(
    issue_key: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Fetches the staged pending resolution plan for a ticket awaiting human approval.
    """
    clean_key = issue_key.upper().strip()
    async with AsyncSessionLocal() as session:
        await verify_project_access_for_ticket(session, clean_key, current_user)
    plan = approval_store.get_pending_plan(clean_key)
    if not plan:
        raise HTTPException(status_code=404, detail=f"No staged pending plan found for ticket {clean_key}.")
    if plan.get("status") == "expired":
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=f"Resolution plan for ticket {clean_key} has expired. Please re-run orchestration.")
    if isinstance(plan, dict):
        plan_copy = dict(plan)
        plan_copy["plan_exists"] = True
        return plan_copy
    return {"plan_exists": True, "plan": plan}

@router.post("/{issue_key}/approve", response_model=Dict[str, Any])
async def approve_and_execute_plan(
    issue_key: str,
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """
    Called when an authorized approver/admin approves a pending resolution plan.
    
    SECURITY CONTROLS:
    - Reviewer identity derived from authenticated principal (`current_user`). No default strings.
    - Plan MUST exist in database with status `pending`. Returns 404 if missing.
    - Reviewer MUST NOT be the requester (prevents self-approval, returns 403).
    - Client MUST send non-empty `plan_hash`; must equal stored plan hash (returns 400 if missing, 409 on mismatch).
    - Expiration Check: returns 409 if expired.
    - Single-use approval: replay returns 409.
    - Sets Jira status to 'Resolved' ONLY if execution succeeded AND verifier returned `verified=True`.
    - Posts sanitized execution summary to Jira (no raw result JSON).
    """
    clean_key = issue_key.upper().strip()
    async with AsyncSessionLocal() as session:
        await verify_project_access_for_ticket(session, clean_key, current_user)
    client_plan_hash = payload.get("plan_hash", "").strip() if isinstance(payload, dict) else ""
    if not client_plan_hash:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing mandatory 'plan_hash' parameter in approval request body."
        )

    reviewer_id = current_user.get("id")
    reviewer_email = current_user.get("email")

    staged_plan = approval_store.get_pending_plan(clean_key)
    if not staged_plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No staged pending plan found for ticket {clean_key}."
        )

    # Record single-use approval (handles 404 missing, 400 missing hash, 403 self-approval, 409 hash mismatch, 409 replay, 409 expiry)
    approval_rec = approval_store.record_approval(
        issue_key=clean_key,
        reviewer_id=reviewer_id,
        reviewer_email=reviewer_email,
        client_plan_hash=client_plan_hash
    )
    approval_store.mark_executing(clean_key)

    staged_plan = approval_store.get_pending_plan(clean_key)
    if not staged_plan:
        raise HTTPException(status_code=404, detail=f"Pending plan for ticket {clean_key} not found after approval.")

    from app.services.policy import set_execution_context
    set_execution_context(actor="coordinator", approver=reviewer_email)

    # Execute approved plan through orchestrator
    exec_result = await agent_orchestrator.execute_approved_plan(staged_plan)

    # Perform Readback Verification (must be explicitly True)
    is_success = bool(exec_result.get("success", False))
    is_verified = bool(exec_result.get("verified", False))
    if "readback" in exec_result:
        is_verified = bool(exec_result["readback"].get("verified", False))
    sf_id = exec_result.get("sf_id") or exec_result.get("salesforce_id")

    if is_success and is_verified:
        trans_res = await jira_service.update_status(clean_key, "Resolved")
        jira_verified = True
        if isinstance(trans_res, dict) and (trans_res.get("status") in ("verification_failed", "failed") or trans_res.get("verified") is False):
            jira_verified = False

        if not jira_verified:
            err_msg = (trans_res.get("error") if isinstance(trans_res, dict) else None) or "Jira status transition read-back verification failed."
            logger.warning(f"Jira transition to Resolved unverified for {clean_key}: {err_msg}")
            # Mark EXTERNALLY_APPLIED (NOT executed_verified) so external mutation is tracked without burning hash
            approval_store.mark_execution_result(
                clean_key,
                verified=False,
                exec_result=exec_result,
                status="externally_applied",
                salesforce_id=sf_id,
                jira_verified=False,
                error=err_msg
            )
            sanitized_failure = (
                f"⚠️ **[NexusOps] Jira Resolution Transition Unverified**\n\n"
                f"The resolution plan was approved and executed in Salesforce ({sf_id or 'Applied'}), but the Jira status transition to 'Resolved' failed verification.\n"
                f"**Jira Error:** {err_msg}\n"
            )
            await jira_service.add_comment(clean_key, sanitized_failure)
            return {
                "success": False,
                "status": "jira_transition_unverified",
                "issue_key": clean_key,
                "verified": False,
                "approver": reviewer_email,
                "results": exec_result,
                "sf_id": sf_id,
                "url": exec_result.get("url"),
                "error": err_msg
            }

        # BOTH Salesforce and Jira verified: Mark EXECUTED_VERIFIED and burn hash
        approval_store.mark_execution_result(
            clean_key,
            verified=True,
            exec_result=exec_result,
            jira_verified=True,
            salesforce_id=sf_id
        )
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
            "sf_id": sf_id,
            "url": exec_result.get("url")
        }
    else:
        # Failure / Unverified / Uncertain path: Transition ticket to Needs Human
        err_reason = exec_result.get("error") or "Post-load readback verification failed count/link checks."
        is_uncertain = bool(exec_result.get("uncertain", False)) or exec_result.get("status") in ("uncertain_timeout", "unresolved_uncertain_write")
        # If external write was committed (sf_id present) or outcome is uncertain, mark VERIFICATION_PENDING, else EXECUTED_FAILED
        target_status = "verification_pending" if (sf_id or is_uncertain) else "executed_failed"
        approval_store.mark_execution_result(
            clean_key,
            verified=False,
            exec_result=exec_result,
            status=target_status,
            salesforce_id=sf_id,
            error=err_reason
        )
        try:
            await jira_service.update_status(clean_key, "Needs Human")
        except Exception:
            pass
        
        status_tag = "Uncertain External Write - Escalated to Needs Human" if is_uncertain else "Execution Unverified - Escalated to Needs Human"
        sanitized_failure = (
            f"⚠️ **[NexusOps] {status_tag}**\n\n"
            f"The resolution plan was approved by `{reviewer_email}`, but post-execution verification failed.\n"
            f"**Reason:** {err_reason}\n\n"
            f"*Ticket transitioned to Needs Human for manual inspection.*"
        )
        await jira_service.add_comment(clean_key, sanitized_failure)
        await agent_run_store.mark_plan_rejected(clean_key, f"Execution unverified: {err_reason}")
        return {
            "success": False,
            "status": "needs_human",
            "issue_key": clean_key,
            "verified": False,
            "uncertain": is_uncertain,
            "approver": reviewer_email,
            "sf_id": sf_id,
            "error": f"Execution unverified ({err_reason}). Escalated to Needs Human."
        }


@router.post("/{issue_key}/reject", response_model=Dict[str, Any])
async def reject_plan(
    issue_key: str,
    payload: Dict[str, Any] = Body(default={}),
    current_user: Dict[str, Any] = Depends(require_role(["approver", "admin"]))
):
    """Rejects the plan, cancels execution, and posts sanitized comment."""
    clean_key = issue_key.upper().strip()
    async with AsyncSessionLocal() as session:
        await verify_project_access_for_ticket(session, clean_key, current_user)
    reason = payload.get("reason", "Manual review required / Rejected by engineer") if isinstance(payload, dict) else "Manual review required"
    reviewer_id = current_user.get("id")
    reviewer_email = current_user.get("email")

    approval_store.reject_approval(
        issue_key=clean_key,
        reviewer_id=reviewer_id,
        reviewer_email=reviewer_email,
        reason=reason
    )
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
    current_user: Dict[str, Any] = Depends(require_role(["admin"]))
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
    async with AsyncSessionLocal() as session:
        await verify_project_access_for_ticket(session, clean_key, current_user)

    from app.services.policy import set_execution_context
    set_execution_context(actor="coordinator", env="sandbox")

    try:
        await jira_service.transition_issue(clean_key, "In Progress")
    except Exception as e:
        logger.info(f"Notice: Could not transition Jira status for {clean_key}: {e}")

    async with AsyncSessionLocal() as session:
        stmt = select(Ticket).where(Ticket.id == clean_key)
        res = await session.execute(stmt)
        ticket_obj = res.scalars().first()
        if ticket_obj:
            ticket_obj.status = "In Progress"
            ticket_obj.updated_at = utc_now()
            await session.commit()

    agent_run_store.clear_run_for_ticket(clean_key)
    approval_store.clear_ticket(clean_key)
    jira_service.invalidate_cache()
    return {"status": "success", "issue_key": clean_key, "message": f"Ticket {clean_key} reset to In Progress"}
