import logging
from typing import Dict, Any
from app.services.project_context_service import project_context_service
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("schema_admin_agent")
logger.setLevel(logging.INFO)

class SchemaAdminAgent:
    """
    Claude SDK Domain Specialist Agent: Schema & Admin Operations
    - Tooling API & Metadata API Custom Field / Object DDL operations
    - Picklist value updates, validation rules, page layout updates
    """

    async def execute_schema_task(self, task_action: str, object_name: str, payload: Dict[str, Any], project_id: str) -> Dict[str, Any]:
        logger.info(f"[SchemaAdminAgent] Executing DDL action '{task_action}' on {object_name} for project '{project_id}'...")
        
        project_config = project_context_service.get_project_config(project_id)
        instance_url = project_config['salesforce_org']['instance_url']

        field_name = payload.get("field_name", "Custom_Field__c")
        if not field_name.endswith("__c"):
            field_name += "__c"

        sf_url = f"{instance_url}/lightning/setup/ObjectManager/{object_name}/FieldsAndRelationships/view" if object_name else f"{instance_url}/lightning/setup/ObjectManager/home"

        # Delegate execution to salesforce_service
        try:
            sf_res = salesforce_service.create_custom_field_and_relationship(
                target_object=object_name,
                field_name=field_name.rstrip("__c"),
                field_type=payload.get("field_type", "Text"),
                related_to_object=payload.get("related_to")
            )
            is_sim = sf_res.get("status") == "simulated" or sf_res.get("simulated", False)
            is_success = bool(sf_res.get("success", False)) and not is_sim

            return {
                "success": is_success,
                "status": sf_res.get("status", "simulated" if is_sim else ("success" if is_success else "failed")),
                "simulated": is_sim,
                "verified": sf_res.get("verified", False),
                "agent_name": "SchemaAdminAgent",
                "action": "TOOLING_DDL_FIELD",
                "object_name": object_name,
                "field_name": field_name,
                "sf_id": sf_res.get("field_id") or sf_res.get("salesforce_id"),
                "project_id": project_id,
                "url": sf_res.get("url", sf_url),
                "error": sf_res.get("error"),
                "message": sf_res.get("message") or f"Custom field '{field_name}' on object '{object_name}' (status: {sf_res.get('status')})."
            }
        except Exception as e:
            logger.error(f"[SchemaAdminAgent] Error creating custom field: {e}")
            return {
                "success": False,
                "status": "failed",
                "simulated": False,
                "verified": False,
                "agent_name": "SchemaAdminAgent",
                "action": "TOOLING_DDL_FIELD",
                "object_name": object_name,
                "field_name": field_name,
                "sf_id": None,
                "project_id": project_id,
                "url": sf_url,
                "error": str(e)
            }

schema_admin_agent = SchemaAdminAgent()
