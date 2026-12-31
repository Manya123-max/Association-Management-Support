import os
import time
import hashlib
import json
import logging
import uuid
import threading
import tempfile
from typing import Dict, Any, Optional, Set
from fastapi import HTTPException
from app.core.tenant_context import PerTenant
from app.core.company_files import company_path

logger = logging.getLogger("approval_store")
logger.setLevel(logging.INFO)

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
DEFAULT_APPROVAL_STORE_FILE = os.path.join(DATA_DIR, "approval_store.json")
APPROVAL_STORE_FILE = DEFAULT_APPROVAL_STORE_FILE


class ApprovalStore:
    """
    PostgreSQL-backed (with isolated file override for unit tests) persistent store
    for staged pending plans, plan hashes, single-use approvals, and replay prevention.

    STATE MACHINE STATES:
    - PENDING (PENDING_APPROVAL)
    - APPROVED_EXECUTING
    - EXECUTED_VERIFIED
    - EXECUTED_FAILED
    - REJECTED
    - EXPIRED
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._pending_plans: Dict[str, Dict[str, Any]] = {}
        self._resolved_plans: Dict[str, Dict[str, Any]] = {}
        self._approvals: Dict[Any, Dict[str, Any]] = {}
        self._used_hashes: Set[tuple] = set()
        self._load_from_disk()

    def _use_db(self) -> bool:
        return APPROVAL_STORE_FILE == DEFAULT_APPROVAL_STORE_FILE

    def _save_to_disk(self):
        with self._lock:
            if self._use_db():
                try:
                    from sqlalchemy import delete, select
                    from app.db.session import SyncSessionLocal
                    from app.models.db_models import ApprovalStateRecord, ApprovalUsedHashRecord, utc_now

                    with SyncSessionLocal() as session:
                        active_keys: Set[str] = set()
                        for state_kind, store in (("pending", self._pending_plans), ("resolved", self._resolved_plans)):
                            for ikey, plan in store.items():
                                clean_key = str(ikey).upper().strip()
                                active_keys.add(clean_key)
                                p_hash = (plan or {}).get("plan_hash")
                                app_rec = self._approvals.get((clean_key, p_hash)) if p_hash else None
                                if app_rec is None:
                                    app_rec = self._approvals.get(clean_key)
                                rec = session.get(ApprovalStateRecord, clean_key)
                                if rec:
                                    rec.state_kind = state_kind
                                    rec.plan_hash = p_hash
                                    rec.status = str((plan or {}).get("status") or ("PENDING_APPROVAL" if state_kind == "pending" else "EXECUTED_VERIFIED"))
                                    rec.plan_payload = plan
                                    rec.approval_record = app_rec
                                    rec.updated_at = utc_now()
                                else:
                                    session.add(ApprovalStateRecord(
                                        issue_key=clean_key,
                                        state_kind=state_kind,
                                        plan_hash=p_hash,
                                        status=str((plan or {}).get("status") or ("PENDING_APPROVAL" if state_kind == "pending" else "EXECUTED_VERIFIED")),
                                        plan_payload=plan,
                                        approval_record=app_rec,
                                        updated_at=utc_now(),
                                    ))

                        if active_keys:
                            session.execute(delete(ApprovalStateRecord).where(ApprovalStateRecord.issue_key.notin_(list(active_keys))))
                        else:
                            session.execute(delete(ApprovalStateRecord))

                        sync_hashes = set()
                        for h_pair in self._used_hashes:
                            if isinstance(h_pair, (tuple, list)) and len(h_pair) >= 2:
                                ikey, p_hash = str(h_pair[0]), str(h_pair[1])
                            else:
                                ikey, p_hash = "", str(h_pair)
                            if p_hash:
                                sync_hashes.add((p_hash, ikey))
                                if not session.get(ApprovalUsedHashRecord, (p_hash, ikey)):
                                    session.add(ApprovalUsedHashRecord(plan_hash=p_hash, issue_key=ikey, used_at=utc_now()))

                        existing_hashes = session.execute(select(ApprovalUsedHashRecord)).scalars().all()
                        for eh in existing_hashes:
                            if (eh.plan_hash, eh.issue_key) not in sync_hashes:
                                session.delete(eh)

                        session.commit()
                    return
                except Exception as e:
                    logger.warning(f"[ApprovalStore] PostgreSQL save fallback note: {e}")

            tmp_path = None
            try:
                os.makedirs(DATA_DIR, exist_ok=True)
                serializable_approvals = {
                    f"{k[0]}:{k[1]}" if isinstance(k, (tuple, list)) else str(k): v
                    for k, v in self._approvals.items()
                }
                serializable_hashes = [
                    list(h) if isinstance(h, (tuple, list)) else [str(h)]
                    for h in self._used_hashes
                ]
                payload = {
                    "pending_plans": self._pending_plans,
                    "resolved_plans": self._resolved_plans,
                    "approvals": serializable_approvals,
                    "used_hashes": serializable_hashes
                }
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=os.path.dirname(company_path(APPROVAL_STORE_FILE)) or DATA_DIR,
                    prefix="approval_store_",
                    suffix=".tmp",
                    delete=False
                ) as f:
                    tmp_path = f.name
                    json.dump(payload, f, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp_path, company_path(APPROVAL_STORE_FILE))
            except Exception as e:
                logger.warning(f"[ApprovalStore] Could not save to disk: {e}")
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except Exception as _exc:
                        logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/approval_store.py', 143, _exc)

    def _load_from_disk(self):
        with self._lock:
            if self._use_db():
                try:
                    from sqlalchemy import select
                    from app.db.session import SyncSessionLocal
                    from app.models.db_models import ApprovalStateRecord, ApprovalUsedHashRecord

                    with SyncSessionLocal() as session:
                        rows = session.execute(select(ApprovalStateRecord)).scalars().all()
                        hashes = session.execute(select(ApprovalUsedHashRecord)).scalars().all()

                    if not rows and not hashes and os.path.exists(company_path(DEFAULT_APPROVAL_STORE_FILE)):
                        from app.db.json_state_migration import migrate_json_state_to_db
                        migrate_json_state_to_db(approvals_path=DEFAULT_APPROVAL_STORE_FILE)
                        with SyncSessionLocal() as session:
                            rows = session.execute(select(ApprovalStateRecord)).scalars().all()
                            hashes = session.execute(select(ApprovalUsedHashRecord)).scalars().all()

                    self._pending_plans = {}
                    self._resolved_plans = {}
                    self._approvals = {}
                    self._used_hashes = set()
                    for rec in rows:
                        if rec.state_kind == "pending":
                            self._pending_plans[rec.issue_key] = rec.plan_payload or {}
                        else:
                            self._resolved_plans[rec.issue_key] = rec.plan_payload or {}
                        if rec.approval_record is not None:
                            if rec.plan_hash:
                                self._approvals[(rec.issue_key, rec.plan_hash)] = rec.approval_record
                            else:
                                self._approvals[rec.issue_key] = rec.approval_record
                    for h in hashes:
                        self._used_hashes.add((h.issue_key, h.plan_hash))
                    return
                except Exception as e:
                    logger.warning(f"[ApprovalStore] PostgreSQL load fallback note: {e}")

            try:
                if os.path.exists(company_path(APPROVAL_STORE_FILE)):
                    with open(company_path(APPROVAL_STORE_FILE), "r", encoding="utf-8") as f:
                        data = json.load(f)
                        self._pending_plans = data.get("pending_plans", {})
                        self._resolved_plans = data.get("resolved_plans", {})
                        raw_approvals = data.get("approvals", {})
                        self._approvals = {}
                        for k, v in raw_approvals.items():
                            if ":" in k:
                                parts = k.split(":", 1)
                                self._approvals[(parts[0], parts[1])] = v
                            else:
                                self._approvals[k] = v
                        raw_hashes = data.get("used_hashes", [])
                        self._used_hashes = {tuple(h) if isinstance(h, list) else (str(h), "") for h in raw_hashes}
                    logger.info(f"[ApprovalStore] Loaded {len(self._pending_plans)} pending plans from disk")
            except Exception as e:
                logger.warning(f"[ApprovalStore] Could not load from disk: {e}")

    def compute_plan_hash(self, issue_key: str, plan_data: Dict[str, Any]) -> str:
        """
        Computes deterministic SHA-256 hash over ticket key, family, target user, operations, and proposed steps.
        """
        clean_key = issue_key.upper().strip()
        normalized = {
            "issue_key": clean_key,
            "family": plan_data.get("family", ""),
            "target_user_id": plan_data.get("target_user_id", ""),
            "env": plan_data.get("env", "production"),
            "operations": plan_data.get("operations", []),
            "proposed_plan": plan_data.get("proposed_plan") or plan_data.get("proposed_steps") or []
        }
        if "test_command" in plan_data:
            normalized["test_command"] = plan_data["test_command"]
        serialized = json.dumps(normalized, sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def stage_pending_plan(self, issue_key: str, plan_data: Dict[str, Any]) -> str:
        """
        Stages a pending plan for a ticket awaiting human approval. Computes and attaches plan_hash.
        """
        clean_key = issue_key.upper().strip()
        if "connection_binding" not in plan_data and plan_data.get("family") != "connector_org_pin":
            from app.services.platform_connection_service import current_binding
            # Set on the caller's dict too, so the copy agent_run_store keeps carries the same org.
            plan_data["connection_binding"] = current_binding()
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

        with self._lock:
            status_input = str(plan_data.get("status", "")).upper()
            if status_input in ["RESOLVED", "EXECUTED_VERIFIED", "COMPLETED", "REJECTED"] or plan_data.get("requires_approval") is False:
                logger.info(f"[ApprovalStore] Plan for {clean_key} already {status_input}; recording in resolved plans without re-staging.")
                self._resolved_plans[clean_key] = dict(plan_data)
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
            self._pending_plans[clean_key] = staged_plan
            self._save_to_disk()
            logger.info(f"[ApprovalStore] Staged plan for {clean_key} (Hash: {plan_hash[:12]}..., Status: PENDING_APPROVAL)")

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

    def _load_issue_from_db(self, clean_key: str) -> None:
        if not self._use_db():
            self._load_from_disk()
            return
        try:
            from app.db.session import SyncSessionLocal
            from app.models.db_models import ApprovalStateRecord

            with SyncSessionLocal() as session:
                rec = session.get(ApprovalStateRecord, clean_key)
                if rec:
                    if rec.state_kind == "pending":
                        self._pending_plans[rec.issue_key] = rec.plan_payload or {}
                    else:
                        self._resolved_plans[rec.issue_key] = rec.plan_payload or {}
                    if rec.approval_record is not None:
                        if rec.plan_hash:
                            self._approvals[(rec.issue_key, rec.plan_hash)] = rec.approval_record
                        else:
                            self._approvals[rec.issue_key] = rec.approval_record
        except Exception as e:
            logger.debug(f"[ApprovalStore] Single-issue DB lookup note for {clean_key}: {e}")

    def get_pending_plan(self, issue_key: str, include_resolved: bool = False) -> Optional[Dict[str, Any]]:
        clean_key = issue_key.upper().strip()
        with self._lock:
            if clean_key not in self._pending_plans:
                self._load_issue_from_db(clean_key)
            if clean_key in self._pending_plans:
                return self._pending_plans[clean_key]
            if include_resolved and clean_key in self._resolved_plans:
                return self._resolved_plans[clean_key]
            try:
                from app.services.agent_run_store import agent_run_store
                persisted = agent_run_store.get_pending_plan_sync(clean_key)
                if persisted and isinstance(persisted, dict):
                    p_status = str(persisted.get("status", "")).upper()
                    if p_status in ["RESOLVED", "EXECUTED_VERIFIED", "COMPLETED", "REJECTED"] or persisted.get("requires_approval") is False:
                        self._resolved_plans[clean_key] = persisted
                        if include_resolved:
                            return persisted
                        return None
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

        with self._lock:
            plan = self.get_pending_plan(clean_key)
            if not plan:
                raise HTTPException(status_code=404, detail=f"No pending plan found awaiting approval for ticket {clean_key}.")

            stored_hash = plan.get("plan_hash")
            scoped_key = (clean_key, stored_hash)

            # Replay Attack check -> HTTP 409 Conflict if already executed and verified
            if plan.get("status") == "EXECUTED_VERIFIED" or scoped_key in self._used_hashes:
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

            from app.services.platform_connection_service import binding_problem
            problem = binding_problem(plan)
            if problem:
                raise HTTPException(status_code=409, detail=problem)

            now = time.time()
            approval_id = f"appr_{uuid.uuid4().hex[:12]}"
            approval_rec = {
                "success": True,
                "approval_id": approval_id,
                "status": "APPROVED",
                "issue_key": clean_key,
                "plan_hash": stored_hash,
                "reviewer_id": reviewer_id,
                "reviewer_email": reviewer_email,
                "timestamp": now,
                "expires_at": now + ttl_seconds,
                "used": False
            }

            self._approvals[scoped_key] = approval_rec
            plan["status"] = "APPROVED_EXECUTING"
            plan["approver_email"] = reviewer_email
            plan["reviewer_id"] = reviewer_id
            self._save_to_disk()

            logger.info(f"[ApprovalStore] Approved plan for {clean_key} by {reviewer_email} (Status: APPROVED_EXECUTING, Hash: {stored_hash[:12]})")
            return approval_rec

    def get_approval(self, issue_key: str, plan_hash: Optional[str] = None) -> Optional[Dict[str, Any]]:
        clean_key = issue_key.upper().strip()
        with self._lock:
            if not self._approvals:
                self._load_from_disk()

            for key, rec in self._approvals.items():
                k_issue = key[0] if isinstance(key, (tuple, list)) else (key.split(":", 1)[0] if ":" in str(key) else rec.get("issue_key", ""))
                k_hash = key[1] if isinstance(key, (tuple, list)) else (key.split(":", 1)[1] if ":" in str(key) else rec.get("plan_hash", ""))
                if k_issue.upper().strip() == clean_key:
                    if plan_hash is None or plan_hash == k_hash or plan_hash == rec.get("plan_hash"):
                        rec_copy = dict(rec)
                        if "status" not in rec_copy:
                            rec_copy["status"] = "APPROVED"
                        return rec_copy
            return None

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
        - If verified True: status becomes EXECUTED_VERIFIED, plan_hash is burned in _used_hashes, pending plan cleared.
        - If verified False: status becomes EXECUTED_FAILED, plan_hash is NOT burned so re-execution/plan revision can occur.
        """
        clean_key = issue_key.upper().strip()
        with self._lock:
            plan = self._pending_plans.get(clean_key)
            if not plan:
                return

            final_result = exec_result or result or {}
            if verified is None:
                status_val = str(final_result.get("status", "")).upper()
                verified = status_val in ["COMPLETED", "PR_CREATED", "EXECUTED_VERIFIED", "SUCCESS"]

            stored_hash = plan_hash or plan.get("plan_hash")
            scoped_key = (clean_key, stored_hash)

            if verified:
                plan["status"] = "EXECUTED_VERIFIED"
                plan["requires_approval"] = False
                if stored_hash:
                    self._used_hashes.add(scoped_key)
                    if scoped_key in self._approvals:
                        self._approvals[scoped_key]["used"] = True
                self._resolved_plans[clean_key] = dict(plan)
                logger.info(f"[ApprovalStore] Plan for {clean_key} EXECUTED_VERIFIED. Hash burned.")
                del self._pending_plans[clean_key]
                self._save_to_disk()
            else:
                plan["status"] = "EXECUTED_FAILED"
                plan["last_execution_error"] = final_result.get("error") or final_result.get("error_details") or "Execution or readback verification failed"
                self._save_to_disk()
                logger.warning(f"[ApprovalStore] Plan for {clean_key} EXECUTED_FAILED. Hash preserved for retry/new plan.")

    def reject_plan(self, issue_key: str, reviewer_id: str, reason: str = "Rejected by human reviewer"):
        clean_key = issue_key.upper().strip()
        with self._lock:
            plan = self._pending_plans.get(clean_key)
            if plan:
                plan["status"] = "REJECTED"
                plan["rejection_reason"] = reason
                self._resolved_plans[clean_key] = dict(plan)
                logger.info(f"[ApprovalStore] Plan for {clean_key} REJECTED by {reviewer_id}.")
                del self._pending_plans[clean_key]
                self._save_to_disk()

    def clear_ticket(self, issue_key: str):
        clean_key = issue_key.upper().strip()
        with self._lock:
            if clean_key in self._pending_plans:
                del self._pending_plans[clean_key]
            self._resolved_plans.pop(clean_key, None)
            self._used_hashes = {k for k in self._used_hashes if k[0] != clean_key}
            self._approvals = {k: v for k, v in self._approvals.items() if k[0] != clean_key}
            self._save_to_disk()
            logger.info(f"[ApprovalStore] Cleared plans for {clean_key}")

approval_store = PerTenant(ApprovalStore)
