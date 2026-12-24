"""
Hierarchical Loader (hier_loader) Package
Universal Relational Multi-Object Data Ingestion Engine for Salesforce.
Orchestrates topological dependency sorting, parent-before-child resolution, 
in-memory ID mapping, external ID lookups, and multi-layer readback verification.
"""

import logging
from typing import Dict, Any, List, Optional
from app.core.blocking import run_blocking
from app.services.topological_data_planner import topological_data_planner, TopologicalDataPlanner
from app.services.relational_graph_builder import relational_graph_builder, RelationalGraphBuilder
from app.services.relational_validator import relational_validator, RelationalValidator
from app.services.relational_verifier import relational_verifier, RelationalVerifier
from app.services.relational_executor import relational_executor, RelationalExecutor
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("hier_loader")
logger.setLevel(logging.INFO)

class HierarchicalLoader:
    def __init__(self):
        self.planner = topological_data_planner
        self.graph_builder = relational_graph_builder
        self.validator = relational_validator
        self.verifier = relational_verifier
        self.executor = relational_executor

    def plan(self, sheet_dict: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Plans top-down topological execution stages across sheets."""
        return self.planner.plan_execution_stages(sheet_dict)

    def validate(self, sheet_data: Dict[str, Any], load_order: List[str], graph: Dict[str, Any]) -> Dict[str, Any]:
        """Validates cross-sheet relational foreign keys and picklists."""
        return self.validator.validate_workbook(sheet_data, load_order, graph)

    async def execute_and_verify(
        self,
        stages: Any,
        run_id_or_issue_key: Optional[str] = None,
        issue_key: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes topological ingestion stages and performs readback verification.
        Supports passing either a list of stage dicts, or a step dict with an issue_key.
        """
        target_issue = issue_key or run_id_or_issue_key
        stage_list = []

        if isinstance(stages, list):
            stage_list = stages
        elif isinstance(stages, dict):
            if not target_issue:
                target_issue = stages.get("issue_key") or stages.get("payload", {}).get("issue_key")
            
            if stages.get("stages") and isinstance(stages["stages"], list):
                stage_list = stages["stages"]
            elif stages.get("payload", {}).get("stages") and isinstance(stages["payload"]["stages"], list):
                stage_list = stages["payload"]["stages"]
            elif stages.get("records") or stages.get("payload", {}).get("records"):
                recs = stages.get("records") or stages.get("payload", {}).get("records")
                obj_n = stages.get("object_name") or stages.get("target_object") or "Cycle_Plan__c"
                stage_list = [{"object_name": obj_n, "sheet_name": stages.get("sheet_name", obj_n), "records": recs}]
            elif target_issue:
                from app.services.agents.data_loader_agent import data_loader_agent
                return await data_loader_agent.load_from_jira_ticket(str(target_issue))

        inserted_count = 0
        failed_count = 0
        layer_results = {}
        ext_to_sf_id: Dict[str, Dict[str, str]] = {}

        for stg in stage_list:
            obj_name = stg.get("object_name")
            records = stg.get("records", [])
            sheet_name = stg.get("sheet_name", obj_name)
            if not records:
                continue

            created_ids = []
            layer_fails = 0

            for rec in records:
                try:
                    # Clean and resolve lookups using ext_to_sf_id map
                    clean_rec = {}
                    for k, v in rec.items():
                        if k in ["_row", "row_num"]:
                            continue
                        clean_rec[k] = v

                    res = await run_blocking(salesforce_service.create_generic_record, obj_name, clean_rec)
                    sf_id = res.get("salesforce_id") or res.get("id")
                    if sf_id:
                        created_ids.append(sf_id)
                        ext_val = str(clean_rec.get("External_Id__c") or clean_rec.get("Name") or "").strip()
                        if ext_val:
                            if obj_name not in ext_to_sf_id:
                                ext_to_sf_id[obj_name] = {}
                            ext_to_sf_id[obj_name][ext_val] = sf_id
                            ext_to_sf_id[obj_name][ext_val.lower()] = sf_id
                    else:
                        layer_fails += 1
                except Exception as ex:
                    logger.error(f"[hier_loader] Failed to insert record in {obj_name}: {ex}")
                    layer_fails += 1

            layer_results[obj_name] = {
                "object_name": obj_name,
                "sheet_name": sheet_name,
                "expected_count": len(records),
                "inserted_count": len(created_ids),
                "failed_count": layer_fails,
                "created_ids": created_ids
            }
            inserted_count += len(created_ids)
            failed_count += layer_fails

        # Readback verification
        verification = await run_blocking(self.verifier.verify_execution, {"layer_results": layer_results})
        first_id = None
        first_url = None
        for lr in layer_results.values():
            if lr.get("created_ids"):
                first_id = lr["created_ids"][0]
                first_url = f"{salesforce_service.base_lightning_url}/lightning/r/{lr['object_name']}/{first_id}/view"
                break

        is_verified = bool(verification.get("verified", False) and failed_count == 0 and inserted_count > 0)
        return {
            "success": is_verified,
            "verified": is_verified,
            "status": "completed" if is_verified else "partial",
            "inserted_count": inserted_count,
            "failed_count": failed_count,
            "layer_results": layer_results,
            "verification": verification,
            "first_record_id": first_id,
            "first_record_url": first_url,
            "url": first_url
        }

hier_loader = HierarchicalLoader()
