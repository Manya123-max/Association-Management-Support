import logging
import json
import os
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger("runbook_service")
logger.setLevel(logging.INFO)

# Default Runbook Definitions
DEFAULT_RUNBOOKS: Dict[str, Dict[str, Any]] = {
    "user_lifecycle": {
        "name": "User Creation & Deactivation",
        "matches": ["user", "create user", "deactivate", "reactivate", "offboarding", "onboarding", "provision user"],
        "tier": 1,
        "autonomous": True,
        "required_tools": [
            "jira_get_issue",
            "jira_add_comment",
            "jira_transition_issue",
            "salesforce_query_user",
            "salesforce_provision_user",
            "salesforce_deactivate_user"
        ],
        "guardrails": ["confirm_user_exists", "prod_requires_approver_field"]
    },
    "access_provisioning": {
        "name": "Access & Permission Set Assignment",
        "matches": ["permission set", "access provisioning", "assign profile", "role assignment"],
        "tier": 1,
        "autonomous": True,
        "required_tools": [
            "jira_get_issue",
            "jira_add_comment",
            "jira_transition_issue",
            "salesforce_query_user",
            "salesforce_assign_permission_set"
        ],
        "guardrails": ["policy_sfdc_sec_pol_202"]
    },
    "clm_docusign_access": {
        "name": "CLM & DocuSign Access Entitlement",
        "matches": ["clm", "docusign", "docusign_admin", "contract lifecycle"],
        "tier": 2,
        "autonomous": False,  # Governed by Policy SFDC-SEC-POL-202
        "required_tools": [
            "jira_get_issue",
            "jira_add_comment",
            "jira_transition_issue",
            "salesforce_assign_permission_set"
        ],
        "guardrails": ["policy_sfdc_sec_pol_202_strict_human_approval"]
    },
    "excel_data_load": {
        "name": "Cycle Plan & Excel Bulk Data Ingestion",
        "matches": ["cycle plan", "excel", "bulk data", "cycle_plan__c", "target"],
        "tier": 1,
        "autonomous": True,
        "required_tools": [
            "jira_get_issue",
            "jira_add_comment",
            "jira_transition_issue",
            "salesforce_bulk_upsert_records",
            "ops_load_cycle_plan_excel"
        ],
        "guardrails": ["multi_sheet_relational_mapping"]
    },
    "ddl_custom_object": {
        "name": "Custom SObject & DDL Field Mutation",
        "matches": ["custom object", "ddl", "create field", "schema mutation", "equipment_order__c"],
        "tier": 2,
        "autonomous": False,
        "required_tools": [
            "jira_get_issue",
            "jira_add_comment",
            "jira_transition_issue",
            "salesforce_create_custom_object",
            "salesforce_create_custom_field"
        ],
        "guardrails": ["tier2_human_approval_pop_up"]
    },
    "jira_guidance": {
        "name": "General Knowledge & Guidance Support",
        "matches": ["guidance", "banking", "question", "how to"],
        "tier": 1,
        "autonomous": True,
        "required_tools": [
            "jira_get_issue",
            "jira_add_comment",
            "jira_transition_issue"
        ],
        "guardrails": []
    }
}


class RunbookService:
    DEFAULT_REGISTRY_FILE = "tool_registry.json"

    def __init__(self):
        self.runbooks = DEFAULT_RUNBOOKS
        self.registry_file = self.DEFAULT_REGISTRY_FILE

    def discover_tools(self) -> Dict[str, List[str]]:
        """
        Discovers tools available across connected Jira, Salesforce, and Ops MCP services.
        Persists the registry in PostgreSQL (with isolated file override for tests).
        """
        from app.services.jira_mcp_service import jira_mcp_registry
        from app.services.salesforce_mcp_service import salesforce_mcp_registry

        jira_tools = [t["name"] for t in jira_mcp_registry.get_tool_definitions()]
        sfdc_tools = [t["name"] for t in salesforce_mcp_registry.get_tool_definitions() if not t["name"].endswith("_user") and t["name"] != "salesforce_assign_permission_set"]
        ops_tools = [
            "ops_load_cycle_plan_excel",
            "ops_provision_user",
            "ops_deactivate_user",
            "ops_assign_permission_set"
        ]

        registry = {
            "jira": list(set(jira_tools)),
            "salesforce": list(set(sfdc_tools)),
            "ops": ops_tools
        }

        if self.registry_file == self.DEFAULT_REGISTRY_FILE:
            try:
                from app.db.session import SyncSessionLocal
                from app.models.db_models import RunbookToolRegistryRecord, utc_now

                with SyncSessionLocal() as session:
                    rec = session.get(RunbookToolRegistryRecord, "default")
                    if rec:
                        rec.registry_payload = registry
                        rec.updated_at = utc_now()
                    else:
                        session.add(RunbookToolRegistryRecord(
                            registry_key="default",
                            registry_payload=registry,
                            updated_at=utc_now(),
                        ))
                    session.commit()
                return registry
            except Exception as e:
                logger.debug(f"PostgreSQL runbook registry save note: {e}")

        try:
            with open(self.registry_file, "w") as f:
                json.dump(registry, f, indent=2)
        except Exception as e:
            logger.warning(f"Could not save tool_registry.json: {e}")

        return registry

    def get_registered_tools(self) -> Dict[str, List[str]]:
        """Reads cached tool registry from PostgreSQL or runs tool discovery on the fly."""
        if self.registry_file == self.DEFAULT_REGISTRY_FILE:
            try:
                from app.db.session import SyncSessionLocal
                from app.models.db_models import RunbookToolRegistryRecord

                with SyncSessionLocal() as session:
                    rec = session.get(RunbookToolRegistryRecord, "default")
                    if rec and isinstance(rec.registry_payload, dict) and rec.registry_payload:
                        return rec.registry_payload
            except Exception as e:
                logger.debug(f"PostgreSQL runbook registry read note: {e}")

        if os.path.exists(self.registry_file):
            try:
                with open(self.registry_file, "r") as f:
                    return json.load(f)
            except Exception as _exc:
                logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/runbook_service.py', 173, _exc)
        return self.discover_tools()

    def match_runbook_for_ticket(self, summary: str, description: str = "") -> Dict[str, Any]:
        """Matches a Jira ticket payload to a specific Runbook Manifest family."""
        text = f"{summary} {description}".lower()

        # Check specific keywords first
        if "clm" in text or "docusign" in text:
            return self.runbooks["clm_docusign_access"]
        if "custom object" in text or "ddl" in text or "equipment_order" in text:
            return self.runbooks["ddl_custom_object"]
        if "cycle" in text or "excel" in text or "sheet" in text:
            return self.runbooks["excel_data_load"]
        if "permission" in text or "access" in text or "assign" in text:
            return self.runbooks["access_provisioning"]
        if "user" in text or "deactivate" in text or "provision" in text or "offboard" in text:
            return self.runbooks["user_lifecycle"]

        return self.runbooks["jira_guidance"]

    def preflight_check(self, issue_key: str, runbook: Dict[str, Any]) -> Tuple[str, Optional[str], List[str]]:
        """
        Preflight verification executed before running any agent tool calling sequence.
        Checks:
        1. Tool availability in tool registry
        2. Policy SFDC-SEC-POL-202 (CLM / DocuSign restricted entitlement)

        Returns tuple: (status, failure_reason, missing_tools)
        """
        registry = self.get_registered_tools()
        all_available_tools = set()
        for server, tools in registry.items():
            for t in tools:
                all_available_tools.add(t)

        required = runbook.get("required_tools", [])
        missing = [t for t in required if t not in all_available_tools]

        if missing:
            reason = f"Preflight Verification Failed for {issue_key}: Required MCP tools missing in environment registry: {missing}"
            logger.error(reason)
            return "NEEDS_HUMAN", reason, missing

        if not runbook.get("autonomous", True):
            reason = f"Preflight Gate (Policy SFDC-SEC-POL-202): Runbook '{runbook.get('name')}' requires explicit human approval."
            return "NEEDS_HUMAN", reason, []

        return "OK", None, []


runbook_service = RunbookService()
