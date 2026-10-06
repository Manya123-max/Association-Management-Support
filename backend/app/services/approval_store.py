import time
import hashlib
import json
import logging
from typing import Dict, Any, List, Optional, Set
from fastapi import HTTPException

logger = logging.getLogger("approval_store")
logger.setLevel(logging.INFO)

class ApprovalStore:
    """
    In-memory and persistent store for staged pending plans, plan hashes, single-use approvals, and replay prevention.
    """

    def __init__(self):
        self._pending_plans: Dict[str, Dict[str, Any]] = {}
        self._approvals: Dict[str, Dict[str, Any]] = {}  # (issue_key, plan_hash) -> approval details
        self._used_hashes: Set[tuple] = set()  # (issue_key, plan_hash)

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
        Preserves all plan properties (operations, family, target_user_id, before, expected_after, etc.).
        """
        clean_key = issue_key.upper().strip()
        ops = plan_data.get("operations", [])
        proposed = plan_data.get("proposed_plan") or plan_data.get("proposed_steps") or []

        # Derive human-readable proposed_plan steps from operations if needed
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

        staged_plan = {
            **plan_data,
            "issue_key": clean_key,
            "status": "PENDING_APPROVAL",
            "plan_hash": plan_hash,
            "requester_id": req_id,
            "requester_email": req_email,
            "proposed_plan": proposed,
            "proposed_steps": proposed,
            "created_at": time.time()
        }
        self._pending_plans[clean_key] = staged_plan
        logger.info(f"[ApprovalStore] Staged complete pending plan for {clean_key} (Hash: {plan_hash[:12]}..., Ops: {len(ops)}, Steps: {len(proposed)})")
        
        try:
            from app.api.v1.events import broadcast_event
            broadcast_event("plan_staged", {
                "ticket_id": clean_key,
                "status": "Pending Approval",
                "plan": staged_plan
            })
        except Exception as e:
            logger.warning(f"Could not broadcast plan_staged SSE event for {clean_key}: {e}")

        return plan_hash

    def get_pending_plan(self, issue_key: str) -> Optional[Dict[str, Any]]:
        clean_key = issue_key.upper().strip()
        if clean_key not in self._pending_plans:
            try:
                from app.services.agent_run_store import agent_run_store
                persisted = agent_run_store.get_pending_plan_sync(clean_key)
                if persisted and isinstance(persisted, dict):
                    ops = persisted.get("operations", [])
                    proposed = persisted.get("proposed_plan") or persisted.get("proposed_steps") or []
                    if ops or proposed:
                        self.stage_pending_plan(clean_key, persisted)
            except Exception as e:
                logger.warning(f"Could not load fallback plan from agent_run_store for {clean_key}: {e}")
        return self._pending_plans.get(clean_key)

    def record_approval(
        self,
        issue_key: str,
        reviewer_id: str,
        reviewer_email: str,
        client_plan_hash: str,
        ttl_seconds: int = 3600
    ) -> Dict[str, Any]:
        """
        Validates and records single-use approval.
        Raises 404 if plan missing, 403 if self-approval, 409 if hash mismatch or replay attack.
        """
        clean_key = issue_key.upper().strip()
        plan = self.get_pending_plan(clean_key)

        if not plan:
            raise HTTPException(status_code=404, detail=f"No pending plan found awaiting approval for ticket {clean_key}.")

        stored_hash = plan.get("plan_hash")
        scoped_key = (clean_key, stored_hash)

        # Replay Attack check -> HTTP 409 Conflict
        if plan.get("status") == "APPROVED" or scoped_key in self._used_hashes or self._approvals.get(scoped_key, {}).get("used"):
            raise HTTPException(
                status_code=409,
                detail=f"Replay Attack Prevented: Approval for plan hash '{stored_hash[:12]}' on ticket '{clean_key}' has already been consumed."
            )

        # Hash mismatch check -> HTTP 409 Conflict
        if client_plan_hash and client_plan_hash != stored_hash:
            raise HTTPException(
                status_code=409,
                detail=f"Plan Hash Mismatch: Provided hash '{client_plan_hash[:12]}' does not match stored plan hash '{stored_hash[:12]}'."
            )

        # Self-approval check -> HTTP 403 Forbidden
        req_id = plan.get("requester_id")
        req_email = plan.get("requester_email")
        if reviewer_id and req_id and reviewer_id == req_id:
            raise HTTPException(
                status_code=403,
                detail="Self-Approval Forbidden: Reviewer cannot approve a plan requested by themselves."
            )
        if reviewer_email and req_email and reviewer_email.lower() == req_email.lower():
            raise HTTPException(
                status_code=403,
                detail="Self-Approval Forbidden: Reviewer cannot approve a plan requested by themselves."
            )

        now = time.time()
        approval_rec = {
            "issue_key": clean_key,
            "plan_hash": stored_hash,
            "reviewer_id": reviewer_id,
            "reviewer_email": reviewer_email,
            "timestamp": now,
            "expires_at": now + ttl_seconds,
            "used": True
        }

        self._approvals[scoped_key] = approval_rec
        self._used_hashes.add(scoped_key)
        plan["status"] = "APPROVED"
        plan["approver_email"] = reviewer_email
        plan["reviewer_id"] = reviewer_id

        logger.info(f"[ApprovalStore] Successfully recorded approval for {clean_key} by {reviewer_email} (Hash: {stored_hash[:12]})")
        return approval_rec

    def clear_ticket(self, issue_key: str):
        clean_key = issue_key.upper().strip()
        if clean_key in self._pending_plans:
            del self._pending_plans[clean_key]
        
        # Clear used hashes and approvals for this specific ticket key
        self._used_hashes = {k for k in self._used_hashes if k[0] != clean_key}
        self._approvals = {k: v for k, v in self._approvals.items() if k[0] != clean_key}
        logger.info(f"[ApprovalStore] Cleared pending plans and used approval hashes for {clean_key}")


approval_store = ApprovalStore()
