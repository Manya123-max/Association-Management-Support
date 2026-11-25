import logging
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field
from app.models.access_request import AccessRequest
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("access_resolver_service")
logger.setLevel(logging.INFO)

class AccessResolutionResult(BaseModel):
    success: bool = True
    user_found: bool = False
    user_data: Optional[Dict[str, Any]] = None
    requested_profile: Optional[Dict[str, Any]] = None
    requested_role: Optional[Dict[str, Any]] = None
    permission_sets_to_add: List[Dict[str, Any]] = Field(default_factory=list)
    permission_sets_to_remove: List[Dict[str, Any]] = Field(default_factory=list)
    required_licenses: List[Dict[str, Any]] = Field(default_factory=list)
    current_permission_sets: List[Dict[str, Any]] = Field(default_factory=list)
    ambiguity_errors: List[str] = Field(default_factory=list)
    missing_records: List[str] = Field(default_factory=list)
    is_inactive_user: bool = False

class AccessResolverService:
    """
    Live Salesforce Org Resolver:
    Executes deterministic SOQL queries to resolve user, profile, role, permission sets, licenses,
    and current state assignments. Handles exact matching and ambiguity errors.
    """

    def _escape_soql(self, text: str) -> str:
        if not text:
            return ""
        return text.replace("'", "\\'")

    def resolve(self, req: AccessRequest, project_config: Optional[Dict[str, Any]] = None) -> AccessResolutionResult:
        result = AccessResolutionResult()

        if not salesforce_service._connected:
            salesforce_service.connect()

        sf = salesforce_service.sf
        is_live = salesforce_service._connected and sf is not None

        # ---------------------------------------------------------------------
        # 1. USER RESOLUTION
        # ---------------------------------------------------------------------
        if req.family in ["reactivate_user", "deactivate_user", "add_permission_set", "remove_permission_set", "change_profile", "change_role"]:
            user_identifier = req.user_email or req.username
            fn = req.first_name
            ln = req.last_name

            records = []
            if is_live:
                try:
                    where_clauses = []
                    if user_identifier:
                        escaped = self._escape_soql(user_identifier)
                        where_clauses.append(f"Username = '{escaped}' OR Email = '{escaped}'")
                    elif fn and ln:
                        e_fn, e_ln = self._escape_soql(fn), self._escape_soql(ln)
                        where_clauses.append(f"FirstName = '{e_fn}' AND LastName = '{e_ln}'")

                    if where_clauses:
                        soql = f"SELECT Id, Username, Email, IsActive, ProfileId, Profile.Name, Profile.UserLicenseId, Profile.UserLicense.Name, UserRoleId, UserRole.Name FROM User WHERE ({' OR '.join(where_clauses)})"
                        res = salesforce_service._exec_sf(lambda: sf.query(soql))
                        records = res.get("records", [])
                except Exception as e:
                    logger.error(f"Failed to query user in Salesforce: {e}")

            if len(records) == 1:
                result.user_found = True
                usr = records[0]
                result.user_data = {
                    "Id": usr.get("Id"),
                    "Username": usr.get("Username"),
                    "Email": usr.get("Email"),
                    "IsActive": usr.get("IsActive", True),
                    "ProfileId": usr.get("ProfileId"),
                    "ProfileName": usr.get("Profile", {}).get("Name") if usr.get("Profile") else None,
                    "UserLicenseId": usr.get("Profile", {}).get("UserLicenseId") if usr.get("Profile") else None,
                    "UserLicenseName": usr.get("Profile", {}).get("UserLicense", {}).get("Name") if (usr.get("Profile") and usr.get("Profile", {}).get("UserLicense")) else None,
                    "UserRoleId": usr.get("UserRoleId"),
                    "UserRoleName": usr.get("UserRole", {}).get("Name") if usr.get("UserRole") else None,
                }

                if not result.user_data["IsActive"] and req.family in ["add_permission_set", "remove_permission_set", "change_profile"]:
                    result.is_inactive_user = True
                    result.ambiguity_errors.append(f"inactive_user: Target user '{usr.get('Username')}' is inactive.")

            elif len(records) == 0:
                result.user_found = False
                result.missing_records.append(f"missing_user: Target user '{user_identifier or fn}' not found in Salesforce.")
            else: # len(records) > 1
                result.user_found = False
                result.ambiguity_errors.append(f"ambiguous_user: Found {len(records)} matching users for '{user_identifier or fn}'. Exact unique match required.")

        # ---------------------------------------------------------------------
        # 2. PROFILE RESOLUTION
        # ---------------------------------------------------------------------
        if req.profile:
            p_name = req.profile.strip()
            if is_live:
                try:
                    escaped_p = self._escape_soql(p_name)
                    p_soql = f"SELECT Id, Name FROM Profile WHERE Name = '{escaped_p}'"
                    p_res = salesforce_service._exec_sf(lambda: sf.query(p_soql))
                    p_recs = p_res.get("records", [])
                    if len(p_recs) == 1:
                        result.requested_profile = {"Id": p_recs[0]["Id"], "Name": p_recs[0]["Name"]}
                    else:
                        result.missing_records.append(f"unknown_profile: Profile '{p_name}' not found in Salesforce.")
                except Exception as e:
                    logger.error(f"Error querying Profile '{p_name}': {e}")
                    result.missing_records.append(f"unknown_profile: Profile '{p_name}' query failed.")

        # ---------------------------------------------------------------------
        # 3. ROLE RESOLUTION
        # ---------------------------------------------------------------------
        if req.role:
            r_name = req.role.strip()
            if is_live:
                try:
                    escaped_r = self._escape_soql(r_name)
                    r_soql = f"SELECT Id, Name FROM UserRole WHERE Name = '{escaped_r}'"
                    r_res = salesforce_service._exec_sf(lambda: sf.query(r_soql))
                    r_recs = r_res.get("records", [])
                    if len(r_recs) == 1:
                        result.requested_role = {"Id": r_recs[0]["Id"], "Name": r_recs[0]["Name"]}
                    else:
                        result.missing_records.append(f"unknown_role: Role '{r_name}' not found in Salesforce.")
                except Exception as e:
                    logger.error(f"Error querying Role '{r_name}': {e}")

        # ---------------------------------------------------------------------
        # 4. PERMISSION SETS RESOLUTION (ADD & REMOVE)
        # ---------------------------------------------------------------------
        all_ps_names = set(req.permission_sets_add + req.permission_sets_remove)
        ps_map = {}
        if all_ps_names and is_live:
            try:
                formatted_names = ", ".join([f"'{self._escape_soql(n)}'" for n in all_ps_names])
                ps_soql = f"SELECT Id, Name, Label, LicenseId, License.Name FROM PermissionSet WHERE Name IN ({formatted_names}) OR Label IN ({formatted_names})"
                ps_res = salesforce_service._exec_sf(lambda: sf.query(ps_soql))
                for ps_rec in ps_res.get("records", []):
                    ps_info = {
                        "Id": ps_rec["Id"],
                        "Name": ps_rec["Name"],
                        "Label": ps_rec["Label"],
                        "LicenseId": ps_rec.get("LicenseId"),
                        "LicenseName": ps_rec.get("License", {}).get("Name") if ps_rec.get("License") else None
                    }
                    ps_map[ps_rec["Name"].lower()] = ps_info
                    ps_map[ps_rec["Label"].lower()] = ps_info
            except Exception as e:
                logger.error(f"Failed to query PermissionSet records: {e}")

        # Map requested permsets to resolved objects
        for requested_name in req.permission_sets_add:
            clean_n = requested_name.strip().lower()
            if clean_n in ps_map:
                ps_obj = ps_map[clean_n]
                result.permission_sets_to_add.append(ps_obj)

                # Validate User License compatibility
                lic_id = ps_obj.get("LicenseId")
                if lic_id and str(lic_id).startswith("100") and result.user_data:
                    user_lic_id = result.user_data.get("UserLicenseId")
                    user_lic_name = result.user_data.get("UserLicenseName") or "Standard User License"
                    ps_lic_name = ps_obj.get("LicenseName") or "Required User License"
                    if user_lic_id and user_lic_id != lic_id:
                        err_msg = (
                            f"license_mismatch: Target user '{result.user_data.get('Username')}' has User License '{user_lic_name}', "
                            f"but Permission Set '{ps_obj.get('Label')}' requires User License '{ps_lic_name}'. "
                            f"Salesforce blocks assignment with FIELD_INTEGRITY_EXCEPTION. User license upgrade required."
                        )
                        result.ambiguity_errors.append(err_msg)
                        logger.warning(f"[Resolver] {err_msg}")
            else:
                result.missing_records.append(f"unknown_permission_set: Permission set '{requested_name}' not found in Salesforce.")

        for requested_name in req.permission_sets_remove:
            clean_n = requested_name.strip().lower()
            if clean_n in ps_map:
                result.permission_sets_to_remove.append(ps_map[clean_n])
            else:
                result.missing_records.append(f"unknown_permission_set: Permission set '{requested_name}' not found in Salesforce.")

        # ---------------------------------------------------------------------
        # 5. LICENSE RESOLUTION FOR PERMISSION SETS
        # ---------------------------------------------------------------------
        needed_license_ids = {ps["LicenseId"] for ps in result.permission_sets_to_add if ps.get("LicenseId") and str(ps.get("LicenseId")).startswith("0PL")}
        if needed_license_ids and is_live:
            try:
                formatted_lic_ids = ", ".join([f"'{lic_id}'" for lic_id in needed_license_ids])
                lic_soql = f"SELECT Id, DeveloperName, MasterLabel FROM PermissionSetLicense WHERE Id IN ({formatted_lic_ids})"
                lic_res = salesforce_service._exec_sf(lambda: sf.query(lic_soql))
                for lic in lic_res.get("records", []):
                    result.required_licenses.append({
                        "Id": lic["Id"],
                        "DeveloperName": lic["DeveloperName"],
                        "MasterLabel": lic["MasterLabel"]
                    })
            except Exception as e:
                logger.error(f"Failed to query PermissionSetLicense: {e}")

        # ---------------------------------------------------------------------
        # 6. CURRENT STATE ASSIGNMENTS QUERY
        # ---------------------------------------------------------------------
        if result.user_found and result.user_data and is_live:
            u_id = result.user_data["Id"]
            try:
                assign_soql = f"SELECT Id, PermissionSetId, PermissionSet.Name, PermissionSet.Label FROM PermissionSetAssignment WHERE AssigneeId = '{u_id}'"
                assign_res = salesforce_service._exec_sf(lambda: sf.query(assign_soql))
                for a in assign_res.get("records", []):
                    if a.get("PermissionSet"):
                        result.current_permission_sets.append({
                            "AssignmentId": a["Id"],
                            "PermissionSetId": a["PermissionSetId"],
                            "Name": a["PermissionSet"]["Name"],
                            "Label": a["PermissionSet"]["Label"]
                        })
            except Exception as e:
                logger.error(f"Failed to query PermissionSetAssignment for {u_id}: {e}")

        if result.ambiguity_errors or result.missing_records:
            result.success = False

        return result

access_resolver_service = AccessResolverService()
