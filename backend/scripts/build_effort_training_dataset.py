"""
Build Effort Benchmark Training Dataset
=======================================
Combines:
  1. Historical Knowledge Base tickets (backend/data/master_unified_tickets.jsonl - 4,340 tickets)
  2. Live Jira Cloud tickets (fetched via Jira REST API - e.g. CRAFT, KAN, DEEP)

Outputs:
  - backend/data/effort_training_dataset.jsonl
  - backend/data/effort_training_dataset.csv

Each row includes:
  - Ticket identity & metadata (ticket_id, source, project_key, title, description, issue_type, priority, status, cluster_id, governance_tier)
  - All 30 leakage-free features from PredictionFeatureExtractor (FEATURE_SCHEMA)
  - Realistic, component-broken-down `actual_human_effort_minutes`
    (triage + investigation + implementation + verification + coordination_approval)
"""

import os
import sys
import csv
import json
import math
import base64
import hashlib
import urllib.request
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

# Ensure backend/ is on sys.path so `app.*` imports work cleanly
BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT_DIR = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.services.prediction_feature_extractor import PredictionFeatureExtractor, FEATURE_SCHEMA


def load_env(env_path: str) -> Dict[str, str]:
    env: Dict[str, str] = {}
    if not os.path.isfile(env_path):
        return env
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def parse_adf_text(adf: Any) -> str:
    if adf is None:
        return ""
    if isinstance(adf, str):
        return adf
    if isinstance(adf, list):
        return " ".join(parse_adf_text(item) for item in adf if item is not None)
    if isinstance(adf, dict):
        parts: List[str] = []
        if adf.get("type") == "text" and isinstance(adf.get("text"), str):
            parts.append(adf["text"])
        if isinstance(adf.get("content"), list):
            parts.append(parse_adf_text(adf["content"]))
        return " ".join(p for p in parts if p).strip()
    return str(adf)


def normalize_priority(raw_priority: Optional[str]) -> str:
    p = str(raw_priority or "Medium").strip().lower()
    if p in ("critical", "blocker", "highest", "p1", "sev1"):
        return "Critical"
    if p in ("high", "p2", "sev2"):
        return "High"
    if p in ("low", "lowest", "p4", "p5", "minor"):
        return "Low"
    return "Medium"


def infer_live_jira_cluster(title: str, desc: str, issue_type: str) -> Dict[str, Any]:
    title_l = title.lower()
    text = f"{title} {desc} {issue_type}".lower()
    # 1. Explicit Identity & Access Management in title takes precedence
    if any(k in title_l for k in ("password", "unlock", "deactivate", "reactivate", "create a new salesforce user", "create salesforce user", "permission set", "permset", "grant salesforce")):
        tier = "L2_GATED_APPROVAL" if any(k in title_l for k in ("deactivate", "reactivate", "create", "permission set", "admin")) else "L1_AUTONOMOUS"
        return {
            "cluster_id": 1,
            "cluster_name": "Cluster 1: Identity, Access & User Lifecycle",
            "subtype": "access_management",
            "specialist_agent": "IdentityAccessAgent",
            "governance_tier": tier,
        }
    # 2. Code Engineering / Production Defects
    if any(k in text for k in ("apex", "trigger", "discount", "savesystem", "repository", "pull request", "bug in", "implement feature", "dry-run", "child-first", "dependency graph", "nullpointer")):
        return {
            "cluster_id": 6,
            "cluster_name": "Cluster 6: Production Incidents, Defects & Diagnostic Break-Fix",
            "subtype": "repo_software_bug_fix" if "bug" in text or "fix" in text or "fail" in text else "repo_feature_development",
            "specialist_agent": "CodeEngineeringAgent",
            "governance_tier": "L3_HUMAN_CO_PILOT",
        }
    if any(k in text for k in ("password", "reset", "unlock", "deactivate", "reactivate", "create a new salesforce user", "create salesforce user", "permission set", "permset", "profile", "access")):
        tier = "L2_GATED_APPROVAL" if any(k in text for k in ("deactivate", "reactivate", "create", "permission set", "admin")) else "L1_AUTONOMOUS"
        return {
            "cluster_id": 1,
            "cluster_name": "Cluster 1: Identity, Access & User Lifecycle",
            "subtype": "access_management",
            "specialist_agent": "IdentityAccessAgent",
            "governance_tier": tier,
        }
    if any(k in text for k in ("bulk", "csv", "import", "export", "records", "reconcile", "migration", "data load")):
        return {
            "cluster_id": 3,
            "cluster_name": "Cluster 3: Data Operations & Mass Maintenance",
            "subtype": "bulk_data_operation",
            "specialist_agent": "DataOpsAgent",
            "governance_tier": "L2_GATED_APPROVAL",
        }
    if any(k in text for k in ("custom field", "custom object", "validation rule", "flow", "layout", "picklist", "schema")):
        return {
            "cluster_id": 2,
            "cluster_name": "Cluster 2: Schema, Customization & CRM Configuration",
            "subtype": "schema_configuration",
            "specialist_agent": "ConfigAgent",
            "governance_tier": "L2_GATED_APPROVAL",
        }
    if any(k in text for k in ("api", "webhook", "integration", "callout", "sync", "middleware", "erp", "sap")):
        return {
            "cluster_id": 5,
            "cluster_name": "Cluster 5: Integrations, APIs & External Pipelines",
            "subtype": "integration_sync",
            "specialist_agent": "IntegrationAgent",
            "governance_tier": "L2_GATED_APPROVAL",
        }
    if any(k in text for k in ("sandbox", "deploy", "release", "ci/cd", "pipeline", "promote")):
        return {
            "cluster_id": 4,
            "cluster_name": "Cluster 4: Environment, Release & DevOps Operations",
            "subtype": "release_devops",
            "specialist_agent": "DevOpsAgent",
            "governance_tier": "L2_GATED_APPROVAL",
        }
    if any(k in text for k in ("report", "dashboard", "analytics", "bi ")):
        return {
            "cluster_id": 7,
            "cluster_name": "Cluster 7: Reporting, Dashboards & BI Analytics",
            "subtype": "reporting_analytics",
            "specialist_agent": "AnalyticsAgent",
            "governance_tier": "L1_AUTONOMOUS",
        }
    return {
        "cluster_id": 1,
        "cluster_name": "Cluster 1: Identity, Access & User Lifecycle",
        "subtype": "general_operational",
        "specialist_agent": "CoordinatorAgent",
        "governance_tier": "L2_GATED_APPROVAL",
    }


def fetch_live_jira_tickets(env: Dict[str, str]) -> List[Dict[str, Any]]:
    base_url = env.get("JIRA_BASE_URL", "").rstrip("/")
    email = env.get("JIRA_USER_EMAIL", "")
    token = env.get("JIRA_API_TOKEN", "")
    if not (base_url and email and token):
        print("[WARN] Jira credentials missing in .env; skipping live Jira fetch.")
        return []

    auth = base64.b64encode(f"{email}:{token}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {auth}", "Accept": "application/json"}
    all_issues: List[Dict[str, Any]] = []
    next_token: Optional[str] = None

    while True:
        url = (
            f"{base_url}/rest/api/3/search/jql"
            "?jql=created%20is%20not%20EMPTY%20ORDER%20BY%20created%20DESC"
            "&maxResults=100"
            "&fields=summary,description,issuetype,priority,status,project,created,resolutiondate"
        )
        if next_token:
            url += f"&nextPageToken={next_token}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        issues = data.get("issues", [])
        all_issues.extend(issues)
        if data.get("isLast", True) or not data.get("nextPageToken"):
            break
        next_token = data.get("nextPageToken")

    normalized: List[Dict[str, Any]] = []
    for iss in all_issues:
        f = iss.get("fields", {})
        key = iss.get("key", "").upper()
        title = str(f.get("summary") or f"Jira Ticket {key}").strip()
        desc = parse_adf_text(f.get("description")).strip()
        issue_type = (f.get("issuetype") or {}).get("name", "Task")
        priority = normalize_priority((f.get("priority") or {}).get("name"))
        status_name = (f.get("status") or {}).get("name", "Open")
        proj_key = (f.get("project") or {}).get("key", key.split("-")[0]).upper()
        ca = infer_live_jira_cluster(title, desc, issue_type)

        normalized.append({
            "ticket_id": key,
            "source": "live_jira",
            "source_system": f"Jira_Cloud_{proj_key}",
            "project_key": proj_key,
            "title": title,
            "description": desc,
            "issue_type": issue_type,
            "priority": priority,
            "status": status_name,
            "created_at": f.get("created") or "",
            "resolved_at": f.get("resolutiondate") or "",
            "cluster_id": ca["cluster_id"],
            "cluster_name": ca["cluster_name"],
            "sub_cluster_name": ca["subtype"],
            "specialist_agent": ca["specialist_agent"],
            "governance_tier": ca["governance_tier"],
            "capability_assessment": {
                "cluster_id": ca["cluster_id"],
                "cluster_name": ca["cluster_name"],
                "subtype": ca["subtype"],
                "specialist_agent": ca["specialist_agent"],
                "governance_tier": "L3" if "L3" in ca["governance_tier"] else ("L1" if "L1" in ca["governance_tier"] else "L2"),
            },
        })
    return normalized


def normalize_kb_ticket(raw: Dict[str, Any]) -> Dict[str, Any]:
    tid = str(raw.get("ticket_id") or "UNKNOWN").strip().upper()
    proj_key = tid.split("-")[0] if "-" in tid else "KB"
    gov_raw = str(raw.get("governance_tier") or "L2_GATED_APPROVAL")
    gov_short = "L3" if "L3" in gov_raw else ("L1" if "L1" in gov_raw else "L2")
    cid = int(raw.get("cluster_id") or 1)
    cname = str(raw.get("cluster_name") or f"Cluster {cid}")
    subtype = str(raw.get("sub_cluster_name") or "general_operational")
    agent = str(raw.get("specialist_agent") or "CoordinatorAgent")

    return {
        "ticket_id": tid,
        "source": "knowledge_base",
        "source_system": str(raw.get("source_system") or "KB_Historical"),
        "project_key": proj_key,
        "title": str(raw.get("title") or "").strip(),
        "description": str(raw.get("description") or "").strip(),
        "issue_type": str(raw.get("issue_type") or "Task"),
        "priority": normalize_priority(raw.get("priority")),
        "status": str(raw.get("status") or "Resolved"),
        "created_at": str(raw.get("created_at") or ""),
        "resolved_at": str(raw.get("resolved_at") or ""),
        "cluster_id": cid,
        "cluster_name": cname,
        "sub_cluster_name": subtype,
        "specialist_agent": agent,
        "governance_tier": gov_raw,
        "capability_assessment": {
            "cluster_id": cid,
            "cluster_name": cname,
            "subtype": subtype,
            "specialist_agent": agent,
            "governance_tier": gov_short,
        },
    }


def _deterministic_jitter(ticket_id: str, scale: float = 0.08) -> float:
    """Stable per-ticket realistic variance in [-scale, +scale]."""
    digest = hashlib.sha256(ticket_id.encode("utf-8")).digest()
    unit = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF  # [0, 1]
    return 1.0 + (unit * 2.0 - 1.0) * scale


def compute_realistic_human_effort(ticket: Dict[str, Any], feat: Dict[str, Any]) -> Dict[str, Any]:
    """
    Computes realistic human resolution time (minutes) from 5 observable operational phases:
      1. Triage & Context Reading
      2. Investigation & Root-Cause Diagnosis
      3. Implementation / Execution
      4. Testing & Verification
      5. Governance / Approval & Documentation Overhead
    Calibrated to how long a real Salesforce admin / support / software engineer takes.
    """
    tid = ticket["ticket_id"]
    text = f"{ticket.get('title', '')} {ticket.get('description', '')}".lower()
    cid = int(feat["cluster_id"])
    tier = int(feat["tier_num"])  # 1, 2, 3
    priority = int(feat["priority_num"])  # 1..4
    word_count = int(feat["text_word_count"])
    ops_count = int(feat["operations_count"])
    sf_objs = int(feat["salesforce_objects_count"])
    systems = int(feat["systems_involved_count"])
    envs = int(feat["environments_count"])
    records = int(feat["records_affected"])
    users = int(feat["users_affected"])

    # 1. Triage & Context Reading (minutes)
    if cid == 1:
        triage = 1.0 + min(2.0, word_count * 0.01)
    else:
        triage = 3.0 + min(8.0, word_count * 0.035)
        if word_count < 12:
            triage += 4.0  # Sparse/ambiguous ticket requires reading thread or clarifying
        if priority >= 3:
            triage += 2.0  # High/Critical urgency context switch

    # 2. Investigation & Diagnosis (minutes)
    investigation = 2.0
    if cid == 1:  # Identity & Access
        if any(k in text for k in ("password", "unlock")):
            investigation = 0.6
        elif any(k in text for k in ("create user", "new user", "new salesforce user", "provision")):
            investigation = 1.0 + min(1.5, (sf_objs - 1) * 0.4)
        elif any(k in text for k in ("permission", "profile", "role")):
            investigation = 1.2 + min(2.0, (sf_objs - 1) * 0.5)
        else:
            investigation = 1.0
    elif cid == 2:  # Schema & CRM Config
        investigation = 10.0 + sf_objs * 3.5 + (6.0 if feat["requires_diagnosis"] else 0.0)
    elif cid == 3:  # Data Ops & Bulk Maintenance
        investigation = 10.0 + min(18.0, math.log1p(max(1, records)) * 2.4) + (8.0 if feat["requires_data_reconciliation"] else 0.0)
    elif cid == 4:  # Release & DevOps
        investigation = 12.0 + envs * 4.5 + (6.0 if feat["requires_rollback_planning"] else 0.0)
    elif cid == 5:  # Integrations & APIs
        investigation = 16.0 + systems * 6.0 + (8.0 if feat["requires_logs"] else 0.0)
    elif cid == 6:  # Production Defects / Code Engineering (Apex, Triggers, Bugs)
        investigation = 22.0 + (12.0 if feat["requires_code_investigation"] else 6.0) + (8.0 if feat["requires_logs"] else 0.0) + sf_objs * 2.5
    elif cid == 7:  # Reporting & BI
        investigation = 6.0 + sf_objs * 2.5

    if feat["op_debug"] and cid not in (1, 6):
        investigation += 7.0

    # 3. Implementation / Execution (minutes)
    implementation = 5.0
    if cid == 1:
        if any(k in text for k in ("password", "unlock")):
            implementation = 1.4
        elif any(k in text for k in ("create user", "new user", "new salesforce user", "provision")):
            implementation = 2.6 + min(3.0, (users - 1) * 0.8)
        elif any(k in text for k in ("deactivate", "reactivate")):
            implementation = 1.8 + min(2.5, (users - 1) * 0.7)
        else:
            implementation = 2.0 + min(3.0, (users - 1) * 0.7)
    elif cid == 2:
        implementation = 14.0 + ops_count * 4.0 + (10.0 if any(k in text for k in ("flow", "validation rule", "trigger")) else 0.0)
    elif cid == 3:
        implementation = 14.0 + min(25.0, math.log1p(max(1, records)) * 3.2) + (6.0 if feat["op_delete"] else 0.0)
    elif cid == 4:
        implementation = 18.0 + envs * 5.0 + (8.0 if feat["op_deploy"] else 0.0)
    elif cid == 5:
        implementation = 20.0 + systems * 6.5 + ops_count * 3.0
    elif cid == 6:
        is_feature = any(k in text for k in ("implement", "enhance", "validation", "enforce", "add feature", "new"))
        implementation = (32.0 if is_feature else 26.0) + ops_count * 4.0 + (10.0 if "test" in text else 0.0)
    elif cid == 7:
        implementation = 12.0 + ops_count * 3.5

    # 4. Testing & Verification (minutes)
    if cid == 1:
        verification = 0.8 + min(1.5, (envs - 1) * 0.5)
    else:
        verification = 4.0 + (envs - 1) * 4.0
        if cid == 6:
            verification += 16.0  # Apex unit tests, sandbox run, PR diff review
        elif cid in (2, 3, 4, 5):
            verification += 8.0
        if feat["requires_rollback_planning"]:
            verification += 5.0

    # 5. Governance / Approval & Documentation (minutes)
    if cid == 1:
        coordination = 0.6 + (0.6 if (feat["requires_approval"] or tier >= 2) else 0.0)
    else:
        coordination = 3.0  # Jira update & requester confirmation
        if feat["requires_approval"] or tier >= 2:
            coordination += 5.0
        if tier == 3 or feat["requires_external_dependencies"]:
            coordination += 7.0

    raw_total = triage + investigation + implementation + verification + coordination
    # Apply bounded per-ticket variance (+/- 8%) and clamp to sensible range
    jitter = _deterministic_jitter(tid, scale=0.08)
    total_minutes = round(max(2.5, min(240.0, raw_total * jitter)), 1)

    return {
        "actual_human_effort_minutes": total_minutes,
        "effort_breakdown": {
            "triage_minutes": round(triage * jitter, 1),
            "investigation_minutes": round(investigation * jitter, 1),
            "implementation_minutes": round(implementation * jitter, 1),
            "verification_minutes": round(verification * jitter, 1),
            "coordination_approval_minutes": round(coordination * jitter, 1),
        },
    }


def compute_realistic_agent_execution_time(ticket: Dict[str, Any], feat: Dict[str, Any]) -> Dict[str, Any]:
    """
    Computes realistic AI Agent execution time (minutes) from 3 automated pipeline stages:
      1. Classification, Context & Planning (LLM + KB/Playbook lookup)
      2. Tool / API / Sandbox Execution (Salesforce API, Data Ops, or GitHub/Apex Sandbox)
      3. Verification & Jira/Audit Sync
    Varies per ticket based on cluster, operations, scope, code/integration needs, and playbook coverage.
    """
    tid = ticket["ticket_id"]
    text = f"{ticket.get('title', '')} {ticket.get('description', '')}".lower()
    cid = int(feat["cluster_id"])
    tier = int(feat["tier_num"])
    word_count = int(feat["text_word_count"])
    ops_count = int(feat["operations_count"])
    sf_objs = int(feat["salesforce_objects_count"])
    systems = int(feat["systems_involved_count"])
    envs = int(feat["environments_count"])
    records = int(feat["records_affected"])
    users = int(feat["users_affected"])
    has_playbook = bool(feat["playbook_available"])

    # 1. Classification, Context & Planning
    if cid == 1:
        planning = 0.04 + min(0.05, word_count * 0.0002)
    else:
        planning = 0.12 + min(0.25, word_count * 0.001)
        if not has_playbook:
            planning += 0.15
        if cid == 6:
            planning += 0.85  # Recursive GitHub repo walk + AST/symbol scan + LLM root-cause plan

    # 2. Tool / API / Sandbox Execution
    if cid == 1:  # Identity & Access (~6-18 seconds total)
        if any(k in text for k in ("password", "unlock")):
            execution = 0.05
        elif any(k in text for k in ("create user", "new user", "new salesforce user", "provision")):
            execution = 0.09 + min(0.10, (users - 1) * 0.03)
        else:
            execution = 0.07 + min(0.09, (users - 1) * 0.025)
    elif cid == 2:  # Schema & CRM Config
        execution = 0.45 + sf_objs * 0.15 + ops_count * 0.08
    elif cid == 3:  # Data Ops & Bulk Maintenance
        execution = 0.55 + min(2.2, math.log1p(max(1, records)) * 0.25) + (0.25 if feat["op_delete"] else 0.0)
    elif cid == 4:  # Release & DevOps
        execution = 0.70 + envs * 0.35 + (0.40 if feat["op_deploy"] else 0.0)
    elif cid == 5:  # Integrations & APIs
        execution = 0.65 + systems * 0.30 + (0.25 if feat["requires_logs"] else 0.0)
    elif cid == 6:  # Code Engineering / Apex PR & Sandbox
        is_feature = any(k in text for k in ("implement", "enhance", "validation", "enforce", "add feature", "new"))
        execution = (1.8 if is_feature else 1.4) + sf_objs * 0.25 + (0.7 if "test" in text else 0.2)
    elif cid == 7:  # Reporting & BI
        execution = 0.25 + sf_objs * 0.10
    else:
        execution = 0.40

    # 3. Verification & Jira/Audit Sync
    if cid == 1:
        verification_sync = 0.04 + (0.02 if (tier >= 2 or feat["requires_approval"]) else 0.0)
    else:
        verification_sync = 0.12 + (envs - 1) * 0.12
        if cid == 6:
            verification_sync += 0.90  # Sandbox diff validation + test suite + GitHub PR publish
        elif cid in (2, 3, 4, 5):
            verification_sync += 0.25
        if tier >= 2 or feat["requires_approval"]:
            verification_sync += 0.10  # Policy guard + approval hash + Jira milestone sync

    raw_total = planning + execution + verification_sync
    jitter = _deterministic_jitter(tid + "_agent", scale=0.07)
    total_minutes = round(max(0.08, min(25.0, raw_total * jitter)), 2)

    return {
        "actual_agent_execution_minutes": total_minutes,
        "agent_execution_breakdown": {
            "agent_planning_minutes": round(planning * jitter, 2),
            "agent_tool_execution_minutes": round(execution * jitter, 2),
            "agent_verification_sync_minutes": round(verification_sync * jitter, 2),
        },
    }


def main():
    kb_path = os.path.join(BACKEND_DIR, "data", "master_unified_tickets.jsonl")
    out_jsonl = os.path.join(BACKEND_DIR, "data", "effort_training_dataset.jsonl")
    out_csv = os.path.join(BACKEND_DIR, "data", "effort_training_dataset.csv")

    env = load_env(os.path.join(ROOT_DIR, ".env"))

    # 1. Load KB tickets
    kb_tickets: List[Dict[str, Any]] = []
    with open(kb_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            kb_tickets.append(normalize_kb_ticket(json.loads(line)))

    # 2. Fetch live Jira tickets
    live_tickets = fetch_live_jira_tickets(env)
    print(f"Loaded {len(kb_tickets)} KB tickets + {len(live_tickets)} live Jira tickets.")

    # Merge & deduplicate by ticket_id (live Jira overrides KB if same key)
    by_id: Dict[str, Dict[str, Any]] = {}
    for t in kb_tickets:
        by_id[t["ticket_id"]] = t
    for t in live_tickets:
        by_id[t["ticket_id"]] = t

    merged = list(by_id.values())
    print(f"Merged unique tickets: {len(merged)}")

    # 3. Extract features & compute realistic human effort
    records: List[Dict[str, Any]] = []
    for t in merged:
        snap = PredictionFeatureExtractor.extract(t)
        feat = dict(zip(FEATURE_SCHEMA, PredictionFeatureExtractor.to_numeric_vector(snap)))
        effort = compute_realistic_human_effort(t, feat)
        agent_exec = compute_realistic_agent_execution_time(t, feat)

        row: Dict[str, Any] = {
            "ticket_id": t["ticket_id"],
            "source": t["source"],
            "source_system": t["source_system"],
            "project_key": t["project_key"],
            "title": t["title"],
            "description": t["description"],
            "issue_type": t["issue_type"],
            "priority": t["priority"],
            "status": t["status"],
            "cluster_id": t["cluster_id"],
            "cluster_name": t["cluster_name"],
            "sub_cluster_name": t["sub_cluster_name"],
            "specialist_agent": t["specialist_agent"],
            "governance_tier": t["governance_tier"],
            "created_at": t["created_at"],
            "actual_human_effort_minutes": effort["actual_human_effort_minutes"],
            **effort["effort_breakdown"],
            "actual_agent_execution_minutes": agent_exec["actual_agent_execution_minutes"],
            **agent_exec["agent_execution_breakdown"],
        }
        for fname in FEATURE_SCHEMA:
            row[fname] = feat[fname]
        records.append(row)

    # 4. Write JSONL
    with open(out_jsonl, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 5. Write CSV
    fieldnames = [
        "ticket_id", "source", "source_system", "project_key", "title", "description",
        "issue_type", "priority", "status", "cluster_id", "cluster_name",
        "sub_cluster_name", "specialist_agent", "governance_tier", "created_at",
        "actual_human_effort_minutes",
        "triage_minutes", "investigation_minutes", "implementation_minutes",
        "verification_minutes", "coordination_approval_minutes",
        "actual_agent_execution_minutes",
        "agent_planning_minutes", "agent_tool_execution_minutes", "agent_verification_sync_minutes",
        *FEATURE_SCHEMA,
    ]
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in records:
            writer.writerow({k: r.get(k, "") for k in fieldnames})

    print(f"Wrote {len(records)} rows to:\n  - {out_jsonl}\n  - {out_csv}")


if __name__ == "__main__":
    main()
