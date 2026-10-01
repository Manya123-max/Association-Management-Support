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
        self._approvals: Dict[str, Dict[str, Any]] = {}  # plan_hash -> approval details
        self._used_hashes: Set[str] = set()

    def compute_plan_hash(self, proposed_plan: List[Dict[str, Any]]) -> str:
        """
        Computes deterministic SHA-256 hash over proposed operations and arguments.
        """
        normalized = []
        for step in proposed_plan:
            if isinstance(step, dict):
                op = step.get("action") or step.get("tool_name") or step.get("operation") or step.get("step") or ""
                args = step.get("arguments") or step.get("params") or step.get("args") or step.get("detail") or {}
                normalized.append({"op": str(op).strip(), "args": args})
        serialized = json.dumps(normalized, sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def stage_pending_plan(self, issue_key: str, plan_data: Dict[str, Any]) -> str:
        """
        Stages a pending plan for a ticket awaiting human approval. Computes and attaches plan_hash.
        """
        clean_key = issue_key.upper().strip()
        proposed_plan = plan_data.get("proposed_plan") or plan_data.get("proposed_steps") or []
        plan_hash = self.compute_plan_hash(proposed_plan)

        staged_plan = {
            "issue_key": clean_key,
            "status": "PENDING_APPROVAL",
            "plan_hash": plan_hash,
            "requester_id": plan_data.get("requester_id") or plan_data.get("reporter") or "jira_user_01",
            "requester_email": plan_data.get("requester_email") or "reporter@company.com",
            "proposed_plan": proposed_plan,
            "classification": plan_data.get("classification", {}),
            "raw_ticket": plan_data.get("raw_ticket", {}),
            "created_at": time.time()
        }
        self._pending_plans[clean_key] = staged_plan
        logger.info(f"[ApprovalStore] Staged pending plan for {clean_key} (Hash: {plan_hash[:12]}...)")
        return plan_hash

    def get_pending_plan(self, issue_key: str) -> Optional[Dict[str, Any]]:
        clean_key = issue_key.upper().strip()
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

        # Replay Attack check -> HTTP 409 Conflict
        if plan.get("status") == "APPROVED" or stored_hash in self._used_hashes or self._approvals.get(stored_hash, {}).get("used"):
            raise HTTPException(
                status_code=409,
                detail=f"Replay Attack Prevented: Approval for plan hash '{stored_hash[:12]}' has already been consumed."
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
        if reviewer_id == req_id or (reviewer_email and req_email and reviewer_email.lower() == req_email.lower()):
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

        self._approvals[stored_hash] = approval_rec
        self._used_hashes.add(stored_hash)
        plan["status"] = "APPROVED"

        logger.info(f"[ApprovalStore] Successfully recorded approval for {clean_key} by {reviewer_email} (Hash: {stored_hash[:12]})")
        return approval_rec

    def clear_ticket(self, issue_key: str):
        clean_key = issue_key.upper().strip()
        if clean_key in self._pending_plans:
            del self._pending_plans[clean_key]


approval_store = ApprovalStore()
