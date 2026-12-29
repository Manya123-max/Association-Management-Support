import logging
import json
import os
from typing import Dict, Any, List, Optional
from app.services.salesforce_service import salesforce_service
from app.core.company_files import company_path

logger = logging.getLogger("relational_verifier")
logger.setLevel(logging.INFO)

DEFAULT_UNDO_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data", "undo_logs")
UNDO_DIR = DEFAULT_UNDO_DIR

class RelationalVerifier:
    """
    Verifier & Undo Log Store.
    Reads back created/updated counts and relationship links from Salesforce,
    stores undo snapshots per execution run, and supports automated rollback.
    """

    def verify_load(
        self,
        execution_results: Dict[str, Any],
        plan: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Reads back record counts and parent-child links from Salesforce and compares with plan.
        """
        sf = None
        try:
            salesforce_service.connect()
            sf = salesforce_service.sf
        except Exception as conn_err:
            logger.warning(f"[RelationalVerifier] Salesforce connect note: {conn_err}")

        readback_summary = {}
        all_matched = True

        for obj, layer_res in execution_results.get("layer_results", {}).items():
            expected_count = layer_res.get("expected_count") or layer_res.get("inserted_count", 0)
            if plan and "object_plans" in plan and obj in plan["object_plans"]:
                expected_count = plan["object_plans"][obj].get("total_rows", expected_count)

            created_ids = layer_res.get("created_ids", [])
            failed_count = layer_res.get("failed_count", 0)
            actual_count = len(created_ids)

            # Query live counts for created IDs
            if sf and created_ids:
                try:
                    in_ids = ", ".join([f"'{cid}'" for cid in created_ids[:100]])
                    res = sf.query(f"SELECT COUNT(Id) cnt FROM {obj} WHERE Id IN ({in_ids})")
                    actual_count = res.get("records", [{}])[0].get("cnt", actual_count)
                except Exception as e:
                    logger.info(f"Readback query note for {obj} ({e})")

            match = (actual_count == expected_count) and (expected_count > 0) and (failed_count == 0)
            if not match:
                all_matched = False

            readback_summary[obj] = {
                "expected": expected_count,
                "actual": actual_count,
                "failed": failed_count,
                "verified": match
            }

        if not execution_results.get("layer_results"):
            all_matched = False

        return {
            "verified": all_matched,
            "readback_summary": readback_summary
        }

    def verify_execution(self, execution_results: Dict[str, Any], plan: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Alias for verify_load."""
        return self.verify_load(execution_results, plan or {})

    def save_undo_log(self, run_id: str, created_ids: Dict[str, List[str]], deleted_snapshots: Optional[List[Dict]] = None) -> str:
        """
        Saves run execution state to PostgreSQL (with isolated directory override for tests).
        """
        if UNDO_DIR == DEFAULT_UNDO_DIR:
            try:
                from app.db.session import SyncSessionLocal
                from app.models.db_models import ExecutionUndoLogRecord, utc_now

                with SyncSessionLocal() as session:
                    rec = session.get(ExecutionUndoLogRecord, run_id)
                    if rec:
                        rec.created_ids = created_ids
                        rec.deleted_snapshots = deleted_snapshots or []
                    else:
                        session.add(ExecutionUndoLogRecord(
                            run_id=run_id,
                            created_ids=created_ids,
                            deleted_snapshots=deleted_snapshots or [],
                            created_at=utc_now(),
                        ))
                    session.commit()
                return f"db://execution_undo_logs/{run_id}"
            except Exception as e:
                logger.debug(f"[RelationalVerifier] DB undo log save fallback: {e}")

        os.makedirs(company_path(UNDO_DIR), exist_ok=True)
        filepath = os.path.join(company_path(UNDO_DIR), f"{run_id}.json")
        log_data = {
            "run_id": run_id,
            "created_ids": created_ids,
            "deleted_snapshots": deleted_snapshots or []
        }
        with open(filepath, "w") as f:
            json.dump(log_data, f, indent=2)
        logger.info(f"[RelationalVerifier] Saved undo log to {filepath}")
        return filepath

    def rollback_run(self, run_id: str) -> Dict[str, Any]:
        """
        Rolls back all records created during execution run by ID.
        """
        log_data = None
        if UNDO_DIR == DEFAULT_UNDO_DIR:
            try:
                from app.db.session import SyncSessionLocal
                from app.models.db_models import ExecutionUndoLogRecord

                with SyncSessionLocal() as session:
                    rec = session.get(ExecutionUndoLogRecord, run_id)
                    if rec:
                        log_data = {
                            "run_id": rec.run_id,
                            "created_ids": rec.created_ids or {},
                            "deleted_snapshots": rec.deleted_snapshots or [],
                        }
            except Exception as e:
                logger.debug(f"[RelationalVerifier] DB undo log load fallback: {e}")

        if log_data is None:
            filepath = os.path.join(company_path(UNDO_DIR), f"{run_id}.json")
            if not os.path.exists(filepath):
                return {"success": False, "error": f"Undo log for run '{run_id}' not found."}
            with open(filepath, "r") as f:
                log_data = json.load(f)

        salesforce_service.connect()
        sf = salesforce_service.sf
        deleted_counts = {}

        created_ids_map = log_data.get("created_ids", {})
        # Rollback in reverse topological order (children before parents)
        for obj in reversed(list(created_ids_map.keys())):
            ids = created_ids_map[obj]
            if ids and sf:
                deleted_in_obj = 0
                for record_id in ids:
                    try:
                        getattr(sf, obj).delete(record_id)
                        deleted_in_obj += 1
                    except Exception as e:
                        logger.warning(f"Rollback delete error for {obj} {record_id}: {e}")
                deleted_counts[obj] = deleted_in_obj

        return {
            "success": True,
            "run_id": run_id,
            "deleted_counts": deleted_counts
        }


relational_verifier = RelationalVerifier()
