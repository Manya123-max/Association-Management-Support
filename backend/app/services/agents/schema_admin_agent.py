import asyncio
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
        instance_url = project_config.get("salesforce_org", {}).get("instance_url", salesforce_service.base_lightning_url)

        try:
            if task_action in ["TOOLING_DDL_OBJECT", "create_custom_object"]:
                label = payload.get("label") or payload.get("object_label") or object_name.replace("__c", "").replace("_", " ")
                api_name = payload.get("api_name") or object_name
                res = await asyncio.to_thread(
                    salesforce_service.create_custom_object,
                    object_label=label,
                    plural_label=payload.get("plural_label", f"{label}s"),
                    api_name=api_name,
                    description=payload.get("description", f"Created for project {project_id}")
                )
                sf_id = res.get("salesforce_id") or res.get("id")
                sf_url = f"{instance_url}/lightning/setup/ObjectManager/{api_name}/Details/view" if sf_id else None
                return {
                    "success": res.get("success", False),
                    "agent_name": "SchemaAdminAgent",
                    "action": task_action,
                    "object_name": api_name,
                    "sf_id": sf_id,
                    "project_id": project_id,
                    "url": sf_url,
                    "error": res.get("error"),
                    "message": f"Custom object '{api_name}' created in Salesforce." if res.get("success") else res.get("error")
                }
            else:
                # Custom Field DDL
                field_name = payload.get("field_name") or payload.get("api_name", "Custom_Field__c")
                field_type = payload.get("field_type", "Text")
                field_label = payload.get("field_label") or field_name.replace("__c", "").replace("_", " ")
                related_to = payload.get("related_to_object")

                res = await asyncio.to_thread(
                    salesforce_service.create_custom_field_and_relationship,
                    target_object=object_name,
                    field_name=field_name,
                    field_type=field_type,
                    field_label=field_label,
                    related_to_object=related_to
                )
                sf_id = res.get("salesforce_id") or res.get("id")
                sf_url = f"{instance_url}/lightning/setup/ObjectManager/{object_name}/FieldsAndRelationships/view" if sf_id else None

                return {
                    "success": res.get("success", False),
                    "agent_name": "SchemaAdminAgent",
                    "action": "TOOLING_DDL_FIELD",
                    "object_name": object_name,
                    "field_name": field_name,
                    "sf_id": sf_id,
                    "project_id": project_id,
                    "url": sf_url,
                    "error": res.get("error"),
                    "message": f"Custom field '{field_name}' created on '{object_name}'." if res.get("success") else res.get("error")
                }
        except Exception as e:
            logger.error(f"[SchemaAdminAgent] Schema execution failed: {e}")
            return {
                "success": False,
                "agent_name": "SchemaAdminAgent",
                "error": str(e),
                "url": None
            }

schema_admin_agent = SchemaAdminAgent()
