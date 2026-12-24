import copy
import hashlib
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import delete, select

from app.db.session import SyncSessionLocal
from app.models.db_models import PlanApproval, StagedPlan

logger = logging.getLogger("approval_store")
logger.setLevel(logging.INFO)

PENDING, RESOLVED = "pending", "resolved"
DECIDED = ("RESOLVED", "EXECUTED_VERIFIED", "COMPLETED", "REJECTED")


def _storable(data: Dict[str, Any]) -> Dict[str, Any]:
    """An independent, JSON-safe copy."""
    return json.loads(json.dumps(data, default=str))


class ApprovalStore:
    """
    Plans waiting for approval, who approved them, and which approvals have been used up.

    Stored in Postgres and limited to the current tenant, so a plan approved for one customer's
    KAN-1 can never be picked up for another's. These calls block: from async code, use
    run_blocking.

    STATE MACHINE STATES:
    - PENDING (PENDING_APPROVAL)
    - APPROVED_EXECUTING
    - EXECUTED_VERIFIED
    - EXECUTED_FAILED
    - REJECTED
    - EXPIRED
    """

    # ---------------------------------------------------------------- rows

    @staticmethod
    def _row(session, key: str, state: str, lock: bool = False) -> Optional[StagedPlan]:
        stmt = select(StagedPlan).where(StagedPlan.ticket_id == key, StagedPlan.state == state)
        return session.execute(stmt.with_for_update() if lock else stmt).scalar_one_or_none()

    def _put(self, session, key: str, state: str, plan: Dict[str, Any]) -> None:
        row = self._row(session, key, state, lock=True)
        if row:
            row.plan = _storable(plan)
        else:
            session.add(StagedPlan(ticket_id=key, state=state, plan=_storable(plan)))

    @staticmethod
    def _approval(session, key: str, plan_hash: str) -> Optional[PlanApproval]:
        return session.execute(select(PlanApproval).where(
            PlanApproval.ticket_id == key, PlanApproval.plan_hash == plan_hash
        )).scalar_one_or_none()

    # ---------------------------------------------------------------- plans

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

    def stage_pending_plan(self, issue_key: str, plan_data: Dict[str, Any]) -> str:
        """
        Stages a pending plan for a ticket awaiting human approval. Computes and attaches plan_hash.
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

        status_input = str(plan_data.get("status", "")).upper()
        if status_input in DECIDED or plan_data.get("requires_approval") is False:
            logger.info(f"[ApprovalStore] Plan for {clean_key} already {status_input}; recording in resolved plans without re-staging.")
            with SyncSessionLocal() as session:
                self._put(session, clean_key, RESOLVED, plan_data)
                session.commit()
            return plan_data.get("plan_hash") or ""

        raw_t = plan_data.get("raw_ticket", {})
        reporter_obj = raw_t.get("fields", {}).get("reporter", {}) if isinstance(raw_t.get("fields"), dict) else {}
        req_email = reporter_obj.get("emailAddress") or plan_data.get("requester_email") or "reporter@company.com"
        req_id = reporter_obj.get("accountId") or reporter_obj.get("name") or plan_data.get("requester_id") or "jira_user_01"

        staged_plan = {
            **plan_data,
            "issue_key": clean_key,
            "status": "PENDING_APPROVAL",
            "requester_id": req_id,
            "requester_email": req_email,
            "proposed_plan": proposed,
            "proposed_steps": proposed,
            "created_at": time.time()
        }
        plan_hash = self.compute_plan_hash(clean_key, staged_plan)
        staged_plan["plan_hash"] = plan_hash
        with SyncSessionLocal() as session:
            self._put(session, clean_key, PENDING, staged_plan)
            session.commit()
        logger.info(f"[ApprovalStore] Staged plan for {clean_key} (Hash: {plan_hash[:12]}..., Status: PENDING_APPROVAL)")

        try:
            from app.api.v1.events import broadcast_event
            broadcast_event("plan_staged", {
                "ticket_id": clean_key,
                "status": "Pending Approval",
                "plan": _storable(staged_plan)
            })
        except Exception as e:
            logger.warning(f"Could not broadcast plan_staged SSE event for {clean_key}: {e}")

        return plan_hash

    def get_pending_plan(self, issue_key: str, include_resolved: bool = False) -> Optional[Dict[str, Any]]:
        """A copy of the staged plan. Changing it changes nothing until it is staged again."""
        clean_key = issue_key.upper().strip()
        with SyncSessionLocal() as session:
            row = self._row(session, clean_key, PENDING)
            if not row and include_resolved:
                row = self._row(session, clean_key, RESOLVED)
            if row:
                return copy.deepcopy(row.plan)

        # Nothing staged here, but the run history may still hold a plan awaiting approval.
        from app.services.agent_run_store import agent_run_store
        persisted = agent_run_store.get_pending_plan_sync(clean_key)
        if not isinstance(persisted, dict) or not persisted:
            return None
        if str(persisted.get("status", "")).upper() in DECIDED or persisted.get("requires_approval") is False:
            return persisted if include_resolved else None
        if not (persisted.get("operations") or persisted.get("proposed_plan") or persisted.get("proposed_steps")):
            return None
        self.stage_pending_plan(clean_key, persisted)
        with SyncSessionLocal() as session:
            row = self._row(session, clean_key, PENDING)
            return copy.deepcopy(row.plan) if row else None

    # ---------------------------------------------------------------- approvals

    def record_approval(
        self,
        issue_key: str,
        reviewer_id: str,
        reviewer_email: str,
        client_plan_hash: str,
        ttl_seconds: int = 3600
    ) -> Dict[str, Any]:
        """
        Validates approval requirements:
        - Mandatory client_plan_hash present
        - Hashes match exactly
        - Replay prevention (only burned after verified success)
        - Self-approval check
        Sets status to APPROVED_EXECUTING.
        """
        clean_key = issue_key.upper().strip()
        if not client_plan_hash or not str(client_plan_hash).strip():
            raise HTTPException(
                status_code=400,
                detail="Missing mandatory 'plan_hash' parameter in approval request body."
            )
        self.get_pending_plan(clean_key)  # restores it from the run history if need be

        with SyncSessionLocal() as session:
            # Locked until commit, so two approvals of the same plan are decided one at a time.
            row = self._row(session, clean_key, PENDING, lock=True)
            if not row:
                raise HTTPException(status_code=404, detail=f"No pending plan found awaiting approval for ticket {clean_key}.")
            plan = copy.deepcopy(row.plan)
            stored_hash = plan.get("plan_hash")
            approval = self._approval(session, clean_key, stored_hash)

            # Replay Attack check -> HTTP 409 Conflict if already executed and verified
            if plan.get("status") == "EXECUTED_VERIFIED" or (approval and approval.consumed):
                raise HTTPException(
                    status_code=409,
                    detail=f"Replay Attack Prevented: Approval for plan hash '{stored_hash[:12]}' on ticket '{clean_key}' has already been consumed and verified."
                )

            # Hash mismatch check -> HTTP 409 Conflict
            if client_plan_hash.strip() != stored_hash:
                raise HTTPException(
                    status_code=409,
                    detail=f"Plan Hash Mismatch: Provided hash '{client_plan_hash[:12]}' does not match stored plan hash '{stored_hash[:12]}'."
                )

            # Self-approval check -> HTTP 403 Forbidden
            req_id = plan.get("requester_id")
            req_email = plan.get("requester_email")
            if (reviewer_id and req_id and reviewer_id == req_id) or (
                reviewer_email and req_email and reviewer_email.lower() == req_email.lower()
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Self-Approval Forbidden: Reviewer cannot approve a plan requested by themselves."
                )

            now = time.time()
            approval_rec = {
                "success": True,
                "approval_id": f"appr_{uuid.uuid4().hex[:12]}",
                "status": "APPROVED",
                "issue_key": clean_key,
                "plan_hash": stored_hash,
                "reviewer_id": reviewer_id,
                "reviewer_email": reviewer_email,
                "timestamp": now,
                "expires_at": now + ttl_seconds,
                "used": False
            }
            if approval:
                approval.record = approval_rec
            else:
                session.add(PlanApproval(ticket_id=clean_key, plan_hash=stored_hash, record=approval_rec))
            row.plan = {
                **plan,
                "status": "APPROVED_EXECUTING",
                "approver_email": reviewer_email,
                "reviewer_id": reviewer_id,
            }
            session.commit()

        logger.info(f"[ApprovalStore] Approved plan for {clean_key} by {reviewer_email} (Status: APPROVED_EXECUTING, Hash: {stored_hash[:12]})")
        return dict(approval_rec)

    def get_approval(self, issue_key: str, plan_hash: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """The approval for this exact plan, or the latest one on the ticket if no plan is given."""
        stmt = select(PlanApproval).where(PlanApproval.ticket_id == issue_key.upper().strip())
        if plan_hash is not None:
            stmt = stmt.where(PlanApproval.plan_hash == plan_hash)
        with SyncSessionLocal() as session:
            found = [r.record for r in session.execute(stmt).scalars() if r.record]
        if not found:
            return None
        return {"status": "APPROVED", **max(found, key=lambda r: r.get("timestamp") or 0)}

    def mark_execution_result(
        self,
        issue_key: str,
        verified: Optional[bool] = None,
        exec_result: Optional[Dict[str, Any]] = None,
        plan_hash: Optional[str] = None,
        result: Optional[Dict[str, Any]] = None,
        **kwargs
    ):
        """
        Updates plan lifecycle status based on execution & readback verification:
        - If verified True: status becomes EXECUTED_VERIFIED, the approval is used up, pending plan cleared.
        - If verified False: status becomes EXECUTED_FAILED, the approval is NOT used up so re-execution/plan revision can occur.
        """
        clean_key = issue_key.upper().strip()
        with SyncSessionLocal() as session:
            row = self._row(session, clean_key, PENDING, lock=True)
            if not row:
                return
            plan = copy.deepcopy(row.plan)

            final_result = exec_result or result or {}
            if verified is None:
                status_val = str(final_result.get("status", "")).upper()
                verified = status_val in ["COMPLETED", "PR_CREATED", "EXECUTED_VERIFIED", "SUCCESS"]

            if verified:
                plan["status"] = "EXECUTED_VERIFIED"
                plan["requires_approval"] = False
                stored_hash = plan_hash or plan.get("plan_hash")
                if stored_hash:
                    approval = self._approval(session, clean_key, stored_hash)
                    if approval:
                        approval.consumed = True
                        approval.record = {**approval.record, "used": True} if approval.record else None
                    else:
                        session.add(PlanApproval(ticket_id=clean_key, plan_hash=stored_hash, consumed=True))
                self._put(session, clean_key, RESOLVED, plan)
                session.delete(row)
                logger.info(f"[ApprovalStore] Plan for {clean_key} EXECUTED_VERIFIED. Hash burned.")
            else:
                plan["status"] = "EXECUTED_FAILED"
                plan["last_execution_error"] = str(
                    final_result.get("error") or final_result.get("error_details") or "Execution or readback verification failed"
                )
                row.plan = plan
                logger.warning(f"[ApprovalStore] Plan for {clean_key} EXECUTED_FAILED. Hash preserved for retry/new plan.")
            session.commit()

    def reject_plan(self, issue_key: str, reviewer_id: str, reason: str = "Rejected by human reviewer"):
        clean_key = issue_key.upper().strip()
        with SyncSessionLocal() as session:
            row = self._row(session, clean_key, PENDING, lock=True)
            if row:
                self._put(session, clean_key, RESOLVED, {**row.plan, "status": "REJECTED", "rejection_reason": reason})
                session.delete(row)
                session.commit()
                logger.info(f"[ApprovalStore] Plan for {clean_key} REJECTED by {reviewer_id}.")

    def pending_tickets(self) -> List[str]:
        with SyncSessionLocal() as session:
            return list(session.execute(select(StagedPlan.ticket_id).where(StagedPlan.state == PENDING)).scalars())

    def clear_ticket(self, issue_key: str):
        clean_key = issue_key.upper().strip()
        with SyncSessionLocal() as session:
            session.execute(delete(StagedPlan).where(StagedPlan.ticket_id == clean_key))
            session.execute(delete(PlanApproval).where(PlanApproval.ticket_id == clean_key))
            session.commit()
        logger.info(f"[ApprovalStore] Cleared plans for {clean_key}")

approval_store = ApprovalStore()
