import logging
import re
from typing import Dict, Any, List, Optional, Set
from app.services.salesforce_service import salesforce_service
from app.services.salesforce_metadata_service import salesforce_metadata_service

logger = logging.getLogger("relational_validator")
logger.setLevel(logging.INFO)

class RelationalValidator:
    """
    Validates relational Excel workbook data offline and against live Salesforce describe/SOQL.
    Enforces strict zero-write policy on any validation ambiguity or schema violation.
    """

    def validate_workbook(
        self,
        sheet_data: Dict[str, Dict[str, Any]],
        load_order: List[str],
        graph: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Executes complete validation suite across all sheets in workbook.
        Returns dict with 'valid': bool, 'errors': List[str], 'warnings': List[str].
        """
        errors = []
        warnings = []

        # Track external IDs per object across sheets to detect internal duplicates and broken parent links
        ext_ids_in_file: Dict[str, Set[str]] = {obj: set() for obj in load_order}

        # Step 1: Collect all External_Id__c values from file
        for obj in load_order:
            if obj not in sheet_data:
                continue
            records = sheet_data[obj].get("records", [])
            ext_field = graph.get(obj, {}).get("external_id", "External_Id__c")
            for idx, row in enumerate(records, start=2):
                val = str(row.get(ext_field) or row.get("External_Id__c") or "").strip()
                if val:
                    if val in ext_ids_in_file[obj]:
                        errors.append(f"Duplicate External ID '{val}' found in sheet '{obj}' at row {idx}.")
                    else:
                        ext_ids_in_file[obj].add(val)

        # Step 2: Per-sheet offline and live schema validation
        for obj in load_order:
            if obj not in sheet_data:
                continue

            records = sheet_data[obj].get("records", [])
            columns = sheet_data[obj].get("columns", [])
            obj_meta = graph.get(obj, {})
            writable_fields = obj_meta.get("writable", {})
            picklists = obj_meta.get("picklists", {})
            parents = obj_meta.get("parents", {})

            # Validate headers against writable fields & relationship syntax
            for col in columns:
                clean_col = str(col).strip()
                if "." in clean_col and clean_col.endswith(".External_Id__c"):
                    rel_prefix = clean_col.split(".")[0]
                    # Verify relationship prefix corresponds to a valid parent
                    valid_rel = any(p["relationship_name"] == rel_prefix for p in parents.values())
                    if not valid_rel:
                        errors.append(f"Sheet '{obj}' column '{clean_col}' references unknown relationship '{rel_prefix}'.")
                elif clean_col not in writable_fields and clean_col not in ["Id", "External_Id__c", "Action"]:
                    if clean_col not in ["CreatedDate", "LastModifiedDate"]:
                        warnings.append(f"Sheet '{obj}' contains column '{clean_col}' which is not marked createable in Salesforce describe.")

            # Validate each row
            for idx, row in enumerate(records, start=2):
                # 1. Non-null required fields
                for f_name, p_info in parents.items():
                    if not p_info["nillable"]:
                        rel_col = f"{p_info['relationship_name']}.External_Id__c"
                        raw_val = row.get(rel_col) or row.get(f_name)
                        if raw_val is None or str(raw_val).strip() == "":
                            errors.append(f"Sheet '{obj}' row {idx}: Required relationship '{rel_col}' is empty.")

                # 2. Picklist validation
                for p_field, valid_vals in picklists.items():
                    if p_field in row and row[p_field] is not None and str(row[p_field]).strip() != "":
                        val = str(row[p_field]).strip()
                        if valid_vals and val not in valid_vals:
                            errors.append(f"Sheet '{obj}' row {idx}: Invalid picklist value '{val}' for field '{p_field}'. Valid choices: {valid_vals}")

                # 3. Relationship parent external ID reference check (internal file link check)
                for f_name, p_info in parents.items():
                    rel_col = f"{p_info['relationship_name']}.External_Id__c"
                    parent_ext_id = row.get(rel_col)
                    if parent_ext_id and str(parent_ext_id).strip() != "":
                        p_ext_str = str(parent_ext_id).strip()
                        p_obj = p_info["parent_object"]
                        if p_obj in ext_ids_in_file and p_ext_str not in ext_ids_in_file[p_obj]:
                            # If not in file, verify via SOQL
                            try:
                                salesforce_service.connect()
                                res = salesforce_service.sf.query(f"SELECT Id FROM {p_obj} WHERE External_Id__c = '{p_ext_str}'")
                                if not res or res.get("totalSize", 0) == 0:
                                    errors.append(f"Sheet '{obj}' row {idx}: Parent reference '{rel_col}' = '{p_ext_str}' not found in file or Salesforce.")
                            except Exception:
                                errors.append(f"Sheet '{obj}' row {idx}: Broken parent reference '{rel_col}' = '{p_ext_str}'.")

                # 4. Live SOQL verification for raw 15/18 char IDs (OwnerId, Target__c, Product__c)
                for col_name, val in row.items():
                    if val and isinstance(val, str) and re.match(r"^(001|005|01t)[a-zA-Z0-9]{12,15}$", val.strip()):
                        raw_id = val.strip()
                        target_sobj = "Account" if raw_id.startswith("001") else ("User" if raw_id.startswith("005") else "Product2")
                        try:
                            salesforce_service.connect()
                            res = salesforce_service.sf.query(f"SELECT Id FROM {target_sobj} WHERE Id = '{raw_id}'")
                            if not res or res.get("totalSize", 0) == 0:
                                errors.append(f"Sheet '{obj}' row {idx}: Raw ID '{raw_id}' in column '{col_name}' does not exist in Salesforce {target_sobj}.")
                        except Exception as e:
                            errors.append(f"Sheet '{obj}' row {idx}: Failed to verify raw ID '{raw_id}' via SOQL: {e}")

        # Step 3: Business Rule A & Business Rule B validation for Cycle Planning domain
        cycle_chan_to_cycle = {}
        if "Cycle_Channel__c" in sheet_data:
            for r in sheet_data["Cycle_Channel__c"].get("records", []):
                ext_id = str(r.get("External_Id__c") or "").strip()
                cyc = str(r.get("Cycle__r.External_Id__c") or r.get("Cycle__c") or "").strip()
                if ext_id and cyc:
                    cycle_chan_to_cycle[ext_id] = cyc

        cycle_plan_to_cycle = {}
        if "Cycle_Plan__c" in sheet_data:
            for r in sheet_data["Cycle_Plan__c"].get("records", []):
                ext_id = str(r.get("External_Id__c") or "").strip()
                cyc = str(r.get("Cycle__r.External_Id__c") or r.get("Cycle__c") or "").strip()
                if ext_id and cyc:
                    cycle_plan_to_cycle[ext_id] = cyc

        cycle_prod_to_channel = {}
        if "Cycle_Product__c" in sheet_data:
            for r in sheet_data["Cycle_Product__c"].get("records", []):
                ext_id = str(r.get("External_Id__c") or "").strip()
                chan = str(r.get("Cycle_Channel__r.External_Id__c") or r.get("Cycle_Channel__c") or "").strip()
                if ext_id and chan:
                    cycle_prod_to_channel[ext_id] = chan

        cycle_plan_chan_to_channel = {}
        if "Cycle_Plan_Channel__c" in sheet_data:
            for idx, r in enumerate(sheet_data["Cycle_Plan_Channel__c"].get("records", []), start=2):
                ext_id = str(r.get("External_Id__c") or "").strip()
                plan_ext = str(r.get("Cycle_Plan__r.External_Id__c") or r.get("Cycle_Plan__c") or "").strip()
                chan_ext = str(r.get("Cycle_Channel__r.External_Id__c") or r.get("Cycle_Channel__c") or "").strip()
                if ext_id and chan_ext:
                    cycle_plan_chan_to_channel[ext_id] = chan_ext

                # Business Rule A check: Plan channel's cycle channel must be in the plan's cycle
                if plan_ext and chan_ext:
                    plan_cycle = cycle_plan_to_cycle.get(plan_ext)
                    chan_cycle = cycle_chan_to_cycle.get(chan_ext)
                    if plan_cycle and chan_cycle and plan_cycle != chan_cycle:
                        errors.append(
                            f"Rule A Violation: Sheet 'Cycle_Plan_Channel__c' row {idx}: "
                            f"Cycle Channel '{chan_ext}' belongs to cycle '{chan_cycle}', "
                            f"which does not match Cycle Plan '{plan_ext}' cycle '{plan_cycle}'."
                        )

        if "Cycle_Plan_Product__c" in sheet_data:
            for idx, r in enumerate(sheet_data["Cycle_Plan_Product__c"].get("records", []), start=2):
                plan_chan_ext = str(r.get("Cycle_Plan_Channel__r.External_Id__c") or r.get("Cycle_Plan_Channel__c") or "").strip()
                prod_ext = str(r.get("Cycle_Product__r.External_Id__c") or r.get("Cycle_Product__c") or "").strip()

                # Business Rule B check: Plan product's cycle product must be on the plan channel's cycle channel
                if plan_chan_ext and prod_ext:
                    plan_chan_channel = cycle_plan_chan_to_channel.get(plan_chan_ext)
                    prod_channel = cycle_prod_to_channel.get(prod_ext)
                    if plan_chan_channel and prod_channel and plan_chan_channel != prod_channel:
                        errors.append(
                            f"Rule B Violation: Sheet 'Cycle_Plan_Product__c' row {idx}: "
                            f"Cycle Product '{prod_ext}' belongs to cycle channel '{prod_channel}', "
                            f"which does not match Cycle Plan Channel '{plan_chan_ext}' channel '{plan_chan_channel}'."
                        )

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings
        }


relational_validator = RelationalValidator()
