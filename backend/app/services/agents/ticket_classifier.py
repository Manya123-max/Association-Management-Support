import re
import logging
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field
from app.services.project_context_service import project_context_service

logger = logging.getLogger("ticket_classifier")
logger.setLevel(logging.INFO)

def _any_word(text: str, words) -> bool:
    """Whole-word/phrase match (so 'repo' does not match 'report', 'fix' not 'prefix')."""
    return any(re.search(r"(?<![a-z0-9_])" + re.escape(w) + r"(?![a-z0-9_])", text) for w in words)


_PROBLEM = re.compile(
    r"\b(?:not able to|unable to|cannot|can not|can['’]?t|could ?n['’]?t|won['’]?t|"
    r"(?:is|are|does|do|did)(?: not|n['’]?t) (?:work|show|appear|load|open|save|see|display|visible|respond|available|let|allow)\w*|"
    r"not (?:visible|showing|appearing|working|loading|displayed)|"
    r"no longer|stopped working|disappeared|missing (?:tab|app|button|page|menu|layout)s?)\b"
)
_ASKS_FOR_CHANGE = re.compile(
    r"\b(?:create|add|update|change|modify|set|assign|grant|give|remove|delete|enable|disable|activate|deactivate|"
    r"reactivate|reset|unlock|import|load|ingest|implement|build|provision|enforce|rename|merge|transfer)\b"
)


def reports_a_problem(summary: str, description: str = "") -> bool:
    """
    The ticket says something fails, as opposed to asking for a change. The title decides; the
    description counts only when the title asks for nothing, because requests often explain what fails today.
    """
    title = (summary or "").lower()
    if _PROBLEM.search(title):
        return True
    return not _ASKS_FOR_CHANGE.search(title) and bool(_PROBLEM.search((description or "").lower()))


def asks_to_create(text: str, object_name: str) -> bool:
    """
    The ticket asks for a new record of this object ("create an Opportunity", "new account for Acme").
    An object that is merely mentioned is not a request to create one.
    """
    name = object_name[:-3] if object_name.lower().endswith("__c") else object_name
    label = r"[\s_]+".join(re.escape(w) for w in re.split(r"[\s_]+", name) if w)
    verb = r"(?:create|creating|creation of|add|insert|log|raise|open|register|set up|new)"
    return bool(re.search(
        rf"\b{verb}\b(?:\W+[\w-]+){{0,4}}?\W+{label}(?:__c|e?s)?\b|\b{label}(?:__c)? (?:record )?creation\b",
        text or "", re.IGNORECASE,
    ))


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

class BasisExplanation(BaseModel):
    security: str = ""
    technical_effort: str = ""
    governance_and_human_optimization: str = ""

class TicketClassificationResult(BaseModel):
    tier: str  # "L1" | "L2" | "L3"
    execution_mode: str  # "AUTONOMOUS_L1" | "WARNING_POPUP_L2" | "HUMAN_ESCALATE_L3"
    is_complex: bool
    complexity_reason: str
    confidence_score: float
    decision_explanation: Optional[str] = None
    basis_breakdown: Optional[BasisExplanation] = None
    target_objects: List[str]
    project_id: str
    security_eval: SecurityEvaluation
    agent_effort_eval: AgentEffortEvaluation
    proposed_plan: Optional[List[ResolutionStep]] = None
    cluster_id: Optional[int] = 1
    cluster_name: Optional[str] = "Cluster 1: Identity, Access & User Lifecycle"
    specialist_agent: Optional[str] = "IdentityAccessAgent"
    subtype: Optional[str] = "access_management"
    sub_cluster_name: Optional[str] = "1.0 Identity, Access & User Lifecycle"
    twin_ticket_id: Optional[str] = None
    sop_playbook_ref: Optional[str] = None
    recommended_tools: Optional[List[str]] = []
    in_situ_documents: Optional[List[Dict[str, Any]]] = []
    # No exact change could be read from the ticket: look for the cause in the org, propose nothing.
    needs_diagnosis: bool = False
    # The kind of change is known but its values are not: a planner must read them from the ticket.
    needs_plan: bool = False

class TicketClassifier:
    """
    3-Basis Ticket Classification Engine (L1, L2, L3):
    1. Salesforce Security Policies & Compliance Risk
    2. Agent Technical Effort & Step Complexity
    3. Human Effort Optimization (Less Manual Work / Interactive Approval Gate)
    """

    STANDARD_OBJECTS = ["Account", "Contact", "Lead", "Opportunity", "Case", "Task", "Order", "Product2", "User", "Asset"]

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
        for s_obj in self.STANDARD_OBJECTS:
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

    def _object_to_create(self, text: str, detected: List[str]) -> Optional[str]:
        """"Create a Contact linked to an Account" is about a Contact, though both are mentioned."""
        names = list(dict.fromkeys(detected + self.STANDARD_OBJECTS))
        asked = [(text.lower().find(n.lower()), n) for n in names if asks_to_create(text, n)]
        return min((a for a in asked if a[0] >= 0), default=(0, None))[1]

    def determine_cluster(self, combined_text: str, kb_matches: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Maps a ticket to one of the 7 Specialist Clusters using Golden KB twin matches and domain patterns.
        """
        CLUSTER_MAP = {
            1: ("Cluster 1: Identity, Access & User Lifecycle", "IdentityAccessAgent", "L1"),
            2: ("Cluster 2: Schema, Customization & CRM Configuration", "SchemaAdminAgent", "L2"),
            3: ("Cluster 3: Bulk Data Ingestion, Reconciliation & ETL", "DataLoaderAgent", "L2"),
            4: ("Cluster 4: Environment, Release, SSO & Certificate Operations", "InfraCertAgent", "L2"),
            5: ("Cluster 5: Enterprise Integration, Middleware & Real-Time Sync", "SfdcSyncAgent", "L2"),
            6: ("Cluster 6: Production Incidents, Defects & Diagnostic Break-Fix", "AppFeatureAgent", "L3"),
            7: ("Cluster 7: Reporting, Dashboards & BI Analytics", "ReportingAgent", "L1"),
        }

        text_lower = combined_text.lower()
        
        # 1. Domain Intent Classification
        c_id = None
        if any(w in text_lower for w in ["sync", "middleware", "integration", "handshake", "cdc", "outbound message"]):
            c_id = 5
        elif any(w in text_lower for w in ["report", "dashboard", "analytics", "bi extract"]):
            c_id = 7
        elif any(w in text_lower for w in ["cert", "certificate", "sso", "sandbox refresh", "release branch", "saml"]):
            c_id = 4
        elif any(w in text_lower for w in ["bulk", "excel", "spreadsheet", "csv", "data loader", "cycle plan", "import"]):
            c_id = 3
        elif any(w in text_lower for w in ["defect", "bug", "incident", "rca", "payment failed", "exception", "broken", "failing"]) or ("error" in text_lower and "field" not in text_lower):
            c_id = 6
        elif any(w in text_lower for w in ["github", "github.com/", "repo", "repository", "git repo", "codebase", "pull request"]) or (
            any(w in text_lower for w in ["lwc", "lightning web component", "apex"])
            and any(w in text_lower for w in [
                "github", "github.com/", "repo", "repository", "git repo",
                "code", "component", "feature", "endpoint", "implement",
                "develop", "service", "class", "trigger", "validation", "unit test"
            ])
        ):
            c_id = 6
        elif any(w in text_lower for w in [
            "create a new salesforce user", "create salesforce user", "create new user",
            "provision user", "new user", "deactivate", "reactivate",
            "password reset", "unlock user", "permission set", "perm set",
        ]):
            c_id = 1
        elif any(w in text_lower for w in ["field", "custom object", "ddl", "picklist", "validation rule", "layout"]):
            c_id = 2
        elif any(w in text_lower for w in ["user", "permission", "perm set", "password", "login", "access", "profile", "role"]):
            c_id = 1

        # 2. Cross-reference with Golden KB twin tickets & playbooks
        twin_ticket_id = None
        sop_ref = None
        rec_tools = []
        for m in kb_matches:
            meta = m.get("metadata", {})
            m_cid = meta.get("cluster_id")
            if c_id is None and m_cid in CLUSTER_MAP:
                c_id = m_cid
            if c_id and m_cid == c_id:
                if not twin_ticket_id and meta.get("ticket_id"):
                    twin_ticket_id = meta.get("ticket_id")
                if not sop_ref and m.get("source"):
                    sop_ref = m.get("source")
                if not rec_tools and meta.get("recommended_tools"):
                    tools_val = meta.get("recommended_tools")
                    rec_tools = [t.strip() for t in tools_val.split(",") if t.strip()] if isinstance(tools_val, str) else tools_val

        if c_id is None:
            c_id = 1

        # 3. Derive Granular Extensible Subtype without altering 7 canonical clusters
        subtype = "general_operational"
        sub_name = None
        specialist_agent = None
        if c_id == 1:
            if any(w in text_lower for w in ["password", "unlock", "pwd", "credential"]):
                subtype = "password_reset"
                sub_name = "1.1 Password Reset & Credential Management"
            elif any(w in text_lower for w in ["permission set", "perm set", "permission", "assign perm"]):
                subtype = "permission_set_assignment"
                sub_name = "1.2 Permission Set & Entitlement Management"
            elif any(w in text_lower for w in ["deactivate", "offboard", "disable user"]):
                subtype = "user_deactivation"
                sub_name = "1.3 User Offboarding & Deactivation"
            elif any(w in text_lower for w in ["reactivate", "enable user"]):
                subtype = "user_reactivation"
                sub_name = "1.4 User Reactivation"
            elif any(w in text_lower for w in ["license", "psl", "assign license"]):
                subtype = "license_assignment"
                sub_name = "1.5 User License Allocation"
            else:
                subtype = "user_provisioning"
                sub_name = "1.6 General User Lifecycle Management"
        elif c_id == 2:
            if any(w in text_lower for w in ["custom field", "add field", "field"]):
                subtype = "custom_field_ddl"
                sub_name = "2.1 Custom Field & Schema DDL"
            elif any(w in text_lower for w in ["custom object", "new object", "entity"]):
                subtype = "custom_object_ddl"
                sub_name = "2.2 Custom Object Architecture"
            elif any(w in text_lower for w in ["validation rule", "validation", "formula"]):
                subtype = "validation_rule"
                sub_name = "2.3 CRM Business Rules & Validation"
            else:
                subtype = "crm_configuration"
                sub_name = "2.4 General CRM Customization"
        elif c_id == 3:
            if any(w in text_lower for w in ["cycle", "target", "territory"]):
                subtype = "cycle_plan_ingestion"
                sub_name = "3.1 Cycle Plan Ingestion & Target Alignment"
            elif any(w in text_lower for w in ["excel", "spreadsheet", "csv"]):
                subtype = "spreadsheet_etl"
                sub_name = "3.2 Bulk Spreadsheet Reconciliation"
            else:
                subtype = "bulk_data_operation"
                sub_name = "3.3 Relational Data Loader"
        elif c_id == 4:
            if any(w in text_lower for w in ["sso", "saml", "okta", "federation"]):
                subtype = "sso_saml_configuration"
                sub_name = "4.1 Single Sign-On & Identity Federation"
            elif any(w in text_lower for w in ["cert", "certificate", "keys"]):
                subtype = "certificate_rotation"
                sub_name = "4.2 Security Certificate Rotation"
            else:
                subtype = "environment_and_release"
                sub_name = "4.3 Sandbox & Environment Operations"
        elif c_id == 5:
            if any(w in text_lower for w in ["middleware", "mule", "boomi", "tibco"]):
                subtype = "middleware_sync"
                sub_name = "5.1 Enterprise Middleware Synchronization"
            else:
                subtype = "realtime_sync"
                sub_name = "5.2 Change Data Capture & Sync Bus"
        elif c_id == 6:
            # Cluster 6 Extension:
            # - 6.1 Salesforce application diagnostics -> Existing AppFeatureAgent
            # - 6.2 Repository-based software bug fix -> CodeEngineeringAgent
            # - 6.3 Repository-based feature development -> CodeEngineeringAgent
            is_sfdc = _any_word(text_lower, [
                "apex", "apex class", "trigger", "flow", "soql", "visualforce", "lwc",
                "lightning web component", "salesforce", "sfdc", "apexlog"
            ])
            is_repo_explicit = _any_word(text_lower, [
                "repo", "repository", "github", "github.com/", "git repo", "codebase", "pull request"
            ]) or (
                bool(re.search(r"\b[a-zA-Z0-9_\-]+\.(py|js|ts|jsx|tsx|json|yml|yaml|java|go)\b", combined_text))
                and not is_sfdc
            )
            is_sfdc_code_engineering = _any_word(text_lower, ["lwc", "lightning web component", "apex"]) and _any_word(text_lower, [
                "github", "github.com/", "repo", "repository", "git repo",
                "feature", "implement", "develop", "unit test", "pull request", "source code"
            ])

            if (is_repo_explicit or is_sfdc_code_engineering) and _any_word(text_lower, ["feature", "implement", "add endpoint", "enhancement", "new capability", "new route", "develop", "grant", "access"]):
                subtype = "repo_feature_development"
                sub_name = "6.3 Repository-Based Feature Development"
                specialist_agent = "CodeEngineeringAgent"
            elif is_repo_explicit or is_sfdc_code_engineering or (not is_sfdc and _any_word(text_lower, ["bug", "fix", "defect", "broken", "patch", "traceback", "pytest", "jest", "crash"])):
                subtype = "repo_software_bug_fix"
                sub_name = "6.2 Repository-Based Software Bug Fix"
                specialist_agent = "CodeEngineeringAgent"
            else:
                if _any_word(text_lower, ["apex", "log", "trace", "nullpointer"]):
                    subtype = "apex_log_diagnostic"
                    sub_name = "6.1 Apex Runtime Diagnostics & Trace"
                else:
                    subtype = "salesforce_app_diagnostics"
                    sub_name = "6.1 Salesforce Application Diagnostics"
                specialist_agent = "AppFeatureAgent"
        elif c_id == 7:
            if any(w in text_lower for w in ["dashboard", "chart", "executive"]):
                subtype = "dashboard_configuration"
                sub_name = "7.1 Executive Dashboard Analytics"
            else:
                subtype = "analytics_reporting"
                sub_name = "7.2 BI Extract & Report Matrix"

        c_name, default_agent, tier = CLUSTER_MAP[c_id]
        assigned_agent = specialist_agent or default_agent
        return {
            "cluster_id": c_id,
            "cluster_name": c_name,
            "specialist_agent": assigned_agent,
            "default_tier": tier,
            "subtype": subtype,
            "sub_cluster_name": sub_name or f"{c_id}.0 {c_name}",
            "twin_ticket_id": twin_ticket_id,
            "sop_playbook_ref": sop_ref or f"Golden_KB/Cluster_Playbooks/SOP-CLUSTER-0{c_id}",
            "recommended_tools": rec_tools
        }

    async def classify(self, ticket: Dict[str, Any], project_id_hint: Optional[str] = None) -> TicketClassificationResult:
        """
        Public classification entry point:
        Executes 3-basis evaluation and enriches result with Golden KB cluster & specialist agent routing.
        """
        result = await self._classify_raw(ticket, project_id_hint)

        fields = ticket.get("fields", {}) if "fields" in ticket else ticket
        summary = fields.get("summary", "") or ticket.get("summary", "")
        description_raw = fields.get("description", "") or ticket.get("description", "")
        desc_str = ""
        if isinstance(description_raw, str):
            desc_str = description_raw
        elif isinstance(description_raw, (dict, list)):
            from app.services.jira_service import jira_service
            desc_str = jira_service.parse_adf_text(description_raw)
        else:
            desc_str = str(description_raw or "")
        combined_text = f"{summary}\n{desc_str}".strip()

        from app.services.kb.golden_kb_service import golden_kb_service
        kb_matches = golden_kb_service.query_knowledge_base_sync(combined_text, result.project_id, top_k=3)
        cluster_info = self.determine_cluster(combined_text, kb_matches)

        result.cluster_id = cluster_info["cluster_id"]
        result.cluster_name = cluster_info["cluster_name"]
        result.specialist_agent = cluster_info["specialist_agent"]
        result.subtype = cluster_info.get("subtype", "general_operational")
        result.sub_cluster_name = cluster_info.get("sub_cluster_name")
        result.twin_ticket_id = cluster_info["twin_ticket_id"]
        result.sop_playbook_ref = cluster_info["sop_playbook_ref"]
        result.recommended_tools = cluster_info["recommended_tools"]
        result.in_situ_documents = kb_matches

        if result.cluster_id == 6 and result.specialist_agent == "CodeEngineeringAgent" and result.tier != "L3":
            result.tier = "L3"
            result.execution_mode = "HUMAN_ESCALATE_L3"
            result.is_complex = True
            result.complexity_reason = (
                "Repository/Code Engineering task detected. Requires CodeEngineeringAgent analysis & human engineer review."
            )

        # Generate Reliable, Explainable 3-Basis Decision Rationale
        if not result.decision_explanation:
            sec_score = result.security_eval.security_risk_score
            step_count = result.agent_effort_eval.step_count
            tier = result.tier

            if tier == "L3":
                sec_desc = f"Critical Security/Compliance Risk ({sec_score}/10). Prohibited privilege escalation or unhandled code defect detected."
                eff_desc = f"High Technical Complexity ({result.agent_effort_eval.agent_effort_score}/10) requiring sandbox diagnostic isolation and manual root cause analysis."
                gov_desc = "Governance Boundary: Human escalation is mandatory under compliance rules. Autonomous agent mutations are strictly forbidden."
                expl = f"[Tier 3 Escalation] Escalated to Human Engineer because {result.complexity_reason} Security score: {sec_score}/10. Manual engineer sign-off required."
            elif tier == "L2":
                sec_desc = f"Controlled Risk ({sec_score}/10). Action modifies tenant schema metadata, reference data, or user entitlement boundaries."
                eff_desc = f"Multi-step / Relational Technical Effort ({result.agent_effort_eval.agent_effort_score}/10) with {step_count} execution step(s)."
                gov_desc = "Interactive Warning Pop-Up Gate required. Operator must review risk warnings and grant explicit execution permission."
                expl = f"[Tier 2 Approval Gate] Staged for Human Approval because {result.complexity_reason} Security score: {sec_score}/10 with {step_count} step(s). Requires operator confirmation in Resolution Workspace."
            else:
                sec_desc = f"Low Security Risk ({sec_score}/10). Single-record DML; no privilege elevation or schema mutations detected."
                eff_desc = f"Low Technical Effort ({result.agent_effort_eval.agent_effort_score}/10) with {step_count} atomic step(s)."
                gov_desc = "Zero-Human-Touch Autonomy permitted under safety guardrails with mandatory post-write readback verification."
                expl = f"[Tier 1 Autonomous] Approved for Autonomous Execution because {result.complexity_reason} Security score: {sec_score}/10. Meets low-risk criteria."

            result.basis_breakdown = BasisExplanation(
                security=sec_desc,
                technical_effort=eff_desc,
                governance_and_human_optimization=gov_desc
            )
            result.decision_explanation = expl

        return result

    @staticmethod
    def _needs_diagnosis(project_id: str, reason: str, target_objects: Optional[List[str]] = None) -> TicketClassificationResult:
        """No plan at all: a made-up step is worse than none, because someone may approve it."""
        return TicketClassificationResult(
            tier="L3",
            execution_mode="HUMAN_ESCALATE_L3",
            is_complex=True,
            complexity_reason=reason,
            confidence_score=0.5,
            decision_explanation=f"[Tier 3 Escalation] {reason} The agent reads the org's settings to look for the cause and changes nothing.",
            basis_breakdown=BasisExplanation(
                security="Read-only. Nothing is changed in Salesforce.",
                technical_effort="Needs an investigation before a fix can be named.",
                governance_and_human_optimization="A person makes the change, using the cause and steps the agent reports.",
            ),
            target_objects=target_objects or [],
            project_id=project_id,
            security_eval=SecurityEvaluation(
                security_risk_score=2, is_privilege_escalation=False, is_ddl_mutation=False),
            agent_effort_eval=AgentEffortEvaluation(
                agent_effort_score=5, step_count=0, requires_sandbox_dry_run=False, requires_log_diagnostics=False),
            proposed_plan=[],
            needs_diagnosis=True,
        )

    @staticmethod
    def _needs_plan(project_id: str, reason: str, target_objects: Optional[List[str]] = None) -> TicketClassificationResult:
        """The ticket asks for something these rules cannot spell out. The planner reads it; approval is always needed."""
        return TicketClassificationResult(
            tier="L2",
            execution_mode="WARNING_POPUP_L2",
            is_complex=True,
            complexity_reason=reason,
            confidence_score=0.5,
            target_objects=target_objects or [],
            project_id=project_id,
            security_eval=SecurityEvaluation(
                security_risk_score=5, is_privilege_escalation=False, is_ddl_mutation=False,
                security_warning_notes="The plan was worked out from the ticket's wording. Check it before approving."),
            agent_effort_eval=AgentEffortEvaluation(
                agent_effort_score=5, step_count=0, requires_sandbox_dry_run=False, requires_log_diagnostics=False),
            proposed_plan=[],
            needs_plan=True,
        )

    async def _classify_raw(self, ticket: Dict[str, Any], project_id_hint: Optional[str] = None) -> TicketClassificationResult:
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

        # Explicit check for Application Defects / Production Errors / Repo Tasks (Cluster 6 Break-Fix & Code Engineering)
        has_defect_error = any(k in text_lower for k in ["defect", "bug", "incident", "rca", "payment failed", "already exists error", "entity already exists", "trigger failure", "system.assert", "broken"]) or ("error" in text_lower and not any(k in text_lower for k in ["custom field", "add field", "password", "reset"]))
        has_repo_task = (
            any(k in text_lower for k in ["github", "github.com/", "repo", "repository", "git repo", "codebase", "pull request"])
            or (
                any(k in text_lower for k in ["lwc", "lightning web component", "apex"])
                and any(k in text_lower for k in ["github", "github.com/", "repo", "repository", "git repo", "code", "component", "feature", "endpoint", "implement", "develop", "service", "class", "trigger", "validation", "unit test"])
            )
        )
        if has_defect_error or has_repo_task:
            is_feature = any(k in text_lower for k in ["feature", "implement", "add endpoint", "develop"]) and not any(k in text_lower for k in ["bug", "defect", "broken", "fix"])
            reason = (
                "Repository Feature Development task detected. Requires CodeEngineeringAgent architectural plan & human engineer review."
                if is_feature else
                "Production Defect / Repository Bug detected. Requires diagnostic trace & human engineer review."
            )
            return TicketClassificationResult(
                tier="L3",
                execution_mode="HUMAN_ESCALATE_L3",
                is_complex=True,
                complexity_reason=reason,
                confidence_score=0.95,
                target_objects=["Repository"] if has_repo_task else ["Case", "ApexLog"],
                project_id=project_id,
                security_eval=SecurityEvaluation(
                    security_risk_score=7,
                    is_privilege_escalation=False,
                    is_ddl_mutation=False,
                    prohibited_actions_detected=[],
                    security_warning_notes="Diagnostic root cause analysis and code engineering plan required. Escalating to Human Engineer."
                ),
                agent_effort_eval=AgentEffortEvaluation(
                    agent_effort_score=8,
                    step_count=5,
                    requires_sandbox_dry_run=True,
                    requires_log_diagnostics=True
                ),
                proposed_plan=[]
            )

        # -------------------------------------------------------------
        # 2. EVALUATE MEDIUM SECURITY / MEDIUM EFFORT (L2 Warning Pop-Up Gate)
        # -------------------------------------------------------------
        # Check non-L1 categories: Financial Product Enablement, ISO Country Code, CLM/DocuSign, User Lifecycle
        has_financial_product = any(k in text_lower for k in ["employee saver", "saver enablement", "product enablement", "remove product from service", "personal premium demand"])
        has_iso_country = any(k in text_lower for k in ["iso country code", "country code update", "swift country"])
        has_clm_docusign = any(k in text_lower for k in ["docusign", "clm access", "contract lifecycle management"])
        has_user_lifecycle = any(k in text_lower for k in ["reactivate user", "reactivate", "provision user", "create user", "test users", "test user", "user role"])

        has_perm_set = any(k in text_lower for k in ["permission set", "perm set", "assign permission", "grant access"]) or has_clm_docusign or has_user_lifecycle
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
            needs_plan = False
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
                        req = access_extractor_service.parse_structured_template(combined_text)
                        if req:
                            if not perm_set and req.permission_sets_add:
                                valid_perms = [p for p in req.permission_sets_add if p.lower() not in ["following", "the following", "to", "for"]]
                                if valid_perms:
                                    perm_set = valid_perms[0]
                            if not user_email and req.user_email:
                                user_email = req.user_email
                    except Exception as ex_ext:
                        logger.warning(f"Fallback access extraction failed: {ex_ext}")

                if not perm_set or not user_email:
                    return self._needs_plan(
                        project_id, "The ticket is about a user's access but does not name both the user and the permission set.", ["User"])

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
                if not field_match:
                    return self._needs_plan(
                        project_id, "The ticket is about a custom field or object but does not give its API name.", [target_obj])
                field_name = field_match.group(1)
                needs_plan = True  # the object, type and label still have to be read from the ticket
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
                elif not has_sheet_attachment:
                    return self._needs_plan(project_id, "The ticket is about loading data but has no spreadsheet attached.")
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
                proposed_plan=proposed_steps,
                needs_plan=needs_plan
            )

        # -------------------------------------------------------------
        # 3. EVALUATE LOW SECURITY / LOW EFFORT (L1 Autonomous Execution)
        # -------------------------------------------------------------
        if reports_a_problem(summary, description) and "password" not in text_lower:
            return self._needs_diagnosis(
                project_id, "Something is not working for a user, and the ticket does not say which setting to change.")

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
        elif asks_to_create(combined_text, "Lead"):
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
                target_obj = self._object_to_create(combined_text, detected_objs) or detected_objs[0]
                # "Grant ... Edit Access" is a permissions request, NOT an update to an existing record.
                # Never let it fall through to PATCH/CREATE_RECORD; hand it to a human with a clear reason.
                if _any_word(text_lower, ["grant", "permission", "permissions", "field access", "edit access", "read access", "required access", "field level security", "fls"]):
                    return TicketClassificationResult(
                        tier="L3",
                        execution_mode="HUMAN_ESCALATE_L3",
                        is_complex=True,
                        complexity_reason=f"Access / field-permission request on {target_obj}; this is changed through Profile or Permission Set settings by an administrator, not by editing a record.",
                        confidence_score=0.8,
                        target_objects=[target_obj],
                        project_id=project_id,
                        security_eval=SecurityEvaluation(
                            security_risk_score=5,
                            is_privilege_escalation=False,
                            is_ddl_mutation=False,
                            prohibited_actions_detected=[],
                            security_warning_notes="Access change requires administrator review."
                        ),
                        agent_effort_eval=AgentEffortEvaluation(
                            agent_effort_score=3,
                            step_count=1,
                            requires_sandbox_dry_run=False,
                            requires_log_diagnostics=False
                        ),
                        proposed_plan=[]
                    )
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
                        return self._needs_plan(
                            project_id, f"The ticket asks to update a {target_obj} record but does not clearly name it.", [target_obj])

                    if not update_fields:
                        return self._needs_plan(
                            project_id, f"The ticket asks to update a {target_obj} record but does not give the new values.", [target_obj])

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
                            "update_fields": update_fields,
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
                elif not asks_to_create(combined_text, target_obj):
                    return self._needs_plan(
                        project_id, f"The ticket mentions {target_obj} but does not say exactly what to change.", [target_obj])
                else:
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
                        proposed_plan=[],
                        needs_plan=target_obj not in ["Account", "Contact"],
                    )

            return self._needs_plan(project_id, "The ticket does not name a change the agent recognises.")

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
    if reports_a_problem(summary, description):
        return False  # "unable to create a case" is not a request to create one
    combined = f"{summary or ''} {description or ''}".lower()
    case_keywords = [
        "create a case", "create case", "open a case", "open case",
        "new case", "salesforce case", "support case", "customer case",
        "case creation", "log a case", "file a case", "raise a case",
        "raise case", "submit a case", "submit case"
    ]
    return any(kw in combined for kw in case_keywords)
