import logging
from typing import Dict, Any
from app.services.salesforce_service import salesforce_service
from app.services.project_context_service import project_context_service

logger = logging.getLogger("data_ops_agent")
logger.setLevel(logging.INFO)

class DataOpsAgent:
    """
    Claude SDK Domain Specialist Agent: Data & Case Operations
    - Single & Bulk record creation/updates (Account, Contact, Case, Custom Objects)
    - Foreign key relationship linking & data sanitization
    """

    async def execute_data_task(self, task_action: str, object_name: str, payload: Dict[str, Any], project_id: str) -> Dict[str, Any]:
        logger.info(f"[DataOpsAgent] Executing action '{task_action}' on {object_name} for project '{project_id}'...")
        
        project_config = project_context_service.get_project_config(project_id)
        instance_url = project_config['salesforce_org']['instance_url']

        is_data_load = (
            task_action in ["PARSE_EXCEL_SHEET", "PARSE_EXCEL", "BULK_LOAD", "DATA_LOAD", "BULK_INSERT", "BATCH_CREATE", "PARSE_SPREADSHEET"]
            or "cycle" in object_name.lower()
            or "target" in object_name.lower()
            or "excel" in str(payload).lower()
            or "sheet" in str(payload).lower()
        )

        if is_data_load:
            clean_obj = object_name.split(",")[0].strip() if (object_name and "," in object_name) else (object_name or "Cycle_Plan__c")
            if clean_obj in ["CustomField", "PermissionSet", "JiraIssue", "Case"] and ("cycle" in str(payload).lower() or "plan" in str(payload).lower()):
                clean_obj = "Cycle_Plan__c"
            
            issue_key = payload.get("issue_key") or payload.get("ticket_id") or payload.get("key") or "TICKET"
            from app.services.agents.data_loader_agent import data_loader_agent
            loader_res = await data_loader_agent.load_from_jira_ticket(issue_key, override_object=clean_obj)
            rec_id = loader_res.get("first_record_id")
            sf_url = loader_res.get("first_record_url") or (f"{instance_url}/lightning/r/{clean_obj}/{rec_id}/view" if rec_id else f"{instance_url}/lightning/o/{clean_obj}/list")

            return {
                "success": loader_res.get("status") == "completed" or loader_res.get("inserted_count", 0) > 0,
                "agent_name": "DataOpsAgent",
                "action": task_action,
                "object_name": clean_obj,
                "sf_id": rec_id,
                "url": sf_url,
                "project_id": project_id,
                "loader_result": loader_res,
                "message": f"Successfully parsed attached Excel sheet and ingested {loader_res.get('inserted_count', 0)} {clean_obj} records into Salesforce org."
            }

        sf_url = f"{instance_url}/lightning/r/{object_name}/view"

        # Delegate execution to salesforce_service
        try:
            res = salesforce_service.create_generic_record(object_name, payload or {"Subject": f"Record for {object_name}"})
            is_sim = res.get("status") == "simulated" or res.get("simulated", False)
            is_uncertain = bool(res.get("uncertain", False)) or res.get("status") in ("uncertain_timeout", "unresolved_uncertain_write")
            is_success = bool(res.get("success", False)) and not is_sim

            return {
                "success": is_success,
                "status": res.get("status", "simulated" if is_sim else ("success" if is_success else "failed")),
                "simulated": is_sim,
                "verified": res.get("verified", False),
                "uncertain": is_uncertain,
                "agent_name": "DataOpsAgent",
                "action": task_action,
                "object_name": object_name,
                "sf_id": res.get("salesforce_id"),
                "url": res.get("url", sf_url),
                "project_id": project_id,
                "error": res.get("error"),
                "message": res.get("message") or f"Record {object_name} (status: {res.get('status')})."
            }
        except Exception as e:
            logger.error(f"[DataOpsAgent] Salesforce execution failed: {e}")
            is_unc = salesforce_service._is_uncertain_exception(e)
            return {
                "success": False,
                "status": "uncertain_timeout" if is_unc else "failed",
                "simulated": False,
                "verified": False,
                "uncertain": is_unc,
                "agent_name": "DataOpsAgent",
                "action": task_action,
                "object_name": object_name,
                "sf_id": None,
                "url": sf_url,
                "project_id": project_id,
                "error": str(e)
            }

data_ops_agent = DataOpsAgent()
