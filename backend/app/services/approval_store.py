import time
import hashlib
import json
import uuid
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Set
from fastapi import HTTPException
from sqlalchemy import select, update, delete, desc

from app.db.session import SyncSessionLocal, AsyncSessionLocal
from app.models.db_models import Approval, Ticket, Project, utc_now

logger = logging.getLogger("approval_store")
logger.setLevel(logging.INFO)


class ApprovalStore:
    """
    Authoritative Database-Backed & Concurrency-Safe Store for staged pending plans,
    plan hashes, single-use approvals, expiration enforcement, and replay prevention.
    Persists all approval records directly to PostgreSQL with in-memory fallback.
    """

    def __init__(self):
        # Fallback memory cache for offline tests without PostgreSQL
        self._fallback_pending: Dict[str, Dict[str, Any]] = {}
        self._fallback_approvals: Dict[str, Dict[str, Any]] = {}
        self._fallback_used_hashes: Set[tuple] = set()
        self._pending_plans: Dict[str, Dict[str, Any]] = self._fallback_pending
        self._approvals: Dict[str, Dict[str, Any]] = self._fallback_approvals
        self._used_hashes: Set[tuple] = self._fallback_used_hashes

    def compute_plan_hash(self, issue_key: str, plan_data: Dict[str, Any]) -> str:
        """
        Computes deterministic SHA-256 hash over ticket key, family, target user, operations, and proposed steps.
        """
        clean_key = issue_key.upper().strip()
        normalized = {
            "issue_key": clean_key,
            "family": plan_data.get("family", ""),
            "target_user_id": plan_data.get("target_user_id", ""),
            "env": plan_data.get("env", "sandbox"),
            "operations": plan_data.get("operations", []),
            "proposed_plan": plan_data.get("proposed_plan") or plan_data.get("proposed_steps") or []
        }
        serialized = json.dumps(normalized, sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def stage_pending_plan(self, issue_key: str, plan_data: Dict[str, Any], ttl_seconds: int = 3600) -> str:
        """
        Stages a pending plan for a ticket awaiting human approval. Computes and attaches plan_hash.
        Persists authoritative record into PostgreSQL approvals table.
        """
        clean_key = issue_key.upper().strip()
        ops = plan_data.get("operations", [])
        proposed = plan_data.get("proposed_plan") or plan_data.get("proposed_steps") or []

        if ops and not proposed:
            proposed = []
            for idx, op in enumerate(ops):
                op_type = op.get("op", "operation")
                u_name = op.get("username_or_email") or op.get("email") or plan_data.get("target_user_id") or "Target User"
                ps_name = op.get("permission_set_name") or op.get("permission_set_label") or op.get("profile_name") or "Entitlement"
                proposed.append({
                    "step_number": idx + 1,
                    "target_system": "Salesforce",
                    "action": op_type,
                    "object_name": ps_name,
                    "arguments": op,
                    "risk_level": "MEDIUM"
                })

        if not ops and not proposed:
            logger.warning(f"[ApprovalStore] Refusing to stage empty plan for {clean_key}")
            raise HTTPException(status_code=400, detail=f"Cannot stage plan for {clean_key}: Zero executable operations provided.")

        plan_hash = self.compute_plan_hash(clean_key, plan_data)
        raw_t = plan_data.get("raw_ticket", {})
        reporter_obj = raw_t.get("fields", {}).get("reporter", {}) if isinstance(raw_t.get("fields"), dict) else {}
        req_email = reporter_obj.get("emailAddress") or plan_data.get("requester_email") or "reporter@company.com"
        req_id = reporter_obj.get("accountId") or reporter_obj.get("name") or plan_data.get("requester_id") or "jira_user_01"

        now_utc = utc_now()
        exp_utc = now_utc + timedelta(seconds=ttl_seconds)

        staged_plan = {
            **plan_data,
            "issue_key": clean_key,
            "status": "PENDING_APPROVAL",
            "plan_hash": plan_hash,
            "requester_id": req_id,
            "requester_email": req_email,
            "proposed_plan": proposed,
            "proposed_steps": proposed,
            "requested_at": now_utc.isoformat(),
            "expires_at": exp_utc.isoformat(),
            "created_at": now_utc.timestamp()
        }
        # 1. Attempt database persistence in PostgreSQL
        try:
            with SyncSessionLocal() as session:
                # Ensure parent ticket exists in DB to prevent foreign key errors
                ticket_stmt = select(Ticket).where(Ticket.id == clean_key)
                ticket_rec = session.execute(ticket_stmt).scalar_one_or_none()
                if not ticket_rec:
                    proj_key = clean_key.split("-")[0] if "-" in clean_key else "KAN"
                    # Ensure project exists
                    proj_stmt = select(Project).where(Project.jira_project_key == proj_key)
                    proj_rec = session.execute(proj_stmt).scalar_one_or_none()
                    if not proj_rec:
                        new_proj = Project(
                            id=f"proj_{proj_key}",
                            jira_project_key=proj_key,
                            jira_project_id="10000",
                            name=f"Project {proj_key}",
                            enabled=True
                        )
                        session.add(new_proj)
                        session.flush()

                    new_ticket = Ticket(
                        id=clean_key,
                        jira_issue_id=clean_key,
                        jira_project_key=proj_key,
                        summary=raw_t.get("fields", {}).get("summary") if isinstance(raw_t.get("fields"), dict) else (raw_t.get("summary") or f"Ticket {clean_key}"),
                        status="Pending Approval",
                        jira_created_at=now_utc,
                        jira_updated_at=now_utc
                    )
                    session.add(new_ticket)
                    session.flush()

                # Check if an existing pending approval exists for this ticket
                appr_stmt = select(Approval).where(
                    Approval.ticket_id == clean_key,
                    Approval.status == "pending"
                ).order_by(desc(Approval.requested_at))
                existing_appr = session.execute(appr_stmt).scalars().first()

                if existing_appr:
                    existing_appr.plan_hash = plan_hash
                    existing_appr.proposed_plan = staged_plan
                    existing_appr.requester_id = req_id
                    existing_appr.requester_email = req_email
                    existing_appr.requested_at = now_utc
                    existing_appr.expires_at = exp_utc
                    existing_appr.status = "pending"
                else:
                    new_appr = Approval(
                        id=str(uuid.uuid4()),
                        ticket_id=clean_key,
                        plan_hash=plan_hash,
                        proposed_plan=staged_plan,
                        status="pending",
                        requester_id=req_id,
                        requester_email=req_email,
                        requested_at=now_utc,
                        expires_at=exp_utc
                    )
                    session.add(new_appr)

                session.commit()
                logger.info(f"[ApprovalStore] Persisted DB approval for {clean_key} (Hash: {plan_hash[:12]}..., Expires: {exp_utc.isoformat()})")
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB persistence notice (using memory fallback): {db_err}")

        # Update memory fallback and collections
        self._fallback_pending[clean_key] = staged_plan
        self._pending_plans[clean_key] = staged_plan
        logger.info(f"[ApprovalStore] Staged plan for {clean_key} (Hash: {plan_hash[:12]}..., Status: PENDING_APPROVAL)")
        try:
            from app.api.v1.events import broadcast_event
            broadcast_event("plan_staged", {"ticket_id": clean_key, "status": "Pending Approval", "plan": staged_plan})
        except Exception as e:
            logger.warning(f"Could not broadcast SSE: {e}")
        return plan_hash

    def get_pending_plan(self, issue_key: str) -> Optional[Dict[str, Any]]:
        """
        Retrieves the staged plan from PostgreSQL.
        Enforces expiration: if expired, marks status as 'expired' in DB.
        """
        clean_key = issue_key.upper().strip()

        # 1. Query PostgreSQL
        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()

                if appr:
                    if appr.status == "executed_verified":
                        return None
                    now_utc = utc_now()
                    # Check expiration
                    if appr.status == "pending" and appr.expires_at and now_utc > appr.expires_at:
                        appr.status = "expired"
                        session.commit()
                        logger.info(f"[ApprovalStore] Plan for {clean_key} marked expired in DB.")
                        plan = dict(appr.proposed_plan)
                        plan["status"] = "expired"
                        return plan

                    plan = dict(appr.proposed_plan)
                    plan["status"] = "PENDING_APPROVAL" if appr.status == "pending" else appr.status.upper()
                    plan["plan_hash"] = appr.plan_hash
                    if appr.expires_at:
                        plan["expires_at"] = appr.expires_at.isoformat()
                    return plan
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB lookup notice: {db_err}")

        # 2. Memory fallback for offline tests
        return self._fallback_pending.get(clean_key)

    def record_approval(
        self,
        issue_key: str,
        reviewer_id: str,
        reviewer_email: str,
        client_plan_hash: str
    ) -> Dict[str, Any]:
        """
        Validates and records a single-use approval atomically in PostgreSQL.
        
        Security Controls Enforced:
        1. Mandatory plan_hash: raises 400 Bad Request if missing.
        2. Plan must exist in DB: raises 404 Not Found if missing.
        3. Expiration Check: raises 409 Conflict / 410 if expired.
        4. Replay Attack Prevention: raises 409 Conflict if already approved, rejected, or expired.
        5. Hash Verification: raises 409 Conflict if plan_hash does not match stored hash.
        6. Self-Approval Prevention: raises 403 Forbidden if reviewer is requester.
        7. Atomic DB concurrency update: guarantees exactly one concurrent approve succeeds.
        """
        clean_key = issue_key.upper().strip()

        now_utc = utc_now()

        # 1. Database validation & atomic transition
        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()

                if not appr:
                    # Check fallback memory if DB has no record
                    if clean_key in self._fallback_pending:
                        return self._record_approval_fallback(clean_key, reviewer_id, reviewer_email, client_plan_hash)
                    raise HTTPException(
                        status_code=404,
                        detail=f"No pending plan found awaiting approval for ticket {clean_key}."
                    )

                # Mandatory plan_hash check
                if not client_plan_hash or not str(client_plan_hash).strip():
                    raise HTTPException(
                        status_code=400,
                        detail="Security Error: 'plan_hash' is mandatory for approving a resolution plan."
                    )

                clean_hash = str(client_plan_hash).strip()

                # Replay / Status check
                if appr.status != "pending":
                    raise HTTPException(
                        status_code=409,
                        detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already '{appr.status}'."
                    )

                # Expiration check
                if appr.expires_at and now_utc > appr.expires_at:
                    appr.status = "expired"
                    session.commit()
                    raise HTTPException(
                        status_code=409,
                        detail=f"Approval Expired: Plan for ticket '{clean_key}' expired at {appr.expires_at.isoformat()}. Please generate a new plan."
                    )

                # Plan Hash Mismatch check
                if clean_hash != appr.plan_hash:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Plan Hash Mismatch: Provided hash '{clean_hash[:12]}' does not match stored plan hash '{appr.plan_hash[:12]}'."
                    )

                # Self-Approval check
                if reviewer_id and appr.requester_id and reviewer_id == appr.requester_id:
                    raise HTTPException(
                        status_code=403,
                        detail="Self-Approval Forbidden: Reviewer cannot approve a plan requested by themselves."
                    )
                if reviewer_email and appr.requester_email and reviewer_email.lower() == appr.requester_email.lower():
                    raise HTTPException(
                        status_code=403,
                        detail="Self-Approval Forbidden: Reviewer cannot approve a plan requested by themselves."
                    )

                # Atomic transition in DB
                upd_stmt = (
                    update(Approval)
                    .where(Approval.id == appr.id, Approval.status == "pending")
                    .values(
                        status="approved",
                        reviewer_id=reviewer_id,
                        reviewer_email=reviewer_email,
                        decided_at=now_utc
                    )
                )
                res = session.execute(upd_stmt)
                if res.rowcount != 1:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Concurrent Approval Conflict: Ticket '{clean_key}' was already decided by another concurrent request."
                    )

                # Update embedded proposed_plan status
                plan_copy = dict(appr.proposed_plan)
                plan_copy["status"] = "APPROVED"
                plan_copy["approver_email"] = reviewer_email
                plan_copy["reviewer_id"] = reviewer_id
                appr.proposed_plan = plan_copy

                session.commit()
                logger.info(f"[ApprovalStore] Recorded DB approval for {clean_key} by {reviewer_email} (Hash: {clean_hash[:12]})")

                # Mirror in memory
                self._fallback_approvals[(clean_key, clean_hash)] = {
                    "issue_key": clean_key,
                    "plan_hash": clean_hash,
                    "reviewer_id": reviewer_id,
                    "reviewer_email": reviewer_email,
                    "timestamp": now_utc.timestamp(),
                    "used": True
                }
                if clean_key in self._fallback_pending:
                    self._fallback_pending[clean_key]["status"] = "APPROVED"
                    self._fallback_pending[clean_key]["approver_email"] = reviewer_email

                return {
                    "issue_key": clean_key,
                    "plan_hash": clean_hash,
                    "reviewer_id": reviewer_id,
                    "reviewer_email": reviewer_email,
                    "timestamp": now_utc.timestamp(),
                    "used": True,
                    "status": "approved"
                }

        except HTTPException:
            raise
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB execution error during record_approval ({db_err}). Trying fallback.")
            return self._record_approval_fallback(clean_key, reviewer_id, reviewer_email, client_plan_hash)

    def _record_approval_fallback(
        self,
        clean_key: str,
        reviewer_id: str,
        reviewer_email: str,
        client_plan_hash: str
    ) -> Dict[str, Any]:
        """Fallback memory implementation for tests run without live DB."""
        # 1. Check if already approved / replay attack
        if client_plan_hash:
            scoped_key = (clean_key, client_plan_hash)
            if scoped_key in self._fallback_used_hashes or scoped_key in self._used_hashes:
                raise HTTPException(status_code=409, detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already consumed.")

        plan = self._fallback_pending.get(clean_key) or self._pending_plans.get(clean_key)
        if not plan:
            raise HTTPException(status_code=404, detail=f"No pending plan found awaiting approval for ticket {clean_key}.")

        # 2. Mandatory plan_hash check
        if not client_plan_hash or not str(client_plan_hash).strip():
            raise HTTPException(
                status_code=400,
                detail="Security Error: 'plan_hash' is mandatory for approving a resolution plan."
            )

        stored_hash = plan.get("plan_hash")
        scoped_key = (clean_key, stored_hash)

        if plan.get("status") in ["EXECUTED_VERIFIED", "expired"] or scoped_key in self._fallback_used_hashes or scoped_key in self._used_hashes:
            raise HTTPException(status_code=409, detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already consumed.")

        if client_plan_hash != stored_hash:
            raise HTTPException(status_code=409, detail=f"Plan Hash Mismatch: Provided hash '{client_plan_hash[:12]}' does not match stored plan hash '{stored_hash[:12]}'.")

        req_id = plan.get("requester_id")
        req_email = plan.get("requester_email")
        if reviewer_id and req_id and reviewer_id == req_id:
            raise HTTPException(status_code=403, detail="Self-Approval Forbidden: Reviewer cannot approve a plan requested by themselves.")
        if reviewer_email and req_email and reviewer_email.lower() == req_email.lower():
            raise HTTPException(status_code=403, detail="Self-Approval Forbidden: Reviewer cannot approve a plan requested by themselves.")

        now = time.time()
        rec = {
            "issue_key": clean_key,
            "plan_hash": stored_hash,
            "reviewer_id": reviewer_id,
            "reviewer_email": reviewer_email,
            "timestamp": now,
            "used": True,
            "status": "approved"
        }
        self._fallback_approvals[scoped_key] = rec
        self._fallback_used_hashes.add(scoped_key)
        self._approvals[scoped_key] = rec
        plan["status"] = "APPROVED"
        plan["approver_email"] = reviewer_email
        plan["reviewer_id"] = reviewer_id
        return rec

    def reject_approval(
        self,
        issue_key: str,
        reviewer_id: str,
        reviewer_email: str,
        reason: str = "Manual review required / Rejected by engineer"
    ) -> Dict[str, Any]:
        """Atomically marks the plan as rejected in PostgreSQL."""
        clean_key = issue_key.upper().strip()
        now_utc = utc_now()

        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key,
                    Approval.status == "pending"
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()

                if appr:
                    appr.status = "rejected"
                    appr.reviewer_id = reviewer_id
                    appr.reviewer_email = reviewer_email
                    appr.rejection_reason = reason
                    appr.decided_at = now_utc
                    session.commit()
                    logger.info(f"[ApprovalStore] Marked plan for {clean_key} as rejected in DB.")
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB rejection notice: {db_err}")

        if clean_key in self._fallback_pending:
            self._fallback_pending[clean_key]["status"] = "REJECTED"
        if clean_key in self._pending_plans:
            self._pending_plans[clean_key]["status"] = "REJECTED"

        return {"status": "rejected", "issue_key": clean_key, "reason": reason}

    def mark_execution_result(self, issue_key: str, verified: bool, exec_result: Dict[str, Any]):
        """
        Updates plan lifecycle status based on execution & readback verification:
        - If verified True: status becomes EXECUTED_VERIFIED, plan_hash is burned in _used_hashes, pending plan cleared.
        - If verified False: status becomes EXECUTED_FAILED, plan_hash is NOT burned so re-execution/plan revision can occur.
        """
        clean_key = issue_key.upper().strip()
        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()
                if appr:
                    appr.status = "executed_verified" if verified else "executed_failed"
                    if appr.proposed_plan:
                        plan_copy = dict(appr.proposed_plan)
                        plan_copy["status"] = "EXECUTED_VERIFIED" if verified else "EXECUTED_FAILED"
                        appr.proposed_plan = plan_copy
                    session.commit()
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB execution result update notice: {db_err}")

        plan = self._pending_plans.get(clean_key)
        if not plan:
            return

        stored_hash = plan.get("plan_hash")
        scoped_key = (clean_key, stored_hash)

        if verified:
            plan["status"] = "EXECUTED_VERIFIED"
            if stored_hash:
                self._used_hashes.add(scoped_key)
                if scoped_key in self._approvals:
                    self._approvals[scoped_key]["used"] = True
            logger.info(f"[ApprovalStore] Plan for {clean_key} EXECUTED_VERIFIED. Hash burned.")
            del self._pending_plans[clean_key]
        else:
            plan["status"] = "EXECUTED_FAILED"
            plan["last_execution_error"] = exec_result.get("error") or "Execution or readback verification failed"
            logger.warning(f"[ApprovalStore] Plan for {clean_key} EXECUTED_FAILED. Hash preserved for retry/new plan.")

    def reject_plan(self, issue_key: str, reviewer_id: str, reason: str = "Rejected by human reviewer"):
        clean_key = issue_key.upper().strip()
        plan = self._pending_plans.get(clean_key)
        if plan:
            plan["status"] = "REJECTED"
            plan["rejection_reason"] = reason
            logger.info(f"[ApprovalStore] Plan for {clean_key} REJECTED by {reviewer_id}.")
            del self._pending_plans[clean_key]

    def clear_ticket(self, issue_key: str):
        """Removes pending approval records for this ticket."""
        clean_key = issue_key.upper().strip()
        try:
            with SyncSessionLocal() as session:
                del_stmt = delete(Approval).where(
                    Approval.ticket_id == clean_key,
                    Approval.status == "pending"
                )
                session.execute(del_stmt)
                session.commit()
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB clear notice: {db_err}")

        self._fallback_pending.pop(clean_key, None)
        self._fallback_used_hashes = {k for k in self._fallback_used_hashes if k[0] != clean_key}
        self._fallback_approvals = {k: v for k, v in self._fallback_approvals.items() if k[0] != clean_key}
        if clean_key in self._pending_plans:
            del self._pending_plans[clean_key]
        self._used_hashes = {k for k in self._used_hashes if k[0] != clean_key}
        self._approvals = {k: v for k, v in self._approvals.items() if k[0] != clean_key}
        logger.info(f"[ApprovalStore] Cleared plans for {clean_key}")

approval_store = ApprovalStore()

