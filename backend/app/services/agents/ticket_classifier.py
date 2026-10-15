import re
import logging
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field
from app.services.project_context_service import project_context_service

logger = logging.getLogger("ticket_classifier")
logger.setLevel(logging.INFO)

class ResolutionStep(BaseModel):
    step_number: int
    target_system: str  # "Salesforce" | "Veeva" | "Jira"
    action: str         # "CREATE_RECORD", "TOOLING_DDL_FIELD", "BULK_INSERT", "PATCH_RECORD", "ASSIGN_PERM_SET"
    object_name: str    # e.g. "Case", "Account", "CustomField", "PermissionSetAssignment"
    payload: Dict[str, Any]
    risk_level: str     # "LOW", "MEDIUM", "HIGH"

class SecurityEvaluation(BaseModel):
    security_risk_score: int = Field(..., description="Score 1-10 evaluating privilege escalation & DDL blast radius")
    is_privilege_escalation: bool
    is_ddl_mutation: bool
    prohibited_actions_detected: List[str] = []
    security_warning_notes: Optional[str] = None

class AgentEffortEvaluation(BaseModel):
    agent_effort_score: int = Field(..., description="Score 1-10 evaluating step count and multi-object dependency depth")
    step_count: int
    requires_sandbox_dry_run: bool
    requires_log_diagnostics: bool

class TicketClassificationResult(BaseModel):
    tier: str  # "L1" | "L2" | "L3"
    execution_mode: str  # "AUTONOMOUS_L1" | "WARNING_POPUP_L2" | "HUMAN_ESCALATE_L3"
    is_complex: bool
    complexity_reason: str
    confidence_score: float
    target_objects: List[str]
    project_id: str
    security_eval: SecurityEvaluation
    agent_effort_eval: AgentEffortEvaluation
    proposed_plan: Optional[List[ResolutionStep]] = None

class TicketClassifier:
    """
    3-Basis Ticket Classification Engine (L1, L2, L3):
    1. Salesforce Security Policies & Compliance Risk
    2. Agent Technical Effort & Step Complexity
    3. Human Effort Optimization (Less Manual Work / Interactive Approval Gate)
    """

    def extract_target_salesforce_objects(self, combined_text: str, project_config: Dict[str, Any]) -> List[str]:
        """
        4-Layer Dynamic Target Salesforce Object Resolver:
        Layer 1: Explicit Object API Name Detection (*__c or standard SFDC objects)
        Layer 2: Natural Language Label & Business Keyword Mapping
        Layer 3: Project-Level Default Target Objects (from project_config.json)
        Layer 4: System Fallback ("Case")
        """
        text_lower = combined_text.lower()

        # Layer 1: Regex for explicit custom object API names (e.g. Cycle_Plan__c, Equipment_Order__c)
        custom_obj_matches = re.findall(r"\b([a-zA-Z0-9_]+__c)\b", combined_text, re.IGNORECASE)
        if custom_obj_matches:
            detected = list(dict.fromkeys(custom_obj_matches))
            logger.info(f"Target Object Extraction Layer 1 (Regex API Name): {detected}")
            return detected

        # Standard SFDC Object API names mentioned explicitly
        standard_objs = ["Account", "Contact", "Lead", "Opportunity", "Case", "Task", "Order", "Product2", "User", "Asset"]
        for s_obj in standard_objs:
            if re.search(rf"\b{s_obj}\b", combined_text, re.IGNORECASE):
                logger.info(f"Target Object Extraction Layer 1 (Standard Object): [{s_obj}]")
                return [s_obj]

        # Layer 2: Natural Language Label & Keyword Mapping
        keyword_mappings = [
            (["cycle plan", "cycle_plan", "target list", "territory plan"], ["Cycle_Plan__c", "Cycle_Plan_Target__c"]),
            (["equipment order", "equipment_order", "hardware order", "device order"], ["Equipment_Order__c"]),
            (["demo visit", "doctor visit", "cardiorelief", "physician visit"], ["Healthcare_Demo_Visit__c"]),
            (["product enablement", "employee saver", "saver enablement"], ["Product2"]),
            (["iso country", "country code"], ["ISO_Country_Code__c"]),
            (["permission set", "perm set", "grant access"], ["PermissionSetAssignment"]),
            (["custom field", "add field", "tooling api"], ["CustomField"]),
            (["account", "client", "organization"], ["Account"]),
            (["lead", "prospect", "inbound inquiry"], ["Lead"]),
            (["password", "reset user", "unlock account"], ["User"]),
        ]

        for keywords, objs in keyword_mappings:
            if any(k in text_lower for k in keywords):
                logger.info(f"Target Object Extraction Layer 2 (Keyword Mapping): {objs}")
                return objs

        # Layer 3: Project-Level Configuration Default Target Objects
        default_objs = project_config.get("default_target_objects")
        if default_objs and isinstance(default_objs, list):
            logger.info(f"Target Object Extraction Layer 3 (Project Config Defaults): {default_objs}")
            return default_objs

        # Layer 4: System Fallback (Do NOT assume Case)
        logger.info("Target Object Extraction: No target object detected via rules.")
        return []

    async def classify(self, ticket: Dict[str, Any], project_id_hint: Optional[str] = None) -> TicketClassificationResult:
        fields = ticket.get("fields", {}) if "fields" in ticket else ticket
        summary = fields.get("summary", "") or ticket.get("summary", "")
        description_raw = fields.get("description", "") or ticket.get("description", "")
        
        # Determine project context
        issue_key = (ticket.get("key") or ticket.get("id") or "").upper()
        project_id = project_context_service.resolve_project_id(project_id_hint or issue_key)
        project_config = project_context_service.get_project_config(project_id)
        sec_policies = project_config.get("security_policies", {})

        # Normalize text
        description = ""
        if isinstance(description_raw, str):
            description = description_raw
        elif isinstance(description_raw, (dict, list)):
            from app.services.jira_service import jira_service
            description = jira_service.parse_adf_text(description_raw)
        else:
            description = str(description_raw or "")
        
        combined_text = f"{summary}\n{description}".strip()
        text_lower = combined_text.lower()

        # Check for attachments (.csv, .xlsx)
        attachments = fields.get("attachment", []) if isinstance(fields, dict) else []
        has_sheet_attachment = any(
            att.get("filename", "").lower().endswith((".csv", ".xlsx", ".xls"))
            for att in attachments if isinstance(att, dict)
        )

        # Initialize default evaluation scores
        security_score = 2
        agent_effort_score = 2
        is_priv_esc = False
        is_ddl = False
        prohibited = []
        warning_notes = None

        # -------------------------------------------------------------
        # 1. EVALUATE HIGH SECURITY / HIGH EFFORT (L3 Escalation)
        # -------------------------------------------------------------
        apex_debug_keywords = ["apex code", "uncaught exception", "nullpointerexception", "trigger failure", "system.assert", "lwc error"]
        has_apex_error = any(k in text_lower for k in apex_debug_keywords)
        prohibited_terms = [p.lower() for p in sec_policies.get("prohibited_permissions_autonomous", ["modify all data", "system administrator"])]

        # Explicit check for Terms & Conditions Changes (Requires Legal/L3 Review)
        has_tc_change = any(k in text_lower for k in ["terms and condition", "terms & condition", "t&c change", "legal disclosure"])
        if has_tc_change:
            return TicketClassificationResult(
                tier="L3",
                execution_mode="HUMAN_ESCALATE_L3",
                is_complex=True,
                complexity_reason="Legal & Compliance Policy: Modifying Terms & Conditions requires legal review and human sign-off.",
                confidence_score=0.99,
                target_objects=["Contract", "TermsAndConditions"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=9,
                    is_privilege_escalation=False,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=["Terms_And_Conditions_Mutation"],
                    security_warning_notes="Legal/T&C contract change requires L3 human escalation."
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=8,
                    step_count=4,
                    requires_sandbox_dry_run=True,
                    requires_log_diagnostics=False
                ),
                proposed_plan=[]
            )

        detected_prohibited = [p for p in prohibited_terms if p in text_lower]
        if detected_prohibited or "modify all data" in text_lower:
            security_score = 9
            is_priv_esc = True
            prohibited = detected_prohibited or ["Modify All Data"]
            warning_notes = f"Prohibited admin privilege request detected: {prohibited}. Escalating to Human Engineer."
            
            return TicketClassificationResult(
                tier="L3",
                execution_mode="HUMAN_ESCALATE_L3",
                is_complex=True,
                complexity_reason="Critical Security Exception: Prohibited privilege escalation request requiring human engineering approval.",
                confidence_score=0.99,
                target_objects=["Profile", "PermissionSet"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=9,
                    is_privilege_escalation=True,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=prohibited,
                    security_warning_notes=warning_notes
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=8,
                    step_count=5,
                    requires_sandbox_dry_run=True,
                    requires_log_diagnostics=True
                ),
                proposed_plan=[]
            )

        if has_apex_error:
            return TicketClassificationResult(
                tier="L3",
                execution_mode="HUMAN_ESCALATE_L3",
                is_complex=True,
                complexity_reason="Custom Apex/LWC code exception detected. Requires diagnostic trace & human engineer review.",
                confidence_score=0.95,
                target_objects=["ApexClass", "ApexTrigger"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=7,
                    is_privilege_escalation=False,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=[],
                    security_warning_notes="Apex log diagnostic required."
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=9,
                    step_count=7,
                    requires_sandbox_dry_run=True,
                    requires_log_diagnostics=True
                ),
                proposed_plan=[]
            )

        # -------------------------------------------------------------
        # 2. EVALUATE MEDIUM SECURITY / MEDIUM EFFORT (L2 Warning Pop-Up Gate)
        # -------------------------------------------------------------
        # Check non-L1 categories: Financial Product Enablement, ISO Country Code, CLM/DocuSign
        has_financial_product = any(k in text_lower for k in ["employee saver", "saver enablement", "product enablement", "remove product from service", "personal premium demand"])
        has_iso_country = any(k in text_lower for k in ["iso country code", "country code update", "swift country"])
        has_clm_docusign = any(k in text_lower for k in ["docusign", "clm access", "contract lifecycle management"])

        has_perm_set = any(k in text_lower for k in ["permission set", "perm set", "assign permission", "grant access", "user role"]) or has_clm_docusign
        ddl_indicators = ["custom field", "custom object", "tooling api", "add field", "create field", "schema mutation", "metadata api"]
        has_ddl = any(term in text_lower for term in ddl_indicators)
        has_cycle_plan = any(k in text_lower for k in ["cycle plan", "cycle_plan", "excel sheet", "target record", "attached excel"])
        has_bulk = has_sheet_attachment or has_cycle_plan or any(k in text_lower for k in ["bulk insert", "bulk upload", "data loader", "batch import", "csv ingestion"])

        if has_perm_set or has_ddl or has_bulk or has_financial_product or has_iso_country:
            security_score = 7 if (has_financial_product or has_iso_country) else (6 if has_perm_set else 4)
            agent_effort_score = 5
            is_ddl = has_ddl
            is_priv_esc = has_perm_set or has_clm_docusign

            target_obj = "Product2" if has_financial_product else ("ReferenceData" if has_iso_country else ("CustomField" if has_ddl else ("Cycle_Plan__c, Cycle_Plan_Target__c" if has_cycle_plan else ("PermissionSet" if has_perm_set else "Account"))))
            
            warning_msg = (
                f"[COMPLIANCE WARNING] Product/Country Reference Data modification on project '{project_id}'."
                if (has_financial_product or has_iso_country)
                else (f"[SECURITY WARNING] Modifying schema/permission set on project '{project_id}'."
                      if has_perm_set or has_ddl else f"[BULK DATA INGESTION] Ingesting Cycle Plan Excel records into project '{project_id}'.")
            )

            proposed_steps = []
            if has_financial_product:
                proposed_steps = [
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="PATCH_RECORD",
                        object_name="Product2",
                        payload={"action": "update_product_enablement", "project_id": project_id},
                        risk_level="HIGH"
                    )
                ]
            elif has_iso_country:
                proposed_steps = [
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="PATCH_RECORD",
                        object_name="ISO_Country_Code__c",
                        payload={"action": "update_iso_reference", "project_id": project_id},
                        risk_level="HIGH"
                    )
                ]
            elif has_perm_set:
                # Extract username or email
                user_email = None
                email_match = re.search(r'([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)', combined_text)
                if email_match:
                    user_email = email_match.group(1).strip()
                else:
                    user_match = re.search(r'Username:\s*([^\s\n\r]+)', combined_text, re.IGNORECASE)
                    if user_match:
                        user_email = user_match.group(1).strip()

                # Extract permission set name
                perm_set = None
                ps_match1 = re.search(r'(?:requested permission set(?:\(s\))?|permission set(?:\(s\))?)\s*:\s*([A-Za-z0-9\-_ ]+?)\s*(?:–|—|-|\n|Notes|$)', combined_text, re.IGNORECASE)
                if ps_match1:
                    cand = ps_match1.group(1).strip()
                    if cand.lower() not in ["the following", "following", "none", "to", "for"]:
                        perm_set = cand

                if not perm_set:
                    ps_match2 = re.search(r'permission set:\s*([A-Za-z0-9\-_ ]+?)\s*(?:–|—|-|\n|$)', summary, re.IGNORECASE)
                    if ps_match2:
                        cand = ps_match2.group(1).strip()
                        if cand.lower() not in ["the following", "following", "none"]:
                            perm_set = cand

                if not perm_set or not user_email:
                    try:
                        from app.services.access_extractor_service import access_extractor_service
                        req = access_extractor_service.extract(ticket)
                        if req:
                            if not perm_set and req.permission_sets_add:
                                valid_perms = [p for p in req.permission_sets_add if p.lower() not in ["following", "the following", "to", "for"]]
                                if valid_perms:
                                    perm_set = valid_perms[0]
                            if not user_email and req.user_email:
                                user_email = req.user_email
                    except Exception as ex_ext:
                        logger.warning(f"Fallback access extraction failed: {ex_ext}")

                proposed_steps = [
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="ASSIGN_PERM_SET",
                        object_name="PermissionSetAssignment",
                        payload={
                            "permission_set": perm_set,
                            "permission_set_name": perm_set,
                            "username_or_email": user_email,
                            "email": user_email,
                            "project_id": project_id,
                            "issue_key": issue_key
                        },
                        risk_level="MEDIUM"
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

            elif has_ddl:
                field_match = re.search(r"([a-zA-Z0-9_]+__c)", combined_text)
                field_name = field_match.group(1) if field_match else "Custom_Field__c"
                proposed_steps = [
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="TOOLING_DDL_FIELD",
                        object_name=target_obj,
                        payload={"field_name": field_name, "project_id": project_id},
                        risk_level="HIGH"
                    ),
                    ResolutionStep(
                        step_number=2,
                        target_system="Salesforce",
                        action="VALIDATE_SCHEMA",
                        object_name=target_obj,
                        payload={"field_name": field_name},
                        risk_level="MEDIUM"
                    )
                ]
            elif has_cycle_plan or has_bulk:
                dyn_steps = self._build_spreadsheet_plan(issue_key, ticket)
                if dyn_steps:
                    proposed_steps = dyn_steps
                else:
                    proposed_steps = [
                        ResolutionStep(
                            step_number=1,
                            target_system="Salesforce",
                            action="PARSE_EXCEL_SHEET",
                            object_name="Cycle_Plan__c, Cycle_Plan_Target__c",
                            payload={"source": "Attached Excel Data"},
                            risk_level="MEDIUM"
                        ),
                        ResolutionStep(
                            step_number=2,
                            target_system="Salesforce",
                            action="CREATE_RECORD",
                            object_name="Cycle_Plan_Target__c",
                            payload={"mode": "batch_create"},
                            risk_level="LOW"
                        )
                    ]
            else:
                proposed_steps = [
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="BULK_INSERT",
                        object_name="Account",
                        payload={"source": "Jira Attachment", "mode": "batch_upsert"},
                        risk_level="HIGH"
                    )
                ]

            from app.services.policy import policy_engine
            ops_list = [
                s.model_dump() if hasattr(s, "model_dump") else s.dict()
                for s in proposed_steps
            ]
            policy_tier_info = policy_engine.determine_tier_from_operations(ops_list)

            target_objs_list = [o.strip() for o in target_obj.split(",") if o.strip()] if isinstance(target_obj, str) else [target_obj]

            return TicketClassificationResult(
                tier=policy_tier_info["tier"],
                execution_mode=policy_tier_info["execution_mode"],
                is_complex=policy_tier_info["is_complex"],
                complexity_reason=policy_tier_info["reason"],
                confidence_score=0.96,
                target_objects=target_objs_list,
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=security_score,
                    is_privilege_escalation=is_priv_esc,
                    is_ddl_mutation=is_ddl,
                    prohibited_actions_detected=[],
                    security_warning_notes=warning_msg
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=agent_effort_score,
                    step_count=len(proposed_steps),
                    requires_sandbox_dry_run=True,
                    requires_log_diagnostics=False
                ),
                proposed_plan=proposed_steps
            )

        # -------------------------------------------------------------
        # 3. EVALUATE LOW SECURITY / LOW EFFORT (L1 Autonomous Execution)
        # -------------------------------------------------------------
        # Password reset, lead capture, routine support case
        if "password" in text_lower or "reset" in text_lower or "unlock" in text_lower:
            return TicketClassificationResult(
                tier="L1",
                execution_mode="AUTONOMOUS_L1",
                is_complex=False,
                complexity_reason="Standard User Password Reset / Unlock. Low security risk (Score 2/10), 1-step autonomous execution.",
                confidence_score=0.98,
                target_objects=["User"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=2,
                    is_privilege_escalation=False,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=[],
                    security_warning_notes=None
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=2,
                    step_count=1,
                    requires_sandbox_dry_run=False,
                    requires_log_diagnostics=False
                ),
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="PATCH_RECORD",
                        object_name="User",
                        payload={"action": "reset_password", "project_id": project_id},
                        risk_level="LOW"
                    )
                ]
            )

        # Check explicit Case intent (Hard Rule R1)
        explicit_case = any(kw in text_lower for kw in ["create a case", "create case", "open a case", "open case", "new case", "salesforce case", "support case"])
        if explicit_case:
            return TicketClassificationResult(
                tier="L1",
                execution_mode="AUTONOMOUS_L1",
                is_complex=False,
                complexity_reason="Explicit Case Creation requested in ticket text.",
                confidence_score=0.95,
                target_objects=["Case"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=2,
                    is_privilege_escalation=False,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=[],
                    security_warning_notes=None
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=2,
                    step_count=1,
                    requires_sandbox_dry_run=False,
                    requires_log_diagnostics=False
                ),
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="CREATE_RECORD",
                        object_name="Case",
                        payload={"Subject": summary, "Origin": "Jira Webhook", "project_id": project_id},
                        risk_level="LOW"
                    )
                ]
            )
        elif "lead" in text_lower:
            return TicketClassificationResult(
                tier="L1",
                execution_mode="AUTONOMOUS_L1",
                is_complex=False,
                complexity_reason="Standard Inbound Lead Operation. Safe for autonomous execution.",
                confidence_score=0.95,
                target_objects=["Lead"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=2,
                    is_privilege_escalation=False,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=[],
                    security_warning_notes=None
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=2,
                    step_count=1,
                    requires_sandbox_dry_run=False,
                    requires_log_diagnostics=False
                ),
                proposed_plan=[
                    ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="CREATE_RECORD",
                        object_name="Lead",
                        payload={"LastName": summary, "Company": "Enterprise Inbound", "Origin": "Jira Webhook", "project_id": project_id},
                        risk_level="LOW"
                    )
                ]
            )
        else:
            # Check if target Salesforce objects are detected (e.g. Account, Contact, Opportunity, Custom Object)
            detected_objs = self.extract_target_salesforce_objects(combined_text, project_config)
            if detected_objs:
                target_obj = detected_objs[0]
                is_update = any(w in text_lower for w in ["update", "edit", "change", "modify", "patch"])
                if is_update:
                    update_fields = {}
                    field_candidates = [
                        "BillingStreet", "BillingCity", "BillingState", "BillingPostalCode",
                        "BillingCountry", "Phone", "Website", "Description", "Type",
                        "Industry", "AnnualRevenue", "Email", "FirstName", "LastName", "Title"
                    ]
                    for f_name in field_candidates:
                        m_f = re.search(rf"\b{f_name}\s*[:=]\s*([^\n\r]+)", description, re.IGNORECASE)
                        if m_f:
                            val = m_f.group(1).strip()
                            val = re.sub(r"\s+(?:Agent|Please|Note|The\s+agent).*$", "", val, flags=re.IGNORECASE).strip()
                            update_fields[f_name] = val

                    search_name = None
                    name_patterns = [
                        r'named\s+["\']([^"\'\r\n]+)["\']',
                        rf'{target_obj}\s+named\s+([A-Za-z0-9 &._-]+?)(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)',
                        r'\bnamed\s+([A-Za-z0-9 &._-]+?)(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)',
                        rf'\b{target_obj}\s*(?:Name)?\s*[:=]\s*["\']?([A-Za-z0-9 &._-]+?)["\']?(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)',
                        rf'(?:update|edit|patch|modify)\s+(?:the\s+)?{target_obj}\s+["\']([^"\'\r\n]+)["\']',
                        rf'(?:update|edit|patch|modify)\s+(?:the\s+)?{target_obj}\s+([A-Za-z0-9 &._-]+?)(?:\s+(?:with|to|in|at|using|and|having|set|where)\b|[\r\n,.;]|$)'
                    ]
                    bad_words = {"the", "an", "a", "record", "records", "object", "details", "fields", "information", "info", "data", "profile", "settings", "please", "update", "edit", "modify", "patch"}
                    for pat in name_patterns:
                        m_cand = re.search(pat, combined_text, re.IGNORECASE)
                        if m_cand:
                            cand_val = m_cand.group(1).strip()
                            words = [w.lower() for w in cand_val.split()]
                            if cand_val and len(words) <= 6 and not any(w in bad_words for w in words):
                                search_name = cand_val
                                break

                    if not search_name:
                        return TicketClassificationResult(
                            tier="L3",
                            execution_mode="HUMAN_ESCALATE_L3",
                            is_complex=True,
                            complexity_reason=f"Target {target_obj} record name could not be identified from ticket text. Escalated for human clarification.",
                            confidence_score=0.4,
                            target_objects=[target_obj],
                            project_id=project_id,
                            security_eval=SecurityEvaluation(
                                security_risk_score=3,
                                is_privilege_escalation=False,
                                is_ddl_mutation=False,
                                prohibited_actions_detected=[],
                                security_warning_notes="Missing target record identifier."
                            ),
                            agent_effort_eval=AgentEffortEvaluation(
                                agent_effort_score=3,
                                step_count=1,
                                requires_sandbox_dry_run=False,
                                requires_log_diagnostics=False
                            ),
                            proposed_plan=[]
                        )

                    proposed_step = ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="PATCH_RECORD",
                        object_name=target_obj,
                        payload={
                            "action": "update",
                            "object_name": target_obj,
                            "search_field": "Name",
                            "search_value": search_name,
                            "update_fields": update_fields or {"Description": f"Updated via Jira {issue_key}"},
                            "project_id": project_id
                        },
                        risk_level="MEDIUM"
                    )
                    return TicketClassificationResult(
                        tier="L2",
                        execution_mode="WARNING_POPUP_L2",
                        is_complex=True,
                        complexity_reason=f"Update operation on existing {target_obj} record.",
                        confidence_score=0.95,
                        target_objects=[target_obj],
                        project_id=project_id,
                        security_eval=SecurityEvaluation(
                            security_risk_score=5,
                            is_privilege_escalation=False,
                            is_ddl_mutation=False,
                            prohibited_actions_detected=[],
                            security_warning_notes=f"Updating existing {target_obj} record requires human review."
                        ),
                        agent_effort_eval=AgentEffortEvaluation(
                            agent_effort_score=4,
                            step_count=1,
                            requires_sandbox_dry_run=False,
                            requires_log_diagnostics=False
                        ),
                        proposed_plan=[proposed_step]
                    )
                else:
                    proposed_step = ResolutionStep(
                        step_number=1,
                        target_system="Salesforce",
                        action="CREATE_RECORD",
                        object_name=target_obj,
                        payload={
                            "Name": summary[:80],
                            "Description": description[:32000],
                            "project_id": project_id
                        },
                        risk_level="LOW"
                    )
                    return TicketClassificationResult(
                        tier="L1" if target_obj in ["Account", "Contact"] else "L2",
                        execution_mode="AUTONOMOUS_L1" if target_obj in ["Account", "Contact"] else "WARNING_POPUP_L2",
                        is_complex=target_obj not in ["Account", "Contact"],
                        complexity_reason=f"Standard {target_obj} Record Operation.",
                        confidence_score=0.90,
                        target_objects=[target_obj],
                        project_id=project_id,
                        security_eval=SecurityEvaluation(
                            security_risk_score=3,
                            is_privilege_escalation=False,
                            is_ddl_mutation=False,
                            prohibited_actions_detected=[],
                            security_warning_notes=None
                        ),
                        agent_effort_eval=AgentEffortEvaluation(
                            agent_effort_score=3,
                            step_count=1,
                            requires_sandbox_dry_run=False,
                            requires_log_diagnostics=False
                        ),
                        proposed_plan=[proposed_step]
                    )

            # Unrecognized intent fallback: Provide executable inspection step rather than empty plan
            fallback_step = ResolutionStep(
                step_number=1,
                target_system="Salesforce",
                action="VALIDATE_SCHEMA",
                object_name="Account",
                payload={"query": summary, "project_id": project_id},
                risk_level="LOW"
            )
            return TicketClassificationResult(
                tier="L2",
                execution_mode="WARNING_POPUP_L2",
                is_complex=True,
                complexity_reason="Unclassified ticket intent: Requires human review & validation.",
                confidence_score=0.5,
                target_objects=["Account"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=5,
                    is_privilege_escalation=False,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=[],
                    security_warning_notes="Unrecognized ticket intent requiring planner validation."
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=5,
                    step_count=1,
                    requires_sandbox_dry_run=False,
                    requires_log_diagnostics=False
                ),
                proposed_plan=[fallback_step]
            )

    def _build_spreadsheet_plan(self, issue_key: str, ticket: Dict[str, Any]) -> List[ResolutionStep]:
        import os
        try:
            from app.services.document_reader_service import document_reader_service
            from app.services.sheet_parser_service import sheet_parser_service
            from app.services.topological_data_planner import topological_data_planner

            raw_fields = ticket.get("fields", {}) if isinstance(ticket, dict) and "fields" in ticket else (ticket if isinstance(ticket, dict) else {})
            summary = raw_fields.get("summary", "")
            desc = raw_fields.get("description", "")
            combined = f"{summary} {desc}"

            raw_bytes = None
            filename = None

            local_docs = document_reader_service.find_attached_documents(issue_key, combined)
            table_doc = next((d for d in local_docs if d.get("filename", "").lower().endswith((".csv", ".xlsx", ".xls", ".tsv"))), None)
            if table_doc and os.path.exists(table_doc.get("filepath", "")):
                filename = table_doc["filename"]
                with open(table_doc["filepath"], "rb") as f:
                    raw_bytes = f.read()

            if raw_bytes and filename:
                parsed = sheet_parser_service.parse_sheet_bytes(raw_bytes, filename)
                sheet_data = parsed.get("sheet_data", {})
                if sheet_data:
                    stages = topological_data_planner.plan_execution_stages(sheet_data)
                    if stages:
                        steps = []
                        for idx, stg in enumerate(stages, 1):
                            steps.append(
                                ResolutionStep(
                                    step_number=idx,
                                    target_system="Salesforce",
                                    action="PARSE_EXCEL_SHEET" if idx == 1 else "BULK_INSERT",
                                    object_name=stg["object_name"],
                                    payload={
                                        "sheet_name": stg["sheet_name"],
                                        "record_count": stg["total_records"],
                                        "stage": stg["stage_number"],
                                        "filename": filename
                                    },
                                    risk_level="MEDIUM"
                                )
                            )
                        return steps
        except Exception as e:
            logger.warning(f"Dynamic spreadsheet plan creation note: {e}")
        return []

ticket_classifier = TicketClassifier()

def is_explicit_case_intent(summary: str, description: str = "") -> bool:
    """
    Hard Rule R1 & Anti-Hallucination Guard:
    Returns True ONLY if ticket explicitly asks to create a customer support Case.
    Prevents defaulting arbitrary tickets to Salesforce Case records.
    """
    combined = f"{summary or ''} {description or ''}".lower()
    case_keywords = [
        "create a case", "create case", "open a case", "open case",
        "new case", "salesforce case", "support case", "customer case",
        "case creation", "log a case", "file a case", "raise a case",
        "raise case", "submit a case", "submit case"
    ]
    return any(kw in combined for kw in case_keywords)
