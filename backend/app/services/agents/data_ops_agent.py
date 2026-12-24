import asyncio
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

            success = loader_res.get("status") == "completed" or loader_res.get("inserted_count", 0) > 0
            if not success:
                sf_url = None
            return {
                "success": success,
                "agent_name": "DataOpsAgent",
                "action": task_action,
                "object_name": clean_obj,
                "sf_id": rec_id,
                "url": sf_url,
                "project_id": project_id,
                "loader_result": loader_res,
                "message": f"Successfully parsed attached Excel sheet and ingested {loader_res.get('inserted_count', 0)} {clean_obj} records into Salesforce org." if success else f"Bulk data load failed: {loader_res.get('error', 'No records inserted')}",
                "error": None if success else loader_res.get("error", "No records inserted")
            }

        rec_id = None
        sf_url = None

        # Delegate execution to salesforce_service
        try:
            if task_action in ["PATCH_RECORD", "UPDATE_RECORD"] or payload.get("action") == "update":
                s_field = payload.get("search_field", "Name")
                s_val = payload.get("search_value") or payload.get("Name")
                u_fields = payload.get("update_fields") or payload.get("record_data") or {
                    k: v for k, v in payload.items() 
                    if k not in ["action", "object_name", "search_field", "search_value", "project_id", "issue_key"]
                }
                res = await asyncio.to_thread(
                    salesforce_service.update_generic_record,
                    object_name=object_name,
                    update_data=u_fields,
                    search_field=s_field,
                    search_value=s_val
                )
            else:
                res = await asyncio.to_thread(
                    salesforce_service.create_generic_record,
                    object_name,
                    payload or {"Subject": f"Record for {object_name}"},
                )
            if res.get("salesforce_id"):
                rec_id = res["salesforce_id"]
                sf_url = res.get("url") or f"{instance_url}/lightning/r/{object_name}/{rec_id}/view"
                return {
                    "success": True,
                    "agent_name": "DataOpsAgent",
                    "action": task_action,
                    "object_name": object_name,
                    "sf_id": rec_id,
                    "url": sf_url,
                    "project_id": project_id,
                    "message": f"Record {object_name} ({rec_id}) created/updated on {project_id}."
                }
            else:
                err_msg = res.get("error", "No salesforce_id returned from Salesforce API")
                return {
                    "success": False,
                    "agent_name": "DataOpsAgent",
                    "action": task_action,
                    "object_name": object_name,
                    "sf_id": None,
                    "url": None,
                    "project_id": project_id,
                    "error": err_msg,
                    "message": f"Failed to create/update {object_name}: {err_msg}"
                }
        except Exception as e:
            logger.error(f"Salesforce live API execution failed: {e}")
            return {
                "success": False,
                "agent_name": "DataOpsAgent",
                "action": task_action,
                "object_name": object_name,
                "sf_id": None,
                "url": None,
                "project_id": project_id,
                "error": str(e),
                "message": f"Failed to execute {task_action} on {object_name}: {e}"
            }

data_ops_agent = DataOpsAgent()
