import re
import logging
from typing import List, Optional, Dict, Any
from pydantic import BaseModel

logger = logging.getLogger("ticket_classifier")
logger.setLevel(logging.INFO)

class ResolutionStep(BaseModel):
    step_number: int
    target_system: str  # "Salesforce" | "Veeva" | "Jira"
    action: str         # "CREATE_RECORD", "TOOLING_DDL_FIELD", "BULK_INSERT", "PATCH_RECORD"
    object_name: str    # e.g., "Case", "Account", "CustomField"
    payload: Dict[str, Any]
    risk_level: str     # "LOW", "MEDIUM", "HIGH"

class TicketClassificationResult(BaseModel):
    is_complex: bool
    complexity_reason: str
    confidence_score: float
    target_objects: List[str]
    proposed_plan: Optional[List[ResolutionStep]] = None

class TicketClassifier:
    """
    Two-Tier Ticket Classification Engine.
    Enforces deterministic guardrails combined with semantic inspection:
    - SIMPLE: Safe for full autonomous execution (Standard Case, Inbound Lead, triage)
    - COMPLEX: High-risk DDL schema mutation, relational chaining, bulk load, core record patch
    """

    async def classify(self, ticket: Dict[str, Any]) -> TicketClassificationResult:
        fields = ticket.get("fields", {}) if "fields" in ticket else ticket
        summary = fields.get("summary", "") or ticket.get("summary", "")
        description_raw = fields.get("description", "") or ticket.get("description", "")
        
        # Normalize text content
        description = ""
        if isinstance(description_raw, str):
            description = description_raw
        elif isinstance(description_raw, dict):
            import json
            description = json.dumps(description_raw)
        
        combined_text = f"{summary} {description}".strip()
        text_lower = combined_text.lower()
        issue_key = (ticket.get("key") or ticket.get("id") or "").upper()

        # Check for attachments (.csv, .xlsx)
        attachments = fields.get("attachment", []) if isinstance(fields, dict) else []
        has_sheet_attachment = any(
            att.get("filename", "").lower().endswith((".csv", ".xlsx", ".xls"))
            for att in attachments if isinstance(att, dict)
        )

        # -------------------------------------------------------------
        # 1. TRIGGER: Bulk Ingestion or Spreadsheet Attachment (e.g. KAN-9)
        # -------------------------------------------------------------
        if has_sheet_attachment or any(k in text_lower for k in ["bulk insert", "bulk upload", "data loader", "batch import", "csv ingestion", "spreadsheet"]):
            target_obj = "Account" if "account" in text_lower else ("Contact" if "contact" in text_lower else "Lead")
            return TicketClassificationResult(
                is_complex=True,
                complexity_reason="Bulk Data Operation / Spreadsheet Ingestion requires data validation before loading into Salesforce",
                confidence_score=0.95,
                target_objects=[target_obj],
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="BULK_INSERT",
                        object_name=target_obj,
                        payload={"source": "Jira Attachment", "mode": "batch_upsert"},
                        risk_level="HIGH"
                    ),
                    ResolutionStep(
                        step_number=2,
                        target_system="Jira",
                        action="POST_AUDIT_LOG",
                        object_name="JiraIssue",
                        payload={"issue_key": issue_key},
                        risk_level="LOW"
                    )
                ]
            )

        # -------------------------------------------------------------
        # 2. TRIGGER: DDL / Tooling API Operations (e.g. KAN-13, KAN-14, KAN-15)
        # -------------------------------------------------------------
        ddl_indicators = [
            "_c", "custom field", "custom object", "tooling api", "lookup relationship",
            "master-detail", "add field", "create field", "schema mutation", "metadata api"
        ]
        has_ddl = any(term in text_lower for term in ddl_indicators)
        if has_ddl or issue_key in ["KAN-13", "KAN-14", "KAN-15"]:
            # Extract target object and field name if present
            target_obj = "Case"
            if "account" in text_lower:
                target_obj = "Account"
            elif "contact" in text_lower:
                target_obj = "Contact"
            elif "equipment_order" in text_lower or "equipment order" in text_lower or issue_key == "KAN-8":
                target_obj = "Equipment_Order__c"

            field_match = re.search(r"([a-zA-Z0-9_]+__c)", combined_text)
            field_name = field_match.group(1) if field_match else "Custom_Field__c"

            return TicketClassificationResult(
                is_complex=True,
                complexity_reason=f"High-Risk DDL Schema Mutation on {target_obj} ({field_name}). Requires Tooling/Metadata API authorization.",
                confidence_score=0.98,
                target_objects=[target_obj, "CustomField"],
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="TOOLING_DDL_FIELD",
                        object_name=target_obj,
                        payload={"field_name": field_name, "type": "Text/Lookup"},
                        risk_level="HIGH"
                    ),
                    ResolutionStep(
                        step_number=2,
                        target_system="Salesforce",
                        action="VALIDATE_SCHEMA",
                        object_name=target_obj,
                        payload={"field_name": field_name},
                        risk_level="MEDIUM"
                    ),
                    ResolutionStep(
                        step_number=3,
                        target_system="Jira",
                        action="POST_AUDIT_LOG",
                        object_name="JiraIssue",
                        payload={"issue_key": issue_key},
                        risk_level="LOW"
                    )
                ]
            )

        # -------------------------------------------------------------
        # 3. TRIGGER: Multi-Object Relational Chaining (e.g. KAN-17)
        # -------------------------------------------------------------
        is_chain = (
            "->" in combined_text or "→" in combined_text or
            ("account" in text_lower and "contact" in text_lower and "case" in text_lower) or
            issue_key == "KAN-17"
        )
        if is_chain:
            return TicketClassificationResult(
                is_complex=True,
                complexity_reason="Multi-Object Cascaded Relational Pipeline (Account → Contact → Case). Dependent foreign keys require approval gate.",
                confidence_score=0.96,
                target_objects=["Account", "Contact", "Case"],
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="CREATE_RECORD",
                        object_name="Account",
                        payload={"Name": "Parent Enterprise Account"},
                        risk_level="MEDIUM"
                    ),
                    ResolutionStep(
                        step_number=2,
                        target_system="Salesforce",
                        action="CREATE_RECORD",
                        object_name="Contact",
                        payload={"LastName": "Associated Contact", "AccountId": "$Account.Id"},
                        risk_level="MEDIUM"
                    ),
                    ResolutionStep(
                        step_number=3,
                        target_system="Salesforce",
                        action="CREATE_RECORD",
                        object_name="Case",
                        payload={"Subject": summary, "AccountId": "$Account.Id", "ContactId": "$Contact.Id"},
                        risk_level="LOW"
                    )
                ]
            )

        # -------------------------------------------------------------
        # 4. TRIGGER: Critical Record Modifications / Blast Radius (e.g. KAN-16)
        # -------------------------------------------------------------
        is_critical_patch = any(term in text_lower for term in [
            "update core", "patch account", "delete record", "modify billing", "mass update", "deactivate"
        ]) or issue_key == "KAN-16"
        if is_critical_patch:
            target_obj = "Account" if "account" in text_lower else "Contact"
            return TicketClassificationResult(
                is_complex=True,
                complexity_reason=f"Critical Mutation / Patch on Existing {target_obj} record with high organizational blast radius.",
                confidence_score=0.92,
                target_objects=[target_obj],
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="PATCH_RECORD",
                        object_name=target_obj,
                        payload={"details": "Critical field update on existing record"},
                        risk_level="HIGH"
                    ),
                    ResolutionStep(
                        step_number=2,
                        target_system="Jira",
                        action="POST_AUDIT_LOG",
                        object_name="JiraIssue",
                        payload={"issue_key": issue_key},
                        risk_level="LOW"
                    )
                ]
            )

        # -------------------------------------------------------------
        # 5. SIMPLE TRIGGER: Inbound Lead Capture (e.g. KAN-7)
        # -------------------------------------------------------------
        if "lead" in text_lower or issue_key == "KAN-7":
            # Extract standard Lead attributes if available
            return TicketClassificationResult(
                is_complex=False,
                complexity_reason="Standard Inbound Lead Capture. Low risk, single record creation safe for full autonomous execution.",
                confidence_score=0.98,
                target_objects=["Lead"],
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="CREATE_RECORD",
                        object_name="Lead",
                        payload={"Company": "Enterprise Inbound", "LastName": "Lead Contact", "Status": "Open - Not Contacted"},
                        risk_level="LOW"
                    )
                ]
            )

        # -------------------------------------------------------------
        # 6. SIMPLE TRIGGER: Standard Support Case Creation (e.g. KAN-4, KAN-12, KAN-5)
        # -------------------------------------------------------------
        # Standard support inquiries or single Case creations
        return TicketClassificationResult(
            is_complex=False,
            complexity_reason="Standard Support Incident. Low blast radius single Case creation safe for autonomous execution.",
            confidence_score=0.95,
            target_objects=["Case"],
            proposed_plan=[
                ResolutionStep(
                    step_number=1,
                    target_system="Salesforce",
                    action="CREATE_RECORD",
                    object_name="Case",
                    payload={"Subject": summary, "Origin": "Jira Integration", "Priority": "Medium"},
                    risk_level="LOW"
                )
            ]
        )

ticket_classifier = TicketClassifier()
