import logging
from typing import Dict, Any, List, Set, Optional
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("relational_planner")
logger.setLevel(logging.INFO)

class RelationalPlanner:
    """
    Lookup Resolver and Dry-Run Execution Planner.
    Calculates per-object Create, Update, Skip, and Cascade Delete metrics.
    """

    def resolve_and_plan(
        self,
        sheet_data: Dict[str, Dict[str, Any]],
        load_order: List[str],
        graph: Dict[str, Any],
        is_delete_mode: bool = False,
        executed_ids: Optional[Dict[str, List[str]]] = None
    ) -> Dict[str, Any]:
        """
        Executes dry run plan calculation across all objects.
        """
        salesforce_service.connect()
        sf = salesforce_service.sf

        plan_summary = {}
        total_creates = 0
        total_updates = 0
        total_deletes = 0
        total_skips = 0

        # Calculate per-layer action metrics
        for obj in load_order:
            if obj not in sheet_data:
                continue

            records = sheet_data[obj].get("records", [])
            ext_field = graph.get(obj, {}).get("external_id") or "External_Id__c"

            # Collect external IDs from sheet
            sheet_ext_ids = []
            for r in records:
                val = r.get(ext_field) or r.get("External_Id__c") or r.get("Name")
                if val and str(val).strip():
                    sheet_ext_ids.append(str(val).strip())

            # Query existing records in Salesforce by External_Id__c or Name
            existing_ext_ids: Set[str] = set()

            # Include previously executed IDs if provided
            if executed_ids and obj in executed_ids:
                existing_ext_ids.update(sheet_ext_ids)

            if sf and sheet_ext_ids and not existing_ext_ids:
                try:
                    chunk_size = 100
                    for i in range(0, len(sheet_ext_ids), chunk_size):
                        chunk = sheet_ext_ids[i:i + chunk_size]
                        in_clause = ", ".join([f"'{eid}'" for eid in chunk])
                        try:
                            soql = f"SELECT Id, {ext_field} FROM {obj} WHERE {ext_field} IN ({in_clause})"
                            res = sf.query(soql)
                            for row in res.get("records", []):
                                eid_val = row.get(ext_field) or row.get("External_Id__c")
                                if eid_val:
                                    existing_ext_ids.add(str(eid_val).strip())
                        except Exception:
                            # Fallback: Query by Name if External_Id__c field is missing from describe
                            soql = f"SELECT Id, Name FROM {obj} WHERE Name IN ({in_clause})"
                            res = sf.query(soql)
                            for row in res.get("records", []):
                                n_val = row.get("Name")
                                if n_val:
                                    existing_ext_ids.add(str(n_val).strip())
                except Exception as e:
                    logger.info(f"Existing record check note for {obj} ({e})")

            creates = 0
            updates = 0
            deletes = 0
            skips = 0

            for r in records:
                val = r.get(ext_field) or r.get("External_Id__c") or r.get("Name")
                eid_str = str(val).strip() if val else None
                action = str(r.get("Action", "")).upper().strip()

                if action == "DELETE" or is_delete_mode:
                    if eid_str in existing_ext_ids:
                        deletes += 1
                    else:
                        skips += 1
                else:
                    if eid_str in existing_ext_ids:
                        updates += 1
                    else:
                        creates += 1

            total_creates += creates
            total_updates += updates
            total_deletes += deletes
            total_skips += skips

            plan_summary[obj] = {
                "total_rows": len(records),
                "creates": creates,
                "updates": updates,
                "deletes": deletes,
                "skips": skips,
                "master_detail": graph.get(obj, {}).get("master_detail", [])
            }

        # Calculate cascade delete estimates if delete actions exist
        cascade_deletes = {}
        if total_deletes > 0:
            for parent_obj, p_plan in plan_summary.items():
                if p_plan["deletes"] > 0:
                    for child_obj, c_meta in graph.items():
                        for p_field, p_info in c_meta.get("parents", {}).items():
                            if p_info["parent_object"] == parent_obj and p_info.get("cascade_delete"):
                                est_count = p_plan["deletes"] * 3
                                cascade_deletes[child_obj] = cascade_deletes.get(child_obj, 0) + est_count

        return {
            "load_order": load_order,
            "total_creates": total_creates,
            "total_updates": total_updates,
            "total_deletes": total_deletes,
            "total_skips": total_skips,
            "cascade_deletes_estimated": cascade_deletes,
            "object_plans": plan_summary
        }


relational_planner = RelationalPlanner()
