import time
import hashlib
import json
import uuid
import logging
import threading
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Set
from fastapi import HTTPException, status
from sqlalchemy import select, update, delete, desc

from app.db.session import SyncSessionLocal, AsyncSessionLocal
from app.models.db_models import Approval, Ticket, Project, utc_now
from app.config import settings

logger = logging.getLogger("approval_store")
logger.setLevel(logging.INFO)


class ApprovalStore:
    """
    Authoritative Database-Backed & Concurrency-Safe Store for staged pending plans,
    plan hashes, single-use approvals, expiration enforcement, and replay prevention.
    Persists all approval records directly to PostgreSQL.
    Fails closed in production/staging when PostgreSQL is unavailable.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._force_memory_mode: bool = False
        # Memory storage strictly for isolated testing/local development
        self._fallback_pending: Dict[str, Dict[str, Any]] = {}
        self._fallback_approvals: Dict[str, Dict[str, Any]] = {}
        self._fallback_used_hashes: Set[tuple] = set()
        self._pending_plans: Dict[str, Dict[str, Any]] = self._fallback_pending
        self._approvals: Dict[str, Dict[str, Any]] = self._fallback_approvals
        self._used_hashes: Set[tuple] = self._fallback_used_hashes

    def set_in_memory_mode(self, enabled: bool) -> None:
        """Explicitly enables or disables in-memory test store mode for unit test fixtures."""
        env_lower = str(settings.environment).strip().lower()
        if enabled and env_lower in ("production", "staging"):
            raise ValueError("In-memory mode cannot be enabled in production or staging.")
        self._force_memory_mode = enabled

    def is_memory_fallback_allowed(self) -> bool:
        """
        Determines if memory-backed store is permitted.
        Categorically false in production and staging environments.
        """
        env_lower = str(settings.environment).strip().lower()
        if env_lower in ("production", "staging"):
            return False
        return getattr(settings, "allow_in_memory_approvals", False) or self._force_memory_mode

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
        Fails closed in production/staging if database is unavailable.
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
        db_persisted = False
        try:
            with SyncSessionLocal() as session:
                # Ensure parent ticket exists in DB to prevent foreign key errors
                ticket_stmt = select(Ticket).where(Ticket.id == clean_key)
                ticket_rec = session.execute(ticket_stmt).scalar_one_or_none()
                if not ticket_rec:
                    proj_key = clean_key.split("-")[0] if "-" in clean_key else clean_key
                    proj_stmt = select(Project).where(Project.jira_project_key == proj_key)
                    proj_rec = session.execute(proj_stmt).scalar_one_or_none()
                    if not proj_rec:
                        new_proj = Project(
                            id=f"proj_{proj_key}",
                            jira_project_key=proj_key,
                            jira_project_id=f"proj_id_{proj_key}",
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
                db_persisted = True
                logger.info(f"[ApprovalStore] Persisted DB approval for {clean_key} (Hash: {plan_hash[:12]}..., Expires: {exp_utc.isoformat()})")
        except Exception as db_err:
            correlation_id = uuid.uuid4().hex[:12]
            if not self.is_memory_fallback_allowed():
                logger.error(f"[ApprovalStore] [CorrelationID: {correlation_id}] Authoritative persistence failed for {clean_key} in {settings.environment}: {type(db_err).__name__}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Durable approval persistence failed. Authoritative store unavailable. Correlation ID: {correlation_id}"
                )
            logger.warning(f"[ApprovalStore] [CorrelationID: {correlation_id}] DB persistence notice (using memory fallback in test/dev): {db_err}")

        # Update memory state (for caching or dev/test fallback)
        with self._lock:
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
        Fails closed in production/staging if database is unavailable.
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
                    if appr.status in ("executed_verified",):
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
            correlation_id = uuid.uuid4().hex[:12]
            if not self.is_memory_fallback_allowed():
                logger.error(f"[ApprovalStore] [CorrelationID: {correlation_id}] Authoritative lookup failed for {clean_key} in {settings.environment}: {type(db_err).__name__}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Durable approval lookup failed. Authoritative store unavailable. Correlation ID: {correlation_id}"
                )
            logger.warning(f"[ApprovalStore] [CorrelationID: {correlation_id}] DB lookup notice (using memory fallback in test/dev): {db_err}")

        # 2. Memory fallback for offline tests/local development
        with self._lock:
            plan = self._fallback_pending.get(clean_key)
            if plan:
                if plan.get("status") == "EXECUTED_VERIFIED":
                    return None
                exp_str = plan.get("expires_at")
                if exp_str:
                    try:
                        exp_dt = datetime.fromisoformat(exp_str)
                        if datetime.now(timezone.utc) > exp_dt:
                            plan["status"] = "expired"
                    except Exception:
                        pass
            return plan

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
        3. Expiration Check: raises 409 Conflict if expired.
        4. Replay Attack Prevention: raises 409 Conflict if already approved, rejected, or expired.
        5. Hash Verification: raises 409 Conflict if plan_hash does not match stored hash.
        6. Self-Approval Prevention: raises 403 Forbidden if reviewer is requester.
        7. Atomic DB concurrency update with row-locking: guarantees exactly one concurrent approve succeeds.
        8. Fails closed in production/staging if database write fails.
        """
        clean_key = issue_key.upper().strip()
        now_utc = utc_now()

        # 1. Database validation & atomic transition
        try:
            with SyncSessionLocal() as session:
                # Row-locking to ensure strict concurrency isolation
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at)).with_for_update()
                appr = session.execute(stmt).scalars().first()

                if not appr:
                    if self.is_memory_fallback_allowed() and clean_key in self._fallback_pending:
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

                # Expiration check (before replay check so expired plans return 409 Expired)
                if appr.status == "expired" or (appr.expires_at and now_utc > appr.expires_at):
                    appr.status = "expired"
                    session.commit()
                    raise HTTPException(
                        status_code=409,
                        detail=f"Approval Expired: Plan for ticket '{clean_key}' expired at {appr.expires_at.isoformat() if appr.expires_at else 'unknown'}. Please generate a new plan."
                    )

                # Concurrency & Replay / Status check
                if appr.status == "executing":
                    raise HTTPException(
                        status_code=409,
                        detail=f"Concurrent Execution In Progress: Ticket '{clean_key}' is actively executing."
                    )
                if appr.status == "executed_verified":
                    raise HTTPException(
                        status_code=409,
                        detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already 'executed_verified'."
                    )
                if appr.status not in ("pending", "externally_applied", "verification_pending"):
                    raise HTTPException(
                        status_code=409,
                        detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already '{appr.status}'."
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
                    .where(Approval.id == appr.id, Approval.status.in_(["pending", "externally_applied", "verification_pending"]))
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
                with self._lock:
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
            correlation_id = uuid.uuid4().hex[:12]
            if not self.is_memory_fallback_allowed():
                logger.error(f"[ApprovalStore] [CorrelationID: {correlation_id}] Authoritative approval record failed for {clean_key} in {settings.environment}: {type(db_err).__name__}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Durable approval recording failed. Authoritative store unavailable. Correlation ID: {correlation_id}"
                )
            logger.warning(f"[ApprovalStore] [CorrelationID: {correlation_id}] DB execution error during record_approval ({db_err}). Trying test fallback.")
            return self._record_approval_fallback(clean_key, reviewer_id, reviewer_email, client_plan_hash)

    def _record_approval_fallback(
        self,
        clean_key: str,
        reviewer_id: str,
        reviewer_email: str,
        client_plan_hash: str
    ) -> Dict[str, Any]:
        """Thread-safe fallback memory implementation for tests run without live DB."""
        with self._lock:
            # 1. Mandatory plan_hash check
            if not client_plan_hash or not str(client_plan_hash).strip():
                raise HTTPException(
                    status_code=400,
                    detail="Security Error: 'plan_hash' is mandatory for approving a resolution plan."
                )

            # 2. Check if already approved / replay attack
            scoped_key = (clean_key, client_plan_hash)
            if scoped_key in self._fallback_used_hashes or scoped_key in self._used_hashes:
                raise HTTPException(status_code=409, detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already consumed.")

            plan = self._fallback_pending.get(clean_key) or self._pending_plans.get(clean_key)
            if not plan:
                raise HTTPException(status_code=404, detail=f"No pending plan found awaiting approval for ticket {clean_key}.")

            stored_hash = plan.get("plan_hash")
            scoped_stored_key = (clean_key, stored_hash)

            # Expiration check (before replay check so expired plans return 409 Expired)
            is_expired = False
            if plan.get("status") == "expired":
                is_expired = True
            else:
                exp_str = plan.get("expires_at")
                if exp_str:
                    try:
                        exp_dt = datetime.fromisoformat(exp_str)
                        if datetime.now(timezone.utc) > exp_dt:
                            plan["status"] = "expired"
                            is_expired = True
                    except Exception:
                        pass

            if is_expired:
                raise HTTPException(status_code=409, detail=f"Approval Expired: Plan for ticket '{clean_key}' expired. Please generate a new plan.")

            # Replay check
            status_lower = str(plan.get("status", "")).lower()
            if status_lower == "executing":
                raise HTTPException(status_code=409, detail=f"Concurrent Execution In Progress: Ticket '{clean_key}' is actively executing.")
            if status_lower == "executed_verified":
                raise HTTPException(status_code=409, detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already 'executed_verified'.")
            if status_lower == "approved":
                raise HTTPException(status_code=409, detail=f"Concurrent Approval Conflict: Ticket '{clean_key}' is already approved.")
            if status_lower in ("rejected",) or (status_lower not in ("pending", "externally_applied", "verification_pending") and (scoped_stored_key in self._fallback_used_hashes or scoped_stored_key in self._used_hashes)):
                raise HTTPException(status_code=409, detail=f"Replay Attack Prevented: Approval for ticket '{clean_key}' is already '{plan.get('status')}'.")

            # Plan Hash Mismatch check
            if client_plan_hash != stored_hash:
                raise HTTPException(status_code=409, detail=f"Plan Hash Mismatch: Provided hash '{client_plan_hash[:12]}' does not match stored plan hash '{stored_hash[:12]}'.")

            # Self-Approval check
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
                "used": False,
                "status": "approved"
            }
            self._fallback_approvals[scoped_stored_key] = rec
            self._approvals[scoped_stored_key] = rec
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
            correlation_id = uuid.uuid4().hex[:12]
            if not self.is_memory_fallback_allowed():
                logger.error(f"[ApprovalStore] [CorrelationID: {correlation_id}] Authoritative rejection update failed for {clean_key} in {settings.environment}: {db_err}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Durable approval rejection failed. Authoritative store unavailable. Correlation ID: {correlation_id}"
                )
            logger.warning(f"[ApprovalStore] [CorrelationID: {correlation_id}] DB rejection notice: {db_err}")

        with self._lock:
            if clean_key in self._fallback_pending:
                self._fallback_pending[clean_key]["status"] = "REJECTED"
            if clean_key in self._pending_plans:
                self._pending_plans[clean_key]["status"] = "REJECTED"

        return {"status": "rejected", "issue_key": clean_key, "reason": reason}

    def mark_executing(self, issue_key: str):
        """Transitions plan status to EXECUTING in DB and memory to prevent concurrent replay."""
        clean_key = issue_key.upper().strip()
        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()
                if appr:
                    appr.status = "executing"
                    if appr.proposed_plan:
                        plan_copy = dict(appr.proposed_plan)
                        plan_copy["status"] = "EXECUTING"
                        appr.proposed_plan = plan_copy
                    session.commit()
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] mark_executing notice: {db_err}")

        with self._lock:
            if clean_key in self._pending_plans:
                self._pending_plans[clean_key]["status"] = "EXECUTING"
            if clean_key in self._fallback_pending:
                self._fallback_pending[clean_key]["status"] = "EXECUTING"

    def mark_externally_applied(self, issue_key: str, salesforce_id: str, details: Optional[Dict[str, Any]] = None):
        """
        Durably marks that an external write (e.g. in Salesforce) was successfully committed.
        Persists salesforce_id and execution state immediately to PostgreSQL and parent Ticket model.
        """
        clean_key = issue_key.upper().strip()
        now_utc = utc_now()
        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()
                if appr:
                    appr.status = "externally_applied"
                    plan_copy = dict(appr.proposed_plan or {})
                    plan_copy["status"] = "EXTERNALLY_APPLIED"
                    plan_copy["applied_sf_id"] = salesforce_id
                    plan_copy["salesforce_id"] = salesforce_id
                    plan_copy["external_applied_at"] = now_utc.isoformat()
                    if details:
                        plan_copy["external_details"] = details
                    appr.proposed_plan = plan_copy

                t_stmt = select(Ticket).where(Ticket.id == clean_key)
                ticket_rec = session.execute(t_stmt).scalar_one_or_none()
                if ticket_rec:
                    ticket_rec.salesforce_case_id = salesforce_id
                    if details and details.get("url"):
                        ticket_rec.salesforce_url = details["url"]

                session.commit()
                logger.info(f"[ApprovalStore] Durably recorded EXTERNALLY_APPLIED for {clean_key} (SF ID: {salesforce_id})")
        except Exception as db_err:
            correlation_id = uuid.uuid4().hex[:12]
            if not self.is_memory_fallback_allowed():
                logger.error(f"[ApprovalStore] [CorrelationID: {correlation_id}] Failed to persist externally_applied state for {clean_key}: {db_err}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Durable state update failed. Authoritative store unavailable. Correlation ID: {correlation_id}"
                )
            logger.warning(f"[ApprovalStore] DB mark_externally_applied notice: {db_err}")

        with self._lock:
            for d in (self._pending_plans, self._fallback_pending):
                if clean_key in d:
                    d[clean_key]["status"] = "EXTERNALLY_APPLIED"
                    d[clean_key]["applied_sf_id"] = salesforce_id
                    d[clean_key]["salesforce_id"] = salesforce_id
                    d[clean_key]["external_applied_at"] = now_utc.isoformat()
                    if details:
                        d[clean_key]["external_details"] = details

    def mark_externally_uncertain(self, issue_key: str, details: Optional[Dict[str, Any]] = None, error: Optional[str] = None):
        """
        Durably records that an external write was dispatched but its outcome is uncertain (e.g. timeout).
        Sets status='verification_pending' and embeds uncertain_write=True in proposed_plan in PostgreSQL.
        """
        clean_key = issue_key.upper().strip()
        now_utc = utc_now()
        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()
                if appr:
                    appr.status = "verification_pending"
                    plan_copy = dict(appr.proposed_plan or {})
                    plan_copy["status"] = "VERIFICATION_PENDING"
                    plan_copy["uncertain_write"] = True
                    plan_copy["uncertain_at"] = now_utc.isoformat()
                    if error:
                        plan_copy["uncertain_error"] = error
                        plan_copy["last_error"] = error
                    if details:
                        plan_copy["uncertain_details"] = details
                    appr.proposed_plan = plan_copy

                t_stmt = select(Ticket).where(Ticket.id == clean_key)
                ticket_rec = session.execute(t_stmt).scalar_one_or_none()
                if ticket_rec:
                    ticket_rec.status = "Needs Human"

                session.commit()
                logger.info(f"[ApprovalStore] Durably recorded EXTERNALLY_UNCERTAIN (verification_pending) for {clean_key}")
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB mark_externally_uncertain notice: {db_err}")

        with self._lock:
            for d in (self._pending_plans, self._fallback_pending):
                if clean_key in d:
                    d[clean_key]["status"] = "VERIFICATION_PENDING"
                    d[clean_key]["uncertain_write"] = True
                    d[clean_key]["uncertain_at"] = now_utc.isoformat()
                    if error:
                        d[clean_key]["uncertain_error"] = error
                        d[clean_key]["last_error"] = error
                    if details:
                        d[clean_key]["uncertain_details"] = details

    def mark_verification_pending(self, issue_key: str, salesforce_id: Optional[str] = None, reason: Optional[str] = None):
        """Marks that external write was applied, but readback verification is pending or uncertain."""
        clean_key = issue_key.upper().strip()
        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()
                if appr:
                    appr.status = "verification_pending"
                    plan_copy = dict(appr.proposed_plan or {})
                    plan_copy["status"] = "VERIFICATION_PENDING"
                    if salesforce_id:
                        plan_copy["applied_sf_id"] = salesforce_id
                        plan_copy["salesforce_id"] = salesforce_id
                    if reason:
                        plan_copy["verification_error"] = reason
                    appr.proposed_plan = plan_copy
                session.commit()
                logger.info(f"[ApprovalStore] Marked VERIFICATION_PENDING for {clean_key} (Reason: {reason})")
        except Exception as db_err:
            logger.warning(f"[ApprovalStore] DB mark_verification_pending notice: {db_err}")

        with self._lock:
            for d in (self._pending_plans, self._fallback_pending):
                if clean_key in d:
                    d[clean_key]["status"] = "VERIFICATION_PENDING"
                    if salesforce_id:
                        d[clean_key]["applied_sf_id"] = salesforce_id
                        d[clean_key]["salesforce_id"] = salesforce_id
                    if reason:
                        d[clean_key]["verification_error"] = reason

    def mark_execution_result(
        self,
        issue_key: str,
        verified: bool,
        exec_result: Dict[str, Any],
        status: Optional[str] = None,
        salesforce_id: Optional[str] = None,
        jira_verified: Optional[bool] = None,
        error: Optional[str] = None
    ):
        """
        Updates plan lifecycle status based on execution & readback verification:
        - If verified True AND jira_verified True: status becomes EXECUTED_VERIFIED, plan_hash burned in _used_hashes, pending plan cleared.
        - If verified True but jira_verified False: status becomes EXTERNALLY_APPLIED, plan_hash preserved with applied_sf_id.
        - If status explicitly specified: uses specified status ('externally_applied', 'verification_pending', 'executed_failed').
        - If outcome is uncertain: status becomes VERIFICATION_PENDING and uncertain_write=True is durably recorded.
        """
        clean_key = issue_key.upper().strip()
        sf_id = salesforce_id or exec_result.get("sf_id") or exec_result.get("salesforce_id")
        is_uncertain = bool(exec_result.get("uncertain", False)) or exec_result.get("status") in ("uncertain_timeout", "unresolved_uncertain_write")

        if status:
            target_status = status
        elif verified and (jira_verified is not False):
            target_status = "executed_verified"
        elif verified and jira_verified is False:
            target_status = "externally_applied"
        elif sf_id or is_uncertain:
            target_status = "verification_pending"
        else:
            target_status = "executed_failed"

        try:
            with SyncSessionLocal() as session:
                stmt = select(Approval).where(
                    Approval.ticket_id == clean_key
                ).order_by(desc(Approval.requested_at))
                appr = session.execute(stmt).scalars().first()
                if appr:
                    appr.status = target_status
                    if appr.proposed_plan:
                        plan_copy = dict(appr.proposed_plan)
                        plan_copy["status"] = target_status.upper()
                        if sf_id:
                            plan_copy["applied_sf_id"] = sf_id
                            plan_copy["salesforce_id"] = sf_id
                        if is_uncertain:
                            plan_copy["uncertain_write"] = True
                            plan_copy["uncertain_at"] = utc_now().isoformat()
                        elif target_status in ("executed_verified", "executed_failed"):
                            plan_copy.pop("uncertain_write", None)
                        if error:
                            plan_copy["last_error"] = error
                        appr.proposed_plan = plan_copy

                    if sf_id:
                        t_stmt = select(Ticket).where(Ticket.id == clean_key)
                        ticket_rec = session.execute(t_stmt).scalar_one_or_none()
                        if ticket_rec:
                            ticket_rec.salesforce_case_id = sf_id
                    session.commit()
        except Exception as db_err:
            correlation_id = uuid.uuid4().hex[:12]
            if not self.is_memory_fallback_allowed():
                logger.error(f"[ApprovalStore] [CorrelationID: {correlation_id}] Authoritative execution result update failed for {clean_key} in {settings.environment}: {db_err}")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Durable execution outcome update failed. Authoritative store unavailable. Correlation ID: {correlation_id}"
                )
            logger.warning(f"[ApprovalStore] [CorrelationID: {correlation_id}] DB execution result update notice: {db_err}")

        with self._lock:
            plan = self._pending_plans.get(clean_key) or self._fallback_pending.get(clean_key)
            if not plan:
                return

            stored_hash = plan.get("plan_hash")
            scoped_key = (clean_key, stored_hash)

            if target_status == "executed_verified":
                plan["status"] = "EXECUTED_VERIFIED"
                plan.pop("uncertain_write", None)
                if stored_hash:
                    self._used_hashes.add(scoped_key)
                    self._fallback_used_hashes.add(scoped_key)
                    if scoped_key in self._approvals:
                        self._approvals[scoped_key]["used"] = True
                logger.info(f"[ApprovalStore] Plan for {clean_key} EXECUTED_VERIFIED. Hash burned.")
                self._pending_plans.pop(clean_key, None)
                self._fallback_pending.pop(clean_key, None)
            elif target_status in ("externally_applied", "verification_pending"):
                plan["status"] = target_status.upper()
                if sf_id:
                    plan["applied_sf_id"] = sf_id
                    plan["salesforce_id"] = sf_id
                if is_uncertain:
                    plan["uncertain_write"] = True
                    plan["uncertain_at"] = utc_now().isoformat()
                plan["last_execution_error"] = error or exec_result.get("error") or "External write applied or uncertain, verification pending"
                logger.warning(f"[ApprovalStore] Plan for {clean_key} {target_status.upper()}. Hash preserved for reconciliation/retry.")
            else:
                plan["status"] = "EXECUTED_FAILED"
                plan.pop("uncertain_write", None)
                plan["last_execution_error"] = error or exec_result.get("error") or "Execution or readback verification failed"
                logger.warning(f"[ApprovalStore] Plan for {clean_key} EXECUTED_FAILED. Hash preserved for retry/new plan.")

    def reject_plan(self, issue_key: str, reviewer_id: str, reason: str = "Rejected by human reviewer"):
        clean_key = issue_key.upper().strip()
        with self._lock:
            plan = self._pending_plans.get(clean_key)
            if plan:
                plan["status"] = "REJECTED"
                plan["rejection_reason"] = reason
                logger.info(f"[ApprovalStore] Plan for {clean_key} REJECTED by {reviewer_id}.")
                self._pending_plans.pop(clean_key, None)
                self._fallback_pending.pop(clean_key, None)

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
            if not self.is_memory_fallback_allowed():
                logger.error(f"[ApprovalStore] DB clear failed: {db_err}")
                raise HTTPException(status_code=503, detail="Durable clearance failed.")
            logger.warning(f"[ApprovalStore] DB clear notice: {db_err}")

        with self._lock:
            self._fallback_pending.pop(clean_key, None)
            self._fallback_used_hashes = {k for k in self._fallback_used_hashes if k[0] != clean_key}
            self._fallback_approvals = {k: v for k, v in self._fallback_approvals.items() if k[0] != clean_key}
            self._pending_plans.pop(clean_key, None)
            self._used_hashes = {k for k in self._used_hashes if k[0] != clean_key}
            self._approvals = {k: v for k, v in self._approvals.items() if k[0] != clean_key}
            logger.info(f"[ApprovalStore] Cleared plans for {clean_key}")

approval_store = ApprovalStore()
