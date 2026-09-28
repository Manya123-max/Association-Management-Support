import re
import logging
from typing import Dict, Any, List, Optional
from pydantic import BaseModel
from app.services.kb.golden_kb_service import golden_kb_service

logger = logging.getLogger("jira_step_extractor")
logger.setLevel(logging.INFO)

class ExtractedEntities(BaseModel):
    salesforce_ids: List[str] = []
    id_type_map: Dict[str, str] = {}
    custom_fields: List[str] = []
    urls: List[str] = []
    user_emails: List[str] = []

class ExtractedInstructionStep(BaseModel):
    step_number: int
    raw_instruction: str
    inferred_action: str
    target_object: str
    extracted_params: Dict[str, Any]
    is_policy_compliant: bool = True
    policy_warning: Optional[str] = None

class JiraStepExtractionResult(BaseModel):
    has_explicit_steps: bool
    entities: ExtractedEntities
    parsed_steps: List[ExtractedInstructionStep] = []

class JiraStepExtractor:
    """
    Jira Ticket Context & Step Extraction Pipeline:
    - Extracts Salesforce 15/18-char Object IDs (001, 003, 005, 500, a0X) & Field API names
    - Parses natural language resolution instructions provided in Jira comments/descriptions
    - Evaluates safety of user-suggested steps against Golden KB rules
    """

    # Salesforce ID Prefix Patterns
    SFDC_PREFIX_MAP = {
        "001": "Account",
        "003": "Contact",
        "005": "User",
        "006": "Opportunity",
        "500": "Case",
        "a0": "CustomObject"
    }

    def extract_entities(self, text: str) -> ExtractedEntities:
        """Extracts Salesforce IDs, Custom Field API Names, URLs, and Emails from text."""
        entities = ExtractedEntities()

        # 1. Match Salesforce 15 or 18-character IDs
        sfdc_id_matches = re.findall(r"\b([a-zA-Z0-9]{15}|[a-zA-Z0-9]{18})\b", text)
        for s_id in sfdc_id_matches:
            prefix = s_id[:3]
            obj_type = self.SFDC_PREFIX_MAP.get(prefix) or (self.SFDC_PREFIX_MAP.get(prefix[:2]) if prefix[:2] in self.SFDC_PREFIX_MAP else "UnknownObject")
            if obj_type != "UnknownObject":
                if s_id not in entities.salesforce_ids:
                    entities.salesforce_ids.append(s_id)
                    entities.id_type_map[s_id] = obj_type

        # 2. Match Custom Field API Names (__c)
        custom_fields = list(set(re.findall(r"\b([a-zA-Z0-9_]+__c)\b", text)))
        entities.custom_fields = custom_fields

        # 3. Match URLs
        urls = list(set(re.findall(r"https?://[^\s>]+", text)))
        entities.urls = urls

        # 4. Match Emails
        emails = list(set(re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b", text)))
        entities.user_emails = emails

        return entities

    def extract_steps_and_hints(self, ticket_payload: Dict[str, Any], project_id: str = "Project_Alpha") -> JiraStepExtractionResult:
        """
        Parses Jira description and comments for explicit resolution steps.
        """
        fields = ticket_payload.get("fields", {}) if "fields" in ticket_payload else ticket_payload
        summary = fields.get("summary", "") or ticket_payload.get("summary", "")
        description_raw = fields.get("description", "") or ticket_payload.get("description", "")
        
        description = description_raw if isinstance(description_raw, str) else json.dumps(description_raw) if isinstance(description_raw, dict) else ""
        combined_text = f"{summary}\n{description}"

        entities = self.extract_entities(combined_text)

        # Look for explicit numbered or bulleted steps
        step_lines = re.findall(r"(?:step\s*\d+|\d+[\.\)]|\-)\s*(.*?)(?=\n(?:step\s*\d+|\d+[\.\)]|\-)|$)", combined_text, re.IGNORECASE | re.DOTALL)
        
        parsed_steps = []
        if step_lines:
            for idx, raw_line in enumerate(step_lines, 1):
                clean_line = raw_line.strip()
                if not clean_line:
                    continue

                line_lower = clean_line.lower()
                action = "UNKNOWN_ACTION"
                target_obj = "Case"
                params = {}

                if "reset" in line_lower and "password" in line_lower:
                    action = "PATCH_RECORD"
                    target_obj = "User"
                    params = {"action": "reset_password", "email": entities.user_emails[0] if entities.user_emails else None}
                elif "assign" in line_lower and ("permission" in line_lower or "perm" in line_lower):
                    action = "ASSIGN_PERM_SET"
                    target_obj = "PermissionSetAssignment"
                    perm_match = re.search(r"permission set\s+['\"]?([a-zA-Z0-9_]+)['\"]?", clean_line, re.IGNORECASE)
                    perm_name = perm_match.group(1) if perm_match else "Sales_Manager"
                    params = {"permission_set": perm_name}
                elif "create" in line_lower or "add" in line_lower:
                    action = "CREATE_RECORD"
                    target_obj = "Account" if "account" in line_lower else ("Contact" if "contact" in line_lower else "Case")
                    params = {"details": clean_line}

                # Validate safety against Golden KB
                val_res = golden_kb_service.validate_action_against_policy(action, target_obj, params, project_id)
                
                parsed_steps.append(
                    ExtractedInstructionStep(
                        step_number=idx,
                        raw_instruction=clean_line,
                        inferred_action=action,
                        target_object=target_obj,
                        extracted_params=params,
                        is_policy_compliant=val_res.get("is_allowed", True),
                        policy_warning=val_res.get("violation_reason")
                    )
                )

        return JiraStepExtractionResult(
            has_explicit_steps=len(parsed_steps) > 0,
            entities=entities,
            parsed_steps=parsed_steps
        )

jira_step_extractor = JiraStepExtractor()
