"""
Deterministic, Leakage-Free Feature Extractor for Effort Benchmark 2.0 Predictive Engine.
Extracts structured metadata, scope, task characteristics, operational complexity,
and knowledge coverage features from historical tickets and CapabilityAssessments.
"""

import re
from typing import Dict, Any, List
from app.models.effort_benchmark_models import TicketFeatureSnapshot

OPERATION_KEYWORDS = {
    "create": ["create", "new ", "provision", "add ", "insert", "build", "setup"],
    "update": ["update", "modify", "change", "edit", "assign", "grant", "reactivate", "reset"],
    "delete": ["delete", "remove", "deactivate", "revoke", "drop", "purge"],
    "read": ["query", "fetch", "list", "view", "report", "export", "audit", "check"],
    "analyze": ["analyze", "analysis", "assess", "review", "evaluate"],
    "investigate": ["investigate", "triage", "root cause", "diagnose", "troubleshoot"],
    "debug": ["debug", "exception", "nullpointer", "error", "stack trace", "fail", "governor", "soql 101"],
    "reconcile": ["reconcile", "reconciliation", "mismatch", "sync", "variance"],
    "deploy": ["deploy", "release", "promote", "rollback", "ci/cd"],
    "configure": ["configure", "config", "setting", "validation rule", "workflow", "flow", "permission set"],
    "validate": ["validate", "verify", "test", "qa", "confirm"],
    "migrate": ["migrate", "migration", "bulk", "import", "upsert", "data load"],
}

FEATURE_SCHEMA: List[str] = [
    "cluster_id",
    "tier_num",
    "priority_num",
    "complexity_num",
    "security_risk_num",
    "users_affected",
    "records_affected",
    "salesforce_objects_count",
    "systems_involved_count",
    "environments_count",
    "operations_count",
    "op_create",
    "op_update",
    "op_delete",
    "op_debug",
    "op_reconcile",
    "op_deploy",
    "op_migrate",
    "requires_diagnosis",
    "requires_logs",
    "requires_code_investigation",
    "requires_integration_investigation",
    "requires_data_reconciliation",
    "requires_multi_step",
    "requires_approval",
    "requires_external_dependencies",
    "requires_rollback_planning",
    "playbook_available",
    "golden_kb_match_count",
    "text_word_count",
]


class PredictionFeatureExtractor:
    """Extracts leakage-free structured features for Human Effort and AI Execution-Time models."""

    @staticmethod
    def extract(ticket: Dict[str, Any]) -> TicketFeatureSnapshot:
        tid = str(ticket.get("ticket_id") or "UNKNOWN").strip().upper()
        title = str(ticket.get("title") or ticket.get("summary") or "").strip()
        desc = str(ticket.get("description") or "").strip()
        cat = str(ticket.get("category") or "").strip()
        combined = f"{title} {desc} {cat}".lower()
        words = re.findall(r"[a-z0-9_]+", combined)

        ca = ticket.get("capability_assessment") or {}
        cluster_id = int(ca.get("cluster_id") or 1)
        cluster_name = str(ca.get("cluster_name") or "Cluster 1: Identity, Access & User Lifecycle")
        subtype = str(ca.get("subtype") or "general_operational")
        specialist_agent = str(ca.get("specialist_agent") or "CoordinatorAgent")
        gov_tier = str(ca.get("governance_tier") or "L2").upper()

        priority_raw = str(ticket.get("priority") or "Medium").strip().capitalize()
        if priority_raw not in ("Low", "Medium", "High", "Critical"):
            priority_raw = "Medium"

        # Detect operations
        ops: List[str] = []
        for op_name, kws in OPERATION_KEYWORDS.items():
            if any(kw in combined for kw in kws):
                ops.append(op_name)
        if not ops:
            ops = ["read"]

        # Scope estimates derived strictly from ticket text (never resolution outcome)
        num_matches = [int(m) for m in re.findall(r"\b(\d+)\s+(?:users?|records?|accounts?|contacts?|cases?|leads?)\b", combined)]
        records_affected = max(num_matches) if num_matches else (200 if "bulk" in combined else 1)
        users_affected = 1
        user_m = re.search(r"\b(\d+)\s+users?\b", combined)
        if user_m:
            users_affected = max(1, int(user_m.group(1)))

        sf_objects = ["account", "contact", "case", "opportunity", "lead", "user", "custom field", "custom object"]
        sf_obj_count = max(1, sum(1 for o in sf_objects if o in combined))

        ext_systems = ["jira", "salesforce", "sap", "core banking", "swift", "atm", "active directory", "okta", "erp", "sharepoint"]
        systems_count = max(1, sum(1 for s in ext_systems if s in combined))

        envs = ["dev", "development", "sandbox", "uat", "staging", "prod", "production"]
        envs_count = max(1, sum(1 for e in envs if re.search(rf"\b{e}\b", combined)))

        req_code = any(k in combined for k in ["apex", "trigger", "class", "nullpointer", "soql", "stack trace", "governor", "batch"])
        req_logs = any(k in combined for k in ["log", "stack trace", "debug", "exception", "error"])
        req_diag = req_code or req_logs or "investigate" in ops or "debug" in ops
        req_integ = systems_count > 1 or any(k in combined for k in ["api", "webhook", "integration", "callout", "sync"])
        req_recon = "reconcile" in ops
        req_multi = len(ops) >= 2 or records_affected > 10 or req_code
        req_approval = gov_tier in ("L2", "L3") or "approval" in combined
        req_ext = any(k in combined for k in ["hardware", "laptop", "core banking", "swift", "atm", "active directory", "okta", "courier"])
        req_rollback = gov_tier == "L3" or "deploy" in ops or "ddl" in subtype

        # Complexity & risk
        complexity_score = (
            (2 if req_code else 0)
            + (2 if req_ext else 0)
            + (1 if req_integ else 0)
            + (1 if req_multi else 0)
            + (1 if priority_raw in ("High", "Critical") else 0)
        )
        complexity_level = "HIGH" if complexity_score >= 3 else ("MEDIUM" if complexity_score >= 1 else "LOW")
        security_risk = "HIGH" if (gov_tier == "L3" or ca.get("security_restrictions")) else ("MEDIUM" if gov_tier == "L2" else "LOW")

        playbook_avail = bool(ca.get("available_playbook"))
        kb_count = 1 if playbook_avail else 0

        # Feature completeness & quality flags
        flags: List[str] = []
        checks = [
            bool(title),
            len(words) >= 4,
            bool(ticket.get("priority")),
            bool(ticket.get("category")),
            bool(ca),
        ]
        if not title:
            flags.append("missing_title")
        if len(words) < 4:
            flags.append("sparse_description")
        if not ticket.get("priority"):
            flags.append("defaulted_priority")
        completeness = round(sum(1 for c in checks if c) / len(checks), 2)

        return TicketFeatureSnapshot(
            ticket_id=tid,
            cluster_id=cluster_id,
            cluster_name=cluster_name,
            subtype=subtype,
            specialist_agent=specialist_agent,
            governance_tier=gov_tier,
            priority=priority_raw,
            complexity_level=complexity_level,
            security_risk=security_risk,
            users_affected=users_affected,
            records_affected=records_affected,
            salesforce_objects_count=sf_obj_count,
            systems_involved_count=systems_count,
            environments_count=envs_count,
            operations=ops,
            requires_diagnosis=req_diag,
            requires_logs=req_logs,
            requires_code_investigation=req_code,
            requires_integration_investigation=req_integ,
            requires_data_reconciliation=req_recon,
            requires_multi_step=req_multi,
            requires_approval=req_approval,
            requires_external_dependencies=req_ext,
            requires_rollback_planning=req_rollback,
            playbook_available=playbook_avail,
            golden_kb_match_count=kb_count,
            text_word_count=len(words),
            feature_completeness=completeness,
            data_quality_flags=flags,
        )

    @staticmethod
    def to_numeric_vector(snap: TicketFeatureSnapshot) -> List[float]:
        tier_map = {"L1": 1.0, "L2": 2.0, "L3": 3.0}
        prio_map = {"Low": 1.0, "Medium": 2.0, "High": 3.0, "Critical": 4.0}
        lvl_map = {"LOW": 1.0, "MEDIUM": 2.0, "HIGH": 3.0}
        ops = set(snap.operations)
        return [
            float(snap.cluster_id),
            tier_map.get(snap.governance_tier, 2.0),
            prio_map.get(snap.priority, 2.0),
            lvl_map.get(snap.complexity_level, 2.0),
            lvl_map.get(snap.security_risk, 1.0),
            float(min(snap.users_affected, 1000)),
            float(min(snap.records_affected, 10000)),
            float(snap.salesforce_objects_count),
            float(snap.systems_involved_count),
            float(snap.environments_count),
            float(len(ops)),
            1.0 if "create" in ops else 0.0,
            1.0 if "update" in ops else 0.0,
            1.0 if "delete" in ops else 0.0,
            1.0 if "debug" in ops else 0.0,
            1.0 if "reconcile" in ops else 0.0,
            1.0 if "deploy" in ops else 0.0,
            1.0 if "migrate" in ops else 0.0,
            1.0 if snap.requires_diagnosis else 0.0,
            1.0 if snap.requires_logs else 0.0,
            1.0 if snap.requires_code_investigation else 0.0,
            1.0 if snap.requires_integration_investigation else 0.0,
            1.0 if snap.requires_data_reconciliation else 0.0,
            1.0 if snap.requires_multi_step else 0.0,
            1.0 if snap.requires_approval else 0.0,
            1.0 if snap.requires_external_dependencies else 0.0,
            1.0 if snap.requires_rollback_planning else 0.0,
            1.0 if snap.playbook_available else 0.0,
            float(snap.golden_kb_match_count),
            float(min(snap.text_word_count, 500)),
        ]
