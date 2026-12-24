import asyncio
import logging
from typing import Dict, Any, Optional
from app.services.salesforce_service import salesforce_service
from app.services.project_context_service import project_context_service

logger = logging.getLogger("identity_access_agent")
logger.setLevel(logging.INFO)

class IdentityAccessAgent:
    """
    Claude SDK Domain Specialist Agent: Identity & Access Management
    - Resolves User account creation, user deactivation, and updates
    - Manages Profile & Permission Set assignments
    - Validates Org License allocations against project caps
    """

    async def execute_identity_task(self, task_action: str, payload: Dict[str, Any], project_id: str) -> Dict[str, Any]:
        """Executes identity and permission tasks for the target project org."""
        logger.info(f"[IdentityAccessAgent] Executing action '{task_action}' for project '{project_id}'...")
        
        project_config = project_context_service.get_project_config(project_id)
        instance_url = project_config.get("salesforce_org", {}).get("instance_url", salesforce_service.base_lightning_url)

        usr = payload.get("username_or_email") or payload.get("email") or payload.get("user_id") or payload.get("user_email")
        perm_set = payload.get("permission_set") or payload.get("permission_set_name") or payload.get("perm_set")
        license_name = payload.get("license_name") or payload.get("license_developer_name")
        req_key = payload.get("issue_key") or payload.get("request_key")

        if task_action in ["deactivate_user", "OPS_DEACTIVATE_USER"]:
            if not usr:
                return {"success": False, "error": "Missing username_or_email for deactivation"}
            res = await asyncio.to_thread(salesforce_service.deactivate_user, username_or_email=usr, request_key=req_key)
            sf_id = res.get("salesforce_id") or res.get("id") or usr
            sf_url = f"{instance_url}/lightning/setup/ManageUsers/page?address=%2F{sf_id}%3Fnoredirect%3D1" if sf_id.startswith("005") else None
            return {
                "success": res.get("success", False),
                "agent_name": "IdentityAccessAgent",
                "action": task_action,
                "sf_id": sf_id,
                "target_user": usr,
                "project_id": project_id,
                "url": sf_url,
                "error": res.get("error"),
                "message": f"Deactivated user '{usr}' in Salesforce." if res.get("success") else res.get("error")
            }

        elif task_action in ["ASSIGN_PERM_SET", "grant_permission", "ops_assign_permission_set"]:
            if not usr:
                return {"success": False, "error": "Missing username_or_email for permission set assignment"}
            if not perm_set:
                return {"success": False, "error": "Missing permission_set_name for assignment. Cannot proceed without explicit permission set."}
            res = await asyncio.to_thread(
                salesforce_service.assign_permission_set,
                username_or_email=usr,
                permission_set_name=perm_set,
                request_key=req_key,
            )
            sf_id = res.get("salesforce_id") or res.get("id") or res.get("assignment_id")
            ps_id = res.get("permission_set_id")
            sf_url = f"{instance_url}/lightning/setup/PermSets/page?address=%2F{ps_id or sf_id}%3Fnoredirect%3D1" if (ps_id or sf_id) else None
            return {
                "success": res.get("success", False),
                "agent_name": "IdentityAccessAgent",
                "action": "ASSIGN_PERM_SET",
                "sf_id": sf_id,
                "salesforce_id": sf_id,
                "assignment_id": sf_id,
                "permission_set": perm_set,
                "permission_set_id": ps_id,
                "user_id": res.get("user_id"),
                "target_user": usr,
                "project_id": project_id,
                "url": sf_url,
                "error": res.get("error"),
                "message": f"Assigned Permission Set '{perm_set}' to {usr}." if res.get("success") else res.get("error")
            }

        elif task_action in ["ASSIGN_LICENSE", "ops_assign_permission_set_license"]:
            if not usr or not license_name:
                return {"success": False, "error": "Missing user or license_developer_name"}
            res = await asyncio.to_thread(
                salesforce_service.assign_permission_set_license,
                username_or_email=usr,
                license_developer_name=license_name,
                request_key=req_key,
            )
            sf_id = res.get("salesforce_id") or res.get("id")
            return {
                "success": res.get("success", False),
                "agent_name": "IdentityAccessAgent",
                "action": "ASSIGN_LICENSE",
                "sf_id": sf_id,
                "project_id": project_id,
                "url": None,
                "error": res.get("error"),
                "message": f"Assigned Permission Set License '{license_name}' to {usr}." if res.get("success") else res.get("error")
            }

        elif task_action in ["CREATE_USER", "PROVISION_USER", "OPS_PROVISION_USER", "ops_provision_user", "provision_user"]:
            email = payload.get("email") or usr
            last_name = payload.get("last_name") or "User"
            first_name = payload.get("first_name", "user")
            if not email:
                email = f"{str(first_name).lower().strip()}.{str(last_name).lower().strip()}@dev-ed.com"
            profile_name = payload.get("profile_name", "Standard User")
            res = await asyncio.to_thread(
                salesforce_service.provision_user,
                email=email,
                last_name=last_name,
                profile_name=profile_name,
                request_key=req_key,
            )
            sf_id = res.get("salesforce_id") or res.get("id") or res.get("user_id")
            sf_url = res.get("url") or (f"{instance_url}/lightning/setup/ManageUsers/page?address=%2F{sf_id}%3Fnoredirect%3D1" if (sf_id and str(sf_id).startswith("005")) else None)
            return {
                "success": res.get("success", False),
                "agent_name": "IdentityAccessAgent",
                "action": task_action,
                "sf_id": sf_id,
                "user_id": sf_id,
                "target_user": email,
                "project_id": project_id,
                "url": sf_url,
                "error": res.get("error"),
                "message": f"Provisioned User '{email}' in Salesforce." if res.get("success") else res.get("error")
            }

        elif task_action in ["RESET_PASSWORD", "OPS_RESET_PASSWORD", "reset_password", "ops_reset_password"]:
            if not usr:
                return {"success": False, "error": "Missing username_or_email for password reset"}
            res = await asyncio.to_thread(
                salesforce_service.reset_user_password,
                username_or_email=usr,
                new_password=payload.get("new_password"),
                require_change_on_login=payload.get("require_change_on_login", True),
                request_key=req_key
            )
            sf_id = res.get("user_id") or res.get("salesforce_id") or res.get("id")
            sf_url = res.get("url") or (f"{instance_url}/lightning/r/User/{sf_id}/view" if (sf_id and str(sf_id).startswith("005")) else None)
            return {
                "success": res.get("success", False),
                "agent_name": "IdentityAccessAgent",
                "action": "RESET_PASSWORD",
                "sf_id": sf_id,
                "user_id": sf_id,
                "target_user": usr,
                "project_id": project_id,
                "url": sf_url,
                "error": res.get("error"),
                "message": res.get("message") or (f"Password reset processed for '{usr}'." if res.get("success") else res.get("error"))
            }

        elif task_action in ["UNLOCK_USER", "OPS_UNLOCK_USER", "unlock_user", "ops_unlock_user"]:
            if not usr:
                return {"success": False, "error": "Missing username_or_email for user unlock"}
            if hasattr(salesforce_service, "unlock_user"):
                res = await asyncio.to_thread(salesforce_service.unlock_user, username_or_email=usr, request_key=req_key)
                sf_id = res.get("user_id") or res.get("salesforce_id") or res.get("id")
                sf_url = res.get("url") or (f"{instance_url}/lightning/r/User/{sf_id}/view" if (sf_id and str(sf_id).startswith("005")) else None)
                return {
                    "success": res.get("success", False),
                    "agent_name": "IdentityAccessAgent",
                    "action": "UNLOCK_USER",
                    "sf_id": sf_id,
                    "user_id": sf_id,
                    "target_user": usr,
                    "project_id": project_id,
                    "url": sf_url,
                    "error": res.get("error"),
                    "message": res.get("message") or (f"Unlocked user '{usr}' in Salesforce." if res.get("success") else res.get("error"))
                }

            user_info = await asyncio.to_thread(salesforce_service.query_user, usr)
            if not user_info.get("found"):
                return {"success": False, "error": f"User '{usr}' not found in Salesforce for unlock"}
            user_rec = user_info.get("user") or {}
            user_id = user_rec.get("Id")
            sf_url = f"{instance_url}/lightning/r/User/{user_id}/view" if (user_id and str(user_id).startswith("005")) else None

            if salesforce_service.sf and salesforce_service._connected:
                try:
                    ul_res = await asyncio.to_thread(
                        salesforce_service.sf.query,
                        f"SELECT Id, IsFrozen, IsPasswordLocked FROM UserLogin WHERE UserId = '{user_id}' LIMIT 1",
                    )
                    records = ul_res.get("records", [])
                    if not records:
                        return {"success": False, "error": f"UserLogin record not found for user '{usr}' ({user_id})"}
                    ul_id = records[0]["Id"]
                    await asyncio.to_thread(
                        salesforce_service.sf.UserLogin.update,
                        ul_id,
                        {"IsFrozen": False, "IsPasswordLocked": False},
                    )
                    return {
                        "success": True,
                        "agent_name": "IdentityAccessAgent",
                        "action": "UNLOCK_USER",
                        "sf_id": user_id,
                        "user_id": user_id,
                        "target_user": usr,
                        "project_id": project_id,
                        "url": sf_url,
                        "error": None,
                        "message": f"Unlocked and unfroze user '{usr}' in Salesforce."
                    }
                except Exception as e:
                    return {"success": False, "error": f"Failed to unlock user '{usr}': {str(e)}"}

            from app.config import settings
            if not settings.is_mock_allowed:
                return {"success": False, "error": f"Salesforce connection unavailable and mock mode is disabled. unlock_user for '{usr}' failed closed."}
            return {
                "success": True,
                "agent_name": "IdentityAccessAgent",
                "action": "UNLOCK_USER",
                "sf_id": user_id,
                "user_id": user_id,
                "target_user": usr,
                "project_id": project_id,
                "url": sf_url,
                "mock": True,
                "error": None,
                "message": f"Unlocked user '{usr}' in Salesforce (mock)."
            }

        else:
            return {
                "success": False,
                "error": f"Unsupported identity task action: '{task_action}'. Action failed closed."
            }

identity_access_agent = IdentityAccessAgent()
