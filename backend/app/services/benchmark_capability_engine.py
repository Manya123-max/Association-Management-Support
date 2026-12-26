"""
Benchmark Capability Assessment & Automation Opportunity Engine (Effort Benchmark 2.0)
Deterministically evaluates uploaded historical tickets against NexusOps's actual
specialist agents, MCP capability registry, Golden KB playbooks, and governance rules.
"""

import uuid
import logging
from typing import Dict, Any, List, Optional, Tuple

from app.models.effort_benchmark_models import (
    CapabilityCategory, CapabilityAssessment, CapabilityFactorScore,
    CapabilityAssessmentWeights, DEFAULT_CAPABILITY_WEIGHTS,
    AutomationOpportunity, OpportunityPriority, MeasurementSource
)
from app.services.capability_registry import capability_registry
from app.services.agents.ticket_classifier import ticket_classifier
from app.services.kb.golden_kb_service import golden_kb_service

logger = logging.getLogger("nexusops.benchmark_capability")

# Mapping from NexusOps subtypes to required MCP tools and verification tools
SUBTYPE_TOOL_REQUIREMENTS: Dict[str, Dict[str, Any]] = {
    "password_reset": {
        "required_tools": ["ops_reset_password"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-SEC-POL-101: Standard Password Reset Policy",
        "tier": "L1"
    },
    "permission_set_assignment": {
        "required_tools": ["ops_assign_permission_set"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-SEC-POL-202: Privilege Elevation Guardrails",
        "tier": "L2"
    },
    "user_deactivation": {
        "required_tools": ["ops_deactivate_user"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-SEC-POL-105: User Offboarding Policy",
        "tier": "L2"
    },
    "user_reactivation": {
        "required_tools": ["ops_provision_user"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-SEC-POL-106: User Reactivation Policy",
        "tier": "L2"
    },
    "user_provisioning": {
        "required_tools": ["ops_provision_user"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-SEC-POL-102: User Provisioning SOP",
        "tier": "L2"
    },
    "license_assignment": {
        "required_tools": ["ops_assign_permission_set"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-SEC-POL-203: License Allocation",
        "tier": "L2"
    },
    "custom_field_ddl": {
        "required_tools": ["salesforce_create_custom_field"],
        "verify_tools": ["salesforce_describe_object"],
        "playbook": "SFDC-ADMIN-POL-303: Schema DDL Naming Conventions",
        "tier": "L2"
    },
    "custom_object_ddl": {
        "required_tools": ["salesforce_create_custom_object"],
        "verify_tools": ["salesforce_describe_object"],
        "playbook": "SFDC-ADMIN-POL-303: Schema DDL Naming Conventions",
        "tier": "L2"
    },
    "validation_rule": {
        "required_tools": ["salesforce_describe_object"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-ADMIN-POL-310: Validation Rule Governance",
        "tier": "L2"
    },
    "crm_configuration": {
        "required_tools": ["salesforce_query_records", "salesforce_update_record"],
        "verify_tools": ["salesforce_query_records"],
        "playbook": "SFDC-ADMIN-POL-301: CRM Configuration SOP",
        "tier": "L2"
    }
}

# Patterns indicating non-Salesforce / physical / external core banking / human-only tasks
EXTERNAL_HUMAN_ONLY_KEYWORDS = [
    "hardware", "laptop", "desktop", "printer", "badge", "physical", "office access",
    "vpn token", "courier", "vendor contract", "legal", "procurement", "invoice",
    "core banking", "swift", "atm", "wire transfer", "cheque", "treasury", "card printing",
    "sqluat", "active directory", "okta", "sharepoint", "exchange mailbox"
]

PROHIBITED_POLICY_KEYWORDS = [
    "system administrator", "modify all data", "manage users", "bypass fls",
    "without sharing", "production deploy", "drop table", "delete all"
]


class BenchmarkCapabilityEngine:
    """
    Evaluates historical tickets against NexusOps's real agent, tool, playbook,
    and governance capabilities using configurable weights.
    """

    def __init__(self, weights: Optional[CapabilityAssessmentWeights] = None):
        self.weights = weights or DEFAULT_CAPABILITY_WEIGHTS

    def assess_ticket(self, ticket: Dict[str, Any]) -> CapabilityAssessment:
        """
        Deterministically evaluates a single historical ticket for AI capability coverage.
        """
        tid = str(ticket.get("ticket_id") or "UNKNOWN")
        title = str(ticket.get("title") or "").strip()
        desc = str(ticket.get("description") or "").strip()
        category = str(ticket.get("category") or "").strip()
        combined = f"{title} {desc} {category}".strip()
        text_lower = combined.lower()

        # Check data sufficiency first
        meaningful_words = [w for w in combined.split() if len(w) > 2]
        if len(meaningful_words) < 3 or title.lower().startswith("historical ticket hist-"):
            if len(meaningful_words) < 3:
                return CapabilityAssessment(
                    ticket_id=tid,
                    capability_category=CapabilityCategory.UNKNOWN,
                    capability_score=0.0,
                    confidence=0.25,
                    assessment_explanation="Insufficient ticket title/description data to determine intent or required capabilities.",
                    recognized_intent="unknown_insufficient_data",
                    cluster_id=0,
                    cluster_name="Unclassified / Insufficient Data",
                    subtype="unknown",
                    governance_tier="L3",
                    specialist_agent=None,
                    missing_capabilities=["data_insufficiency"],
                    required_human_involvement="Human triage required due to missing ticket context.",
                    factor_breakdown=[]
                )

        # 1. Domain cluster & subtype via existing TicketClassifier
        cluster_info = ticket_classifier.determine_cluster(combined, [])
        c_id = int(cluster_info.get("cluster_id") or 1)
        cluster_name = cluster_info.get("cluster_name") or "Cluster 1: Identity, Access & User Lifecycle"
        specialist_agent = cluster_info.get("specialist_agent")
        subtype = cluster_info.get("subtype") or "general_operational"
        gov_tier = cluster_info.get("default_tier") or "L2"

        # Check external / human-only domain
        is_external_human = any(kw in text_lower for kw in EXTERNAL_HUMAN_ONLY_KEYWORDS)
        security_restrictions = [kw for kw in PROHIBITED_POLICY_KEYWORDS if kw in text_lower]

        # Resolve tool requirements
        req_spec = SUBTYPE_TOOL_REQUIREMENTS.get(subtype)
        if req_spec:
            req_tools = req_spec["required_tools"]
            verify_tools = req_spec["verify_tools"]
            playbook_ref = req_spec["playbook"]
            gov_tier = req_spec["tier"]
        elif c_id == 3:  # Bulk Data
            req_tools = ["salesforce_bulk_upsert_records"]
            verify_tools = ["salesforce_query_records"]
            playbook_ref = "SFDC-DATA-POL-401: Bulk Data Ingestion SOP"
            gov_tier = "L2"
        elif c_id == 6:  # Production Defect / Apex Code Engineering
            req_tools = ["salesforce_query_records"]
            verify_tools = []
            playbook_ref = "SFDC-ENG-4C: Controlled Code Engineering Blueprint"
            gov_tier = "L3"
        elif c_id == 7:  # Reporting
            req_tools = ["salesforce_query_records"]
            verify_tools = ["salesforce_query_records"]
            playbook_ref = "SFDC-BI-POL-701: Reporting & Analytics"
            gov_tier = "L1"
        else:
            req_tools = []
            verify_tools = []
            playbook_ref = None

        if security_restrictions:
            gov_tier = "L3"

        available_tools = [t for t in req_tools if capability_registry.has_capability(t)]
        missing_tools = [t for t in req_tools if not capability_registry.has_capability(t)]
        available_verify = [t for t in verify_tools if capability_registry.has_capability(t)]

        # Check Golden KB playbook / pattern availability
        kb_hits = []
        try:
            kb_hits = golden_kb_service.query_knowledge_base_sync(combined[:300], project_id="DEFAULT", top_k=2)
        except Exception:
            kb_hits = []
        has_kb_playbook = bool(playbook_ref) or len(kb_hits) > 0

        # Score the 6 weighted factors
        w = self.weights
        factors: List[CapabilityFactorScore] = []
        missing_caps: List[str] = []
        prereqs: List[str] = []

        # Factor 1: Intent recognition
        intent_known = not is_external_human and (c_id in (1, 2, 3, 4, 5, 6, 7))
        f1_score = float(w.intent_recognition) if intent_known else (w.intent_recognition * 0.3)
        factors.append(CapabilityFactorScore(
            factor="intent_recognition",
            weight=w.intent_recognition,
            awarded=round(f1_score, 1),
            passed=intent_known,
            reason=f"Recognized subtype '{subtype}' in {cluster_name}." if intent_known else "Outside core Salesforce/Jira automation scope."
        ))
        if not intent_known:
            missing_caps.append("missing_domain_intent_support")

        # Factor 2: Specialist agent availability
        agent_avail = bool(specialist_agent) and not is_external_human
        f2_score = float(w.specialist_agent_availability) if agent_avail else 0.0
        factors.append(CapabilityFactorScore(
            factor="specialist_agent_availability",
            weight=w.specialist_agent_availability,
            awarded=round(f2_score, 1),
            passed=agent_avail,
            reason=f"Specialist agent '{specialist_agent}' available." if agent_avail else "No specialist agent supports this external/manual domain."
        ))
        if not agent_avail:
            missing_caps.append("missing_specialist_agent")

        # Factor 3: Tool / API availability
        if is_external_human:
            tool_ratio = 0.0
            missing_caps.append("missing_external_system_integration")
        elif req_tools:
            tool_ratio = len(available_tools) / len(req_tools)
            for mt in missing_tools:
                missing_caps.append(f"missing_tool:{mt}")
        else:
            tool_ratio = 0.35
            missing_caps.append("missing_specific_api_tool")
        f3_score = round(w.tool_api_availability * tool_ratio, 1)
        factors.append(CapabilityFactorScore(
            factor="tool_api_availability",
            weight=w.tool_api_availability,
            awarded=f3_score,
            passed=tool_ratio >= 0.8,
            reason=f"{len(available_tools)}/{len(req_tools)} required MCP tools registered." if req_tools else "No direct mutation tool mapped for this operation."
        ))

        # Factor 4: SOP / Playbook coverage
        f4_score = float(w.sop_playbook_coverage) if has_kb_playbook else round(w.sop_playbook_coverage * 0.25, 1)
        factors.append(CapabilityFactorScore(
            factor="sop_playbook_coverage",
            weight=w.sop_playbook_coverage,
            awarded=f4_score,
            passed=has_kb_playbook,
            reason=f"Covered by '{playbook_ref}'." if playbook_ref else ("Matched Golden KB pattern." if kb_hits else "No explicit SOP/playbook found.")
        ))
        if not has_kb_playbook:
            missing_caps.append("missing_playbook")

        # Factor 5: Execution capability (policy & tier gated)
        if is_external_human or security_restrictions:
            exec_ratio = 0.0
            if security_restrictions:
                missing_caps.append("security_policy_restriction")
        elif gov_tier == "L1" and tool_ratio == 1.0:
            exec_ratio = 1.0
        elif gov_tier == "L2" and tool_ratio >= 0.5:
            exec_ratio = 0.65
            prereqs.append("Explicit human L2 approval required before execution.")
        elif c_id == 6:  # L3 Engineering Diagnosis / Sandbox implementation
            exec_ratio = 0.50
            prereqs.append("L3 engineering plan approval and sandbox implementation authorization required.")
            missing_caps.append("autonomous_prod_deployment_restricted")
        else:
            exec_ratio = 0.35
            prereqs.append("Human review required.")
        f5_score = round(w.execution_capability * exec_ratio, 1)
        factors.append(CapabilityFactorScore(
            factor="execution_capability",
            weight=w.execution_capability,
            awarded=f5_score,
            passed=exec_ratio >= 0.8,
            reason=f"Governance tier {gov_tier} execution readiness ({int(exec_ratio * 100)}%)."
        ))

        # Factor 6: Verification capability
        has_verify = len(available_verify) > 0 and not is_external_human
        f6_score = float(w.verification_capability) if has_verify else (round(w.verification_capability * 0.4, 1) if c_id == 6 else 0.0)
        factors.append(CapabilityFactorScore(
            factor="verification_capability",
            weight=w.verification_capability,
            awarded=f6_score,
            passed=has_verify,
            reason=f"Verification tools available: {available_verify}." if has_verify else "Automated end-to-end verification tool unavailable."
        ))
        if not has_verify:
            missing_caps.append("missing_verification_tool")

        total_score = round(min(100.0, sum(f.awarded for f in factors)), 1)

        # Classify into C1 / C2 / C3 / C4
        if is_external_human or security_restrictions or total_score < 40.0:
            cap_cat = CapabilityCategory.HUMAN_DEPENDENT
            human_req = "Full human execution required (outside current NexusOps API scope or policy-restricted)."
            confidence = 0.85
        elif gov_tier == "L1" and total_score >= 80.0 and not missing_tools:
            cap_cat = CapabilityCategory.FULLY_AUTOMATABLE
            human_req = "None (eligible for autonomous L1 execution within policy)."
            confidence = 0.90
        else:
            cap_cat = CapabilityCategory.AI_ASSISTED
            human_req = (
                "Human approval gate required (L2)." if gov_tier == "L2"
                else "Human engineering review, plan approval, and deployment required (L3)."
            )
            confidence = 0.80

        explanation = (
            f"Scored {total_score}/100 ({cap_cat.value}) under {cluster_name} ({gov_tier}). "
            + ("Gaps: " + ", ".join(missing_caps) + "." if missing_caps else "All required tools, playbook, and verification capabilities are available.")
        )

        return CapabilityAssessment(
            ticket_id=tid,
            capability_category=cap_cat,
            capability_score=total_score,
            confidence=confidence,
            assessment_explanation=explanation,
            recognized_intent=subtype,
            cluster_id=c_id,
            cluster_name=cluster_name,
            subtype=subtype,
            governance_tier=gov_tier,
            specialist_agent=specialist_agent,
            available_tools=available_tools,
            available_playbook=playbook_ref,
            missing_capabilities=list(dict.fromkeys(missing_caps)),
            required_human_involvement=human_req,
            security_restrictions=security_restrictions,
            execution_prerequisites=prereqs,
            factor_breakdown=factors
        )

    def generate_opportunities(self, tickets: List[Dict[str, Any]]) -> List[AutomationOpportunity]:
        """
        Identifies projected future automation opportunities from tickets classified as
        AI_ASSISTED, HUMAN_DEPENDENT, or UNKNOWN.
        Never fabricates savings when historical human baseline effort is missing.
        """
        groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        for t in tickets:
            ca = t.get("capability_assessment") or {}
            cat = ca.get("capability_category")
            if cat == CapabilityCategory.FULLY_AUTOMATABLE.value:
                continue
            cluster = ca.get("cluster_name") or "Unclassified"
            subtype = ca.get("subtype") or "unknown"
            gaps = ca.get("missing_capabilities") or ["human_approval_gate"]
            primary_gap = gaps[0]
            key = (cluster, subtype, primary_gap)
            groups.setdefault(key, []).append(t)

        opportunities: List[AutomationOpportunity] = []
        for (cluster, subtype, gap), items in groups.items():
            vol = len(items)
            assisted_vol = sum(
                1 for x in items
                if (x.get("capability_assessment") or {}).get("capability_category") == CapabilityCategory.AI_ASSISTED.value
            )
            unsupported_vol = vol - assisted_vol

            # Collect actual human baseline hours where available
            valid_hrs = [
                x["human_effort"]["duration_hours"]
                for x in items
                if x.get("has_complete_dates") and x.get("human_effort", {}).get("duration_hours") is not None
            ]
            if valid_hrs:
                baseline_hrs = round(sum(valid_hrs), 2)
                # Conservative projected automation share: 70% for assisted gaps, 50% for unsupported gaps
                proj_factor = 0.70 if assisted_vol >= unsupported_vol else 0.50
                saving_hrs = round(baseline_hrs * proj_factor, 2)
                saving_label = f"~{saving_hrs}h projected ({int(proj_factor * 100)}% of {baseline_hrs}h baseline)"
                conf = round(min(0.85, 0.45 + 0.05 * min(len(valid_hrs), 8)), 2)
            else:
                baseline_hrs = None
                saving_hrs = None
                saving_label = "Insufficient data to estimate"
                conf = 0.25

            # Complexity & Priority heuristic
            if "security_policy" in gap or "external_system" in gap:
                complexity = "HIGH"
                risk = "HIGH"
            elif "missing_tool" in gap or "autonomous_prod" in gap:
                complexity = "MEDIUM"
                risk = "MEDIUM"
            else:
                complexity = "LOW"
                risk = "LOW"

            if baseline_hrs is None and vol < 3:
                prio = OpportunityPriority.NOT_YET_ASSESSABLE
                prio_reason = "Insufficient historical effort data and low sample volume."
            elif vol >= 5 and (saving_hrs is None or saving_hrs >= 20.0) and complexity != "HIGH":
                prio = OpportunityPriority.HIGH
                prio_reason = f"High ticket volume ({vol}) with actionable gap '{gap}' and {complexity.lower()} implementation complexity."
            elif vol >= 2 or (saving_hrs is not None and saving_hrs >= 10.0):
                prio = OpportunityPriority.MEDIUM
                prio_reason = f"Moderate volume ({vol} tickets) addressing gap '{gap}'."
            else:
                prio = OpportunityPriority.LOW
                prio_reason = f"Low volume ({vol} ticket) or high implementation risk/complexity."

            rec_map = {
                "missing_external_system_integration": f"Build MCP connector & read/write tools for external system in {subtype}.",
                "missing_specific_api_tool": f"Register dedicated MCP tool in CapabilityRegistry for '{subtype}'.",
                "missing_verification_tool": "Add post-execution verification query tool for end-to-end L1 closure.",
                "missing_playbook": "Author and index Golden KB SOP playbook for this subtype.",
                "security_policy_restriction": "Review governance policy; keep explicit human approval gate.",
                "data_insufficiency": "Enforce structured Jira intake fields so tickets have sufficient context.",
                "autonomous_prod_deployment_restricted": "Enable Phase 4D controlled PR & CI/CD verification pipeline."
            }
            rec = rec_map.get(gap, f"Address capability gap '{gap}' for {cluster} ({subtype}).")
            agent_name = (items[0].get("capability_assessment") or {}).get("specialist_agent") or "Unassigned"

            opportunities.append(AutomationOpportunity(
                opportunity_id=f"opp_{uuid.uuid4().hex[:8]}",
                cluster_name=cluster,
                subtype=subtype,
                specialist_agent=agent_name,
                capability_gap=gap,
                opportunity_category="Workflow Automation" if assisted_vol >= unsupported_vol else "New Capability Build",
                historical_ticket_volume=vol,
                assisted_ticket_volume=assisted_vol,
                unsupported_ticket_volume=unsupported_vol,
                human_effort_baseline_hours=baseline_hrs,
                potential_saving_hours=saving_hrs,
                potential_saving_label=saving_label,
                confidence=conf,
                implementation_complexity=complexity,
                risk=risk,
                priority=prio,
                priority_explanation=prio_reason,
                recommended_capability_improvement=rec,
                is_projected_estimate=True,
                provenance=MeasurementSource.ESTIMATED if saving_hrs is not None else MeasurementSource.UNKNOWN
            ))

        prio_order = {
            OpportunityPriority.HIGH: 0,
            OpportunityPriority.MEDIUM: 1,
            OpportunityPriority.LOW: 2,
            OpportunityPriority.NOT_YET_ASSESSABLE: 3
        }
        opportunities.sort(key=lambda o: (prio_order.get(o.priority, 9), -o.historical_ticket_volume))
        return opportunities


benchmark_capability_engine = BenchmarkCapabilityEngine()
