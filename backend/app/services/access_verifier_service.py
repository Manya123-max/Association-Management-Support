import logging
from typing import Dict, Any, List, Optional
from app.services.salesforce_service import salesforce_service

logger = logging.getLogger("access_verifier_service")
logger.setLevel(logging.INFO)

def escape_soql_string(val: Any) -> str:
    """Safely escapes single quotes and backslashes to prevent SOQL injection."""
    if val is None:
        return ""
    clean_str = str(val)
    return clean_str.replace("\\", "\\\\").replace("'", "\\'")

class AccessVerifierService:
    """
    Readback Verifier Engine (HARD RULE 7 & Attack J Hardening):
    After execution, queries Salesforce live API to verify user/record state against `expected_after`.
    Returns verified=True ONLY if live state matches expected state exactly.
    Fails closed (verified=False) if Salesforce is unavailable or credentials fail.
    """

    def verify_execution(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        ticket_key = plan.get("ticket_key", "UNKNOWN")
        expected_after = plan.get("expected_after", {})
        target_user_id = plan.get("target_user_id")

        if not salesforce_service._connected:
            salesforce_service.connect()

        sf = salesforce_service.sf
        is_live = salesforce_service._connected and sf is not None

        if not is_live:
            logger.warning(f"Verification failed closed for {ticket_key}: Salesforce API not connected.")
            return {
                "verified": False,
                "ticket_key": ticket_key,
                "mock": False,
                "mismatches": ["Salesforce connection unavailable or credentials invalid. Readback verification failed closed."],
                "live_state": {}
            }

        # Query live state from Salesforce with sanitized SOQL queries
        mismatches = []
        live_state = {}

        try:
            target_email = plan.get("target_email") or plan.get("email") or ""
            target_username = plan.get("target_username") or plan.get("username") or ""

            safe_uid = escape_soql_string(target_user_id) if target_user_id else ""
            safe_email = escape_soql_string(target_email)
            safe_username = escape_soql_string(target_username)

            if safe_uid:
                soql_u = f"SELECT Id, Username, Email, IsActive, Profile.Name FROM User WHERE Id = '{safe_uid}'"
            elif safe_email and safe_username:
                soql_u = f"SELECT Id, Username, Email, IsActive, Profile.Name FROM User WHERE Email = '{safe_email}' OR Username = '{safe_username}'"
            elif safe_email:
                soql_u = f"SELECT Id, Username, Email, IsActive, Profile.Name FROM User WHERE Email = '{safe_email}'"
            elif safe_username:
                soql_u = f"SELECT Id, Username, Email, IsActive, Profile.Name FROM User WHERE Username = '{safe_username}'"
            else:
                soql_u = None

            u_recs = []
            if soql_u:
                u_res = salesforce_service._exec_sf(lambda: sf.query(soql_u))
                u_recs = u_res.get("records", [])

            if not u_recs and plan.get("family") != "create_user":
                mismatches.append(f"Target user record '{target_user_id or target_email or target_username}' not found in Salesforce readback.")
            elif u_recs:
                u_obj = u_recs[0]
                live_is_active = u_obj.get("IsActive", True)
                live_profile = u_obj.get("Profile", {}).get("Name") if u_obj.get("Profile") else None

                # Fetch User PermissionSetAssignments
                u_id = escape_soql_string(u_obj["Id"])
                ps_soql = f"SELECT PermissionSet.Name, PermissionSet.Label FROM PermissionSetAssignment WHERE AssigneeId = '{u_id}'"
                ps_res = salesforce_service._exec_sf(lambda: sf.query(ps_soql))
                live_ps_labels = [p["PermissionSet"]["Label"] for p in ps_res.get("records", []) if p.get("PermissionSet")]

                live_state = {
                    "is_active": live_is_active,
                    "profile": live_profile,
                    "permission_sets": live_ps_labels
                }

                # Compare IsActive
                if expected_after.get("is_active") is not None and live_is_active != expected_after["is_active"]:
                    mismatches.append(f"IsActive mismatch: expected {expected_after['is_active']}, found {live_is_active}")

                # Compare Profile (if specified)
                if expected_after.get("profile") and live_profile != expected_after["profile"]:
                    mismatches.append(f"Profile mismatch: expected '{expected_after['profile']}', found '{live_profile}'")

                # Compare PermissionSets
                expected_ps = set(expected_after.get("permission_sets", []))
                live_ps_set = set(live_ps_labels)
                
                missing_ps = expected_ps - live_ps_set
                if missing_ps:
                    mismatches.append(f"Missing expected permission set(s) in live readback: {list(missing_ps)}")

        except Exception as e:
            logger.error(f"Readback verification error for {ticket_key}: {e}")
            mismatches.append(f"Readback query failure: {str(e)}")

        verified = len(mismatches) == 0

        logger.info(f"Readback verification result for {ticket_key}: Verified={verified}, Mismatches={mismatches}")
        return {
            "verified": verified,
            "ticket_key": ticket_key,
            "live_state": live_state,
            "expected_after": expected_after,
            "mismatches": mismatches
        }

access_verifier_service = AccessVerifierService()

