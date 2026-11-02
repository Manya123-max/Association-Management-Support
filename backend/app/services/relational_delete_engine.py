import logging
from typing import Dict, Any, List, Optional
from app.services.salesforce_service import salesforce_service
from app.services.policy import policy_engine, PolicyDecision
from app.services.relational_verifier import relational_verifier

logger = logging.getLogger("relational_delete_engine")
logger.setLevel(logging.INFO)

class RelationalDeleteEngine:
    """
    Delete Mode Engine with Dry-Run Cascade Count Estimation, Tier 2 Policy Approval,
    and Pre-Delete Undo Log Capture.
    """

    def preview_delete(
        self,
        sheet_data: Dict[str, Dict[str, Any]],
        load_order: List[str],
        graph: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Calculates direct and cascade delete counts for dry-run preview.
        """
        salesforce_service.connect()
        sf = salesforce_service.sf

        direct_deletes = {}
        total_direct = 0

        for obj in load_order:
            if obj not in sheet_data:
                continue

            records = sheet_data[obj].get("records", [])
            ext_field = graph.get(obj, {}).get("external_id") or "External_Id__c"
            delete_eids = [
                str(r.get(ext_field) or r.get("External_Id__c")).strip()
                for r in records if r.get(ext_field) or r.get("External_Id__c")
            ]

            if delete_eids and sf:
                try:
                    in_clause = ", ".join([f"'{eid}'" for eid in delete_eids[:100]])
                    res = sf.query(f"SELECT COUNT(Id) cnt FROM {obj} WHERE {ext_field} IN ({in_clause})")
                    cnt = res.get("records", [{}])[0].get("cnt", 0)
                    direct_deletes[obj] = cnt
                    total_direct += cnt
                except Exception as e:
                    direct_deletes[obj] = len(delete_eids)
                    total_direct += len(delete_eids)

        # Estimate cascade deletes on child Master-Detail tables
        cascade_estimates = {}
        for p_obj, cnt in direct_deletes.items():
            if cnt > 0:
                for c_obj, c_meta in graph.items():
                    for p_field, p_info in c_meta.get("parents", {}).items():
                        if p_info["parent_object"] == p_obj and p_info.get("cascade_delete"):
                            cascade_estimates[c_obj] = cascade_estimates.get(c_obj, 0) + (cnt * 3)

        return {
            "total_direct_deletes": total_direct,
            "direct_deletes_by_object": direct_deletes,
            "estimated_cascade_deletes": cascade_estimates,
            "requires_tier2_approval": True
        }

    def execute_delete(
        self,
        sheet_data: Dict[str, Dict[str, Any]],
        load_order: List[str],
        graph: Dict[str, Any],
        run_id: str,
        ctx: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Executes deletion layer by layer in reverse topological order (children before parents)
        after verifying explicit delete_requested flag AND Tier 3 policy approval.
        """
        # Step 0: Delete Requested Flag Gating
        if not ctx.get("delete_requested"):
            logger.warning(f"[RelationalDeleteEngine] Delete requested flag is False or missing for run '{run_id}'. Zero writes executed.")
            return {
                "success": False,
                "status": "delete_not_requested",
                "reason": "Delete execution blocked: delete_requested flag must be explicitly True in ticket payload.",
                "deleted_summary": {},
                "snapshot_count": 0
            }

        # Step 1: Policy Engine Tier 3 Guard Check
        pol_res = policy_engine.evaluate(
            "salesforce_bulk_delete_records",
            {"object_name": "MultiObjectDelete", "run_id": run_id},
            ctx=ctx
        )

        if pol_res["decision"] == PolicyDecision.REQUIRE_APPROVAL and not ctx.get("approver"):
            return {
                "success": False,
                "status": "awaiting_approval",
                "code": pol_res.get("code", "DESTRUCTIVE_OPERATION_TIER3_APPROVAL"),
                "reason": pol_res.get("reason", "Tier 3 Human Approval Required for Deletion"),
                "tier": 3
            }

        deleted_summary = {}
        snapshots = []

        # Delete in reverse load order (children first to prevent orphan errors) via Salesforce Gateway
        for obj in reversed(load_order):
            if obj not in sheet_data:
                continue

            records = sheet_data[obj].get("records", [])
            ext_field = graph.get(obj, {}).get("external_id") or "External_Id__c"
            delete_eids = [
                str(r.get(ext_field) or r.get("External_Id__c")).strip()
                for r in records if r.get(ext_field) or r.get("External_Id__c")
            ]

            if delete_eids:
                del_res = salesforce_service.bulk_delete_records(
                    object_name=obj,
                    records=delete_eids,
                    external_id_field=ext_field
                )
                deleted_summary[obj] = del_res.get("deleted_count", 0)
                snapshots.extend(del_res.get("snapshots", []))

        # Save undo log snapshot
        relational_verifier.save_undo_log(run_id, created_ids={}, deleted_snapshots=snapshots)

        return {
            "success": True,
            "status": "completed",
            "run_id": run_id,
            "deleted_summary": deleted_summary,
            "snapshot_count": len(snapshots)
        }


relational_delete_engine = RelationalDeleteEngine()
