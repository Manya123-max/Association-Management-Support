"""
Intelligent Fallback Diagnostic Service.
Analyzes failed Salesforce operations and generates structured Human Remediation Runbooks.
"""
from typing import Dict, Any, List
import logging

logger = logging.getLogger("fallback_diagnostic")


class FallbackDiagnosticService:
    def diagnose(
        self,
        raw_error: str,
        ticket_key: str,
        target_object: str = "Case",
        field_or_entity: str = ""
    ) -> Dict[str, Any]:
        """
        Maps raw Salesforce errors to clear root causes and 3-step human remediation guides.
        Supports both structured Salesforce error codes and diagnostic substring patterns.
        """
        from app.services.salesforce_service import salesforce_service
        base_sf_url = salesforce_service.base_lightning_url or salesforce_service.base_url or "https://login.salesforce.com"

        err_str = str(raw_error or "").lower()

        # Pattern 1: Insufficient Privileges / Missing Field-Level Security
        if any(k in err_str for k in [
            "insufficient_access_on_cross_reference_entity",
            "insufficient_access_or_readonly",
            "insufficient",
            "privilege",
            "fls",
            "access",
            "denied"
        ]):
            category = "Insufficient Privileges / Missing FLS"
            root_cause = (
                f"Salesforce blocked access to {target_object}. Custom fields or objects "
                "require explicit Field-Level Security (FLS) or Object permissions on the user profile."
            )
            remediation_steps = [
                f"Navigate to Setup → Object Manager → {target_object} → Fields & Relationships in Salesforce.",
                f"Click on the field ({field_or_entity or 'target field'}) and click 'Set Field-Level Security'.",
                "Check 'Visible' and 'Read-Only' checkboxes for your System Administrator profile, then click Save."
            ]
            direct_url = f"{base_sf_url}/lightning/setup/ObjectManager/{target_object}/FieldsAndRelationships/view"

        # Pattern 2: Validation Rule Blocked Insertion
        elif any(k in err_str for k in ["field_custom_validation_exception", "validation", "custom_validation"]):
            category = "Validation Rule Violation"
            root_cause = (
                f"A Salesforce Validation Rule on {target_object} rejected the record payload. "
                f"Error detail: {raw_error}"
            )
            remediation_steps = [
                f"Navigate to Setup → Object Manager → {target_object} → Validation Rules in Salesforce.",
                "Review the active rule criteria and note the required field value.",
                f"Update the ticket with the required value, or temporarily deactivate the rule."
            ]
            direct_url = f"{base_sf_url}/lightning/setup/ObjectManager/{target_object}/ValidationRules/view"

        # Pattern 3: Required Field Missing
        elif any(k in err_str for k in ["required_field_missing", "required", "missing_field", "cannot be null"]):
            category = "Required Field Missing"
            root_cause = (
                f"The {target_object} record requires a mandatory field that was not present in the Jira ticket payload."
            )
            remediation_steps = [
                f"Open the {target_object} in Object Manager → Fields & Relationships.",
                "Identify fields marked with a red required asterisk.",
                "Supply the required field in the ticket description and re-trigger the AI Agent."
            ]
            direct_url = f"{base_sf_url}/lightning/setup/ObjectManager/{target_object}/FieldsAndRelationships/view"

        # Pattern 4: Record Locked by Approval or Process
        elif any(k in err_str for k in ["entity_is_locked", "record is locked", "unable to lock row"]):
            category = "Record Locked by Approval Process"
            root_cause = (
                f"The target {target_object} record is currently locked in an active approval process or background transaction."
            )
            remediation_steps = [
                f"Check the Approval History related list on the {target_object} record in Salesforce.",
                "Approve, reject, or recall the pending approval step, or wait for the background batch to complete.",
                "Re-run the agent execution once the lock is released."
            ]
            direct_url = f"{base_sf_url}/lightning/setup/ObjectManager/{target_object}/Details/view"

        # Pattern 5: Storage or Quota Limit Exceeded
        elif any(k in err_str for k in ["storage_limit_exceeded", "license_limit_exceeded", "storage quota"]):
            category = "Storage or License Quota Exceeded"
            root_cause = (
                f"The target Salesforce organization has exceeded its available data/file storage or license limit."
            )
            remediation_steps = [
                "Navigate to Setup → Company Information → Storage Usage in Salesforce.",
                "Review used storage and clean up obsolete records or request additional storage.",
                "Verify active user licenses before creating new user accounts."
            ]
            direct_url = f"{base_sf_url}/lightning/setup/CompanyResourceDiskUsage/home"

        # Pattern 6: Metadata API / Tooling Deployment Limitation
        elif "customobject" in err_str or "metadata" in err_str or "tooling" in err_str:
            category = "Metadata API Schema Restriction"
            root_cause = (
                "Direct REST creation of Custom Objects is restricted in modern Salesforce API versions (v60+). "
                "Schema deployment requires Metadata API permissions or UI Object Manager creation."
            )
            remediation_steps = [
                "Navigate to Setup → Object Manager in Salesforce.",
                "Click the blue 'Create' button at top-right → select 'Custom Object'.",
                f"Enter Label '{field_or_entity or 'Custom Entity'}' and click Save."
            ]
            direct_url = f"{base_sf_url}/lightning/setup/ObjectManager/home"

        # Pattern 7: Generic Fallback
        else:
            category = "Salesforce Execution Exception"
            root_cause = f"The Salesforce operation did not complete: {raw_error}"
            remediation_steps = [
                f"Verify your Salesforce session and connection at {base_sf_url}.",
                "Check Setup → App Manager → Claude_Support_Agent policies.",
                "Review the ticket details in Jira and execute manually if necessary."
            ]
            direct_url = f"{base_sf_url}/lightning/setup/ObjectManager/{target_object}/Details/view"

        return {
            "ticket_key": ticket_key,
            "category": category,
            "root_cause": root_cause,
            "remediation_steps": remediation_steps,
            "direct_url": direct_url,
            "raw_error": str(raw_error)
        }


fallback_diagnostic_service = FallbackDiagnosticService()
