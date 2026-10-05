import logging
import json
import os
from typing import Dict, Any, List, Optional
from app.services.salesforce_service import salesforce_service
from app.services.salesforce_metadata_service import salesforce_metadata_service
from app.services.relational_verifier import relational_verifier

logger = logging.getLogger("relational_executor")
logger.setLevel(logging.INFO)

class RelationalExecutor:
    """
    Layered Executor that performs SObject upserts in parent-before-child topological order.
    Stops immediately on a failed layer and records execution metrics.
    """

    def execute_plan(
        self,
        sheet_data: Dict[str, Dict[str, Any]],
        load_order: List[str],
        graph: Dict[str, Any],
        run_id: str
    ) -> Dict[str, Any]:
        """
        Executes DML layer by layer through the MCP gateway.
        Returns execution metrics including created IDs, modified IDs, and layer status.
        """
        salesforce_service.connect()

        layer_results = {}
        all_created_ids: Dict[str, List[str]] = {}
        total_inserted = 0
        total_failed = 0

        # Maintain in-memory mapping of external ID -> created Salesforce ID for child binding
        ext_to_sf_id: Dict[str, Dict[str, str]] = {obj: {} for obj in load_order}

        for obj in load_order:
            if obj not in sheet_data:
                continue

            records = sheet_data[obj].get("records", [])
            if not records:
                continue

            logger.info(f"[RelationalExecutor] Executing layer for '{obj}' ({len(records)} records)...")
            ext_field = graph.get(obj, {}).get("external_id")
            writable_fields = graph.get(obj, {}).get("writable", {})
            parents = graph.get(obj, {}).get("parents", {})

            formatted_records = []
            for r in records:
                formatted_row = {}
                for k, v in r.items():
                    if k == "Action":
                        continue
                    clean_k = str(k).strip()

                    # Handle relationship binding syntax e.g. Cycle__r.External_Id__c
                    if "." in clean_k and clean_k.endswith(".External_Id__c"):
                        rel_prefix = clean_k.split(".")[0]
                        parent_info = next((p for p in parents.values() if p["relationship_name"] == rel_prefix), None)
                        if parent_info and v is not None and str(v).strip() != "":
                            p_ext_id = str(v).strip()
                            p_obj = parent_info["parent_object"]
                            p_sf_id = ext_to_sf_id.get(p_obj, {}).get(p_ext_id)
                            if p_sf_id:
                                lookup_field = next((f for f, p in parents.items() if p["relationship_name"] == rel_prefix), None)
                                if lookup_field:
                                    formatted_row[lookup_field] = p_sf_id
                            else:
                                formatted_row[rel_prefix] = {"External_Id__c": p_ext_id}
                    elif clean_k in writable_fields:
                        if v is not None and str(v).strip() != "":
                            v_str = str(v).strip()
                            if v_str.endswith(" 00:00:00"):
                                v_str = v_str.replace(" 00:00:00", "")
                            formatted_row[clean_k] = v_str

                if formatted_row:
                    formatted_records.append(formatted_row)

            # Invoke bulk DML via Salesforce Service Gateway
            dml_result = salesforce_service.bulk_insert_or_upsert(
                object_name=obj,
                records=formatted_records,
                upsert_field=ext_field
            )

            ins_count = dml_result.get("inserted_count", 0)
            fail_count = dml_result.get("failed_count", 0)
            success_recs = dml_result.get("success_records", [])

            created_ids = [rec["salesforce_id"] for rec in success_recs if rec.get("salesforce_id")]
            all_created_ids[obj] = created_ids
            total_inserted += ins_count
            total_failed += fail_count

            # Map in-memory external ID -> created Salesforce ID for downstream layers
            for idx, r in enumerate(records):
                eid = str(r.get("External_Id__c") or "").strip()
                if eid and idx < len(created_ids):
                    ext_to_sf_id[obj][eid] = created_ids[idx]

            layer_results[obj] = {
                "total_rows": len(records),
                "inserted_count": ins_count,
                "failed_count": fail_count,
                "created_ids": created_ids,
                "success": fail_count == 0
            }

            # Stop on a failed layer (Circuit Breaker)
            if fail_count > 0:
                logger.error(f"[RelationalExecutor] Layer '{obj}' failed with {fail_count} errors. Stopping execution.")
                return {
                    "success": False,
                    "stopped_at_layer": obj,
                    "layer_results": layer_results,
                    "total_inserted": total_inserted,
                    "total_failed": total_failed,
                    "created_ids": all_created_ids
                }

        # Save undo log for rollback tracking
        relational_verifier.save_undo_log(run_id, created_ids=all_created_ids)

        return {
            "success": True,
            "layer_results": layer_results,
            "total_inserted": total_inserted,
            "total_failed": total_failed,
            "created_ids": all_created_ids
        }


relational_executor = RelationalExecutor()
