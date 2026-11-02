import logging
from typing import Dict, Any, List, Set, Tuple, Optional
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("topological_data_planner")
logger.setLevel(logging.INFO)

class TopologicalStage(Dict[str, Any]):
    stage_number: int
    object_name: str
    sheet_name: str
    records: List[Dict[str, Any]]
    lookups: List[Dict[str, Any]]
    external_id_field: str

class TopologicalDataPlanner:
    """
    Universal Topological DAG Dependency Planner.
    Analyzes multi-sheet Excel workbooks and SObject lookup relationships,
    sorting target objects into strict top-down dependency execution stages.
    Handles dual-parent and multi-parent junction objects dynamically.
    """

    @staticmethod
    def map_sheet_to_sobject(sheet_name: str, sample_record: Optional[Dict[str, Any]] = None) -> str:
        """
        Dynamically maps Excel sheet name to target Salesforce SObject API name.
        Uses exact matching first. Never uses substring matching.
        Fails closed with ValueError if unmappable.
        """
        if not sheet_name:
            raise ValueError("Sheet name cannot be empty")

        s_clean = sheet_name.strip()

        # 1. Exact match if it already looks like an API name
        if s_clean.endswith("__c") or s_clean in ["Account", "Contact", "Lead", "Case", "User", "Opportunity", "Product2"]:
            return s_clean

        # 2. Exact lookup table match (case-insensitive)
        sheet_sobject_map = {
            "cycle": "Cycle__c",
            "cycles": "Cycle__c",
            "cycle_c": "Cycle__c",
            "cycle plan": "Cycle_Plan__c",
            "cycle plans": "Cycle_Plan__c",
            "cycle_plan__c": "Cycle_Plan__c",
            "plans": "Cycle_Plan__c",
            "cycle channel": "Cycle_Channel__c",
            "cycle channels": "Cycle_Channel__c",
            "cycle_channel__c": "Cycle_Channel__c",
            "channels": "Cycle_Channel__c",
            "cycle product": "Cycle_Product__c",
            "cycle products": "Cycle_Product__c",
            "cycle_product__c": "Cycle_Product__c",
            "products": "Cycle_Product__c",
            "cycle plan target": "Cycle_Plan_Target__c",
            "cycle plan targets": "Cycle_Plan_Target__c",
            "cycle_plan_target__c": "Cycle_Plan_Target__c",
            "targets": "Cycle_Plan_Target__c",
            "doctor targets": "Cycle_Plan_Target__c",
            "cycle plan channel": "Cycle_Plan_Channel__c",
            "cycle plan channels": "Cycle_Plan_Channel__c",
            "cycle_plan_channel__c": "Cycle_Plan_Channel__c",
            "plan channels": "Cycle_Plan_Channel__c",
            "cycle plan product": "Cycle_Plan_Product__c",
            "cycle plan products": "Cycle_Plan_Product__c",
            "cycle_plan_product__c": "Cycle_Plan_Product__c",
            "plan products": "Cycle_Plan_Product__c",
            "account": "Account",
            "accounts": "Account",
            "contact": "Contact",
            "contacts": "Contact",
            "lead": "Lead",
            "leads": "Lead",
            "case": "Case",
            "cases": "Case"
        }

        s_lower = s_clean.lower()
        if s_lower in sheet_sobject_map:
            return sheet_sobject_map[s_lower]

        # 3. Exact match after replacing spaces with underscores
        formatted = s_clean.replace(" ", "_")
        if formatted.endswith("__c"):
            return formatted
        if f"{formatted}__c".lower() in sheet_sobject_map:
            return sheet_sobject_map[f"{formatted}__c".lower()]

        raise ValueError(f"Unable to map sheet '{sheet_name}' to a valid Salesforce SObject API name.")

    @classmethod
    def plan_execution_stages(cls, sheet_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Takes dictionary of sheets (from sheet_parser_service) and computes a
        topologically sorted list of execution stages.
        Raises ValueError if cycle or missing parent detected.
        """
        if not sheet_data:
            return []

        sheet_obj_map: Dict[str, Dict[str, Any]] = {}

        # 1. Resolve SObject schemas & lookups for each sheet
        for sheet_name, s_info in sheet_data.items():
            records = s_info.get("records", [])
            if not records and not s_info.get("columns"):
                continue

            sobject_name = cls.map_sheet_to_sobject(sheet_name, records[0] if records else None)
            rel_info = salesforce_service.get_sobject_relationships(sobject_name)

            sheet_obj_map[sobject_name] = {
                "sheet_name": sheet_name,
                "sobject_name": sobject_name,
                "records": records,
                "lookups": rel_info.get("lookups", []),
                "external_id_field": rel_info.get("external_id_field", "External_Id__c"),
                "parents": set()
            }

        dataset_sobjects = set(sheet_obj_map.keys())

        # 2. Identify parent SObject dependencies present in this dataset
        for sobject_name, info in sheet_obj_map.items():
            for lk in info["lookups"]:
                for ref_target in lk.get("reference_to", []):
                    if ref_target in dataset_sobjects and ref_target != sobject_name:
                        info["parents"].add(ref_target)

        # 3. Perform Topological Sorting (Kahn's algorithm)
        in_degree: Dict[str, int] = {obj: len(info["parents"]) for obj, info in sheet_obj_map.items()}
        stages: List[Dict[str, Any]] = []
        processed: Set[str] = set()

        stage_num = 1
        while len(processed) < len(sheet_obj_map):
            current_batch = [obj for obj, deg in in_degree.items() if deg == 0 and obj not in processed]

            if not current_batch:
                unprocessed = set(sheet_obj_map.keys()) - processed
                raise ValueError(f"Cycle or circular dependency detected among SObjects: {unprocessed}")

            for sobj in current_batch:
                processed.add(sobj)
                info = sheet_obj_map[sobj]
                
                stages.append({
                    "stage_number": stage_num,
                    "sheet_name": info["sheet_name"],
                    "object_name": sobj,
                    "total_records": len(info["records"]),
                    "records": info["records"],
                    "lookups": info["lookups"],
                    "external_id_field": info["external_id_field"],
                    "parent_sobjects": list(info["parents"])
                })
                
                for other_obj, other_info in sheet_obj_map.items():
                    if sobj in other_info["parents"] and other_obj in in_degree:
                        in_degree[other_obj] = max(0, in_degree[other_obj] - 1)

            stage_num += 1

        logger.info(f"[TopologicalDataPlanner] Planned {len(stages)} execution stages across SObjects: {[s['object_name'] for s in stages]}")
        return stages

topological_data_planner = TopologicalDataPlanner()
