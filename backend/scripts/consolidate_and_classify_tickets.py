"""
consolidate_and_classify_tickets.py
Consolidates all support tickets across the analyzed data folder into one unified dataset,
applies the 4-Dimensional Specialist Agent Clustering Framework, and exports:
  1. backend/data/master_unified_tickets.xlsx
  2. backend/data/master_unified_tickets.jsonl
  3. backend/data/master_unified_tickets.csv
"""

import os
import glob
import re
import json
import logging
from collections import Counter
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("consolidate_and_classify")

WORKSPACE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
ANALYZED_DIR = os.path.join(WORKSPACE_DIR, "analyzed data")
OUTPUT_DIR = os.path.join(WORKSPACE_DIR, "backend", "data")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# SObject and Entity Extraction Patterns
# ---------------------------------------------------------------------------
STANDARD_SOBJECTS = [
    "User", "Account", "Contact", "Lead", "Opportunity", "Case", "Task",
    "Order", "Product2", "Asset", "Campaign", "Contract", "Solution",
    "PermissionSetAssignment", "PermissionSet", "Profile", "UserRole",
    "Group", "GroupMember", "Report", "Dashboard", "Folder",
    "OpportunityLineItem", "Pricebook2", "PricebookEntry", "EmailTemplate"
]

def extract_target_entities(text: str) -> list:
    """Extract standard and custom SObjects from title and description."""
    found = []
    # Check custom objects
    custom_matches = re.findall(r"\b([A-Za-z0-9_]+__c)\b", text, re.IGNORECASE)
    for c in custom_matches:
        if c not in found:
            found.append(c)

    # Check standard objects
    text_lower = text.lower()
    for s in STANDARD_SOBJECTS:
        pattern = rf"\b{s.lower()}s?\b"
        if re.search(pattern, text_lower):
            if s not in found:
                found.append(s)

    # Contextual keywords
    if any(k in text_lower for k in ["permission set", "perm set", "access right", "user rights"]):
        if "PermissionSetAssignment" not in found:
            found.append("PermissionSetAssignment")
    if any(k in text_lower for k in ["password", "login", "unlock", "mfa", "sso", "authenticat"]):
        if "User" not in found:
            found.append("User")
    if any(k in text_lower for k in ["custom field", "picklist", "layout", "validation rule"]):
        if "CustomField" not in found:
            found.append("CustomField")
    if any(k in text_lower for k in ["report", "dashboard"]):
        if "Report" not in found:
            found.append("Report")
    if any(k in text_lower for k in ["sandbox", "stage", "preprod", "backfill", "deploy"]):
        if "SandboxInfo" not in found:
            found.append("SandboxInfo")

    return found if found else ["Case"]

# ---------------------------------------------------------------------------
# 4-Dimensional Classification & Similarity Clustering Engine
# ---------------------------------------------------------------------------
def classify_ticket(row: dict) -> dict:
    """
    Classifies a ticket into:
      1. Macro Cluster (1-7) & Sub-Cluster
      2. Specialist Agent Assignment
      3. Governance Tier (L1 / L2 / L3)
      4. Risk & Effort Scores + Tool Signatures
    """
    cat = str(row.get("legacy_category", "")).lower()
    title = str(row.get("title", "")).lower()
    desc = str(row.get("description", "")).lower()
    combined = f"{title} {desc} {cat}"

    # Default values
    cluster_id = 1
    cluster_name = "Cluster 1: Identity, Access & User Lifecycle"
    sub_cluster = "1.1 New User Setup & Account Provisioning"
    specialist_agent = "IdentityAccessAgent"
    governance_tier = "L1_AUTONOMOUS"
    security_score = 2
    effort_score = 2
    minutes_saved = 25
    tools = ["salesforce.query_user", "salesforce.create_user"]

    # ---------------------------------------------------------
    # Cluster 7: Reporting, Dashboards & BI Analytics
    # ---------------------------------------------------------
    if any(k in cat for k in ["report", "dashboard", "analytics", "compliance extracts"]):
        cluster_id = 7
        cluster_name = "Cluster 7: Reporting, Dashboards & BI Analytics"
        specialist_agent = "ReportingAgent"
        if any(k in combined for k in ["passkey", "export", "pipa", "download", "compliance", "last log date"]):
            sub_cluster = "7.3 Scheduled Compliance Extracts & Export Governance"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 6
            effort_score = 4
            minutes_saved = 45
            tools = ["salesforce.analytics_query_report", "salesforce.analytics_export_report", "salesforce.verify_compliance_audit"]
        elif any(k in combined for k in ["dashboard", "kpi"]):
            sub_cluster = "7.2 Dashboard Component & Filter Configuration"
            governance_tier = "L1_AUTONOMOUS"
            security_score = 2
            effort_score = 3
            minutes_saved = 35
            tools = ["salesforce.analytics_update_dashboard_component", "salesforce.analytics_query_dashboard"]
        else:
            sub_cluster = "7.1 Report Creation & Field Customization"
            governance_tier = "L1_AUTONOMOUS"
            security_score = 2
            effort_score = 3
            minutes_saved = 30
            tools = ["salesforce.analytics_add_field_to_report", "salesforce.analytics_execute_report"]

    # ---------------------------------------------------------
    # Cluster 6: Production Incidents, Defects & Diagnostic Break-Fix
    # ---------------------------------------------------------
    elif any(k in cat for k in [
        "defect", "incident", "stability", "monitoring", "health",
        "beneficiary", "account & deposit", "transaction processing",
        "card services", "bill payment", "alert"
    ]):
        cluster_id = 6
        cluster_name = "Cluster 6: Production Incidents, Defects & Diagnostic Break-Fix"
        specialist_agent = "AppFeatureAgent"
        if any(k in combined for k in ["fcc", "fcpt", "fee", "receipt", "beneficiary", "card", "debit", "balance", "transaction"]):
            sub_cluster = "6.1 Financial Transaction & Payment Processing Errors"
            governance_tier = "L3_HUMAN_CO_PILOT"
            security_score = 8
            effort_score = 8
            minutes_saved = 120
            tools = ["salesforce.query_transaction_logs", "jira.generate_rca_diagnostic_package"]
        elif any(k in combined for k in ["crash", "alignment", "navigation", "horizontal scroll"]):
            sub_cluster = "6.2 Mobile & Client Application Stability Defects"
            governance_tier = "L3_HUMAN_CO_PILOT"
            security_score = 5
            effort_score = 7
            minutes_saved = 90
            tools = ["jira.generate_rca_diagnostic_package", "code.analyze_ui_component"]
        elif any(k in combined for k in ["outage", "slow loading", "http monitor", "interruption"]):
            sub_cluster = "6.4 Platform Outage & Performance Degradation"
            governance_tier = "L3_HUMAN_CO_PILOT"
            security_score = 9
            effort_score = 8
            minutes_saved = 180
            tools = ["infra.query_trust_status", "jira.generate_rca_diagnostic_package"]
        else:
            sub_cluster = "6.3 Apex Exceptions & Runtime Logic Failures"
            governance_tier = "L3_HUMAN_CO_PILOT"
            security_score = 7
            effort_score = 8
            minutes_saved = 110
            tools = ["salesforce.query_apex_debug_logs", "salesforce.inspect_flow_interview_errors"]

    # ---------------------------------------------------------
    # Cluster 5: Integrations, APIs & External Pipelines
    # ---------------------------------------------------------
    elif any(k in cat for k in ["integration", "api", "fabric", "communication tools", "telecom"]):
        cluster_id = 5
        cluster_name = "Cluster 5: Integrations, APIs & External Pipelines"
        specialist_agent = "SfdcSyncAgent"
        if any(k in combined for k in ["msfab", "fabric", "service principal"]):
            sub_cluster = "5.1 Microsoft Fabric & Data Lake Pipelines"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 6
            effort_score = 5
            minutes_saved = 60
            tools = ["integrations.verify_service_principal", "salesforce.metadata_update_named_credential"]
        elif any(k in combined for k in ["outlook", "email sync", "inbox"]):
            sub_cluster = "5.2 Salesforce Inbox & Outlook Sync Configuration"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 4
            effort_score = 4
            minutes_saved = 40
            tools = ["salesforce.query_user_sync_status", "salesforce.update_inbox_mapping"]
        elif any(k in combined for k in ["soap", "certificate", "jwt", "docusign", "connected app"]):
            sub_cluster = "5.3 REST/SOAP API Endpoints & Connected App Credentials"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 7
            effort_score = 6
            minutes_saved = 75
            tools = ["salesforce.query_api_traffic_logs", "salesforce.rotate_connected_app_cert"]
        else:
            sub_cluster = "5.4 Middleware & Third-Party Connectors"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 5
            effort_score = 5
            minutes_saved = 50
            tools = ["integrations.test_webhook_endpoint", "salesforce.inspect_integration_logs"]

    # ---------------------------------------------------------
    # Cluster 4: Environment, Release & DevOps Operations
    # ---------------------------------------------------------
    elif any(k in cat for k in ["environment", "sandbox", "release", "deployments", "backfills", "branch"]):
        cluster_id = 4
        cluster_name = "Cluster 4: Environment, Release & DevOps Operations"
        specialist_agent = "InfraCertAgent"
        if any(k in combined for k in ["backfill"]):
            sub_cluster = "4.1 Git Branch Backfills & Sandbox Synchronization"
            governance_tier = "L1_AUTONOMOUS"
            security_score = 3
            effort_score = 3
            minutes_saved = 45
            tools = ["devops.git_backfill_branch", "devops.verify_sandbox_sync"]
        elif any(k in combined for k in ["deploy", "merge"]):
            sub_cluster = "4.2 Metadata Deployments & Release Cutover"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 7
            effort_score = 6
            minutes_saved = 90
            tools = ["salesforce.metadata_deploy_package", "devops.verify_deployment_readback"]
        elif any(k in combined for k in ["refresh", "sandbox", "sqluat"]):
            sub_cluster = "4.3 Sandbox Provisioning & Environment Refresh"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 6
            effort_score = 5
            minutes_saved = 80
            tools = ["salesforce.query_sandbox_status", "salesforce.initiate_sandbox_refresh"]
        else:
            sub_cluster = "4.4 Branch Protection & Release Governance"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 5
            effort_score = 4
            minutes_saved = 50
            tools = ["devops.set_branch_protection", "jira.update_release_version"]

    # ---------------------------------------------------------
    # Cluster 3: Data Operations & Mass Maintenance
    # ---------------------------------------------------------
    elif any(k in cat for k in [
        "data maintenance", "mass operations", "platform operations",
        "data migration", "cross-platform integrity"
    ]):
        cluster_id = 3
        cluster_name = "Cluster 3: Data Operations & Mass Maintenance"
        specialist_agent = "DataLoaderAgent"
        governance_tier = "L2_GATED_APPROVAL"
        security_score = 6
        effort_score = 7
        minutes_saved = 90
        tools = ["data_loader.build_dependency_dag", "data_loader.topological_sort", "salesforce.bulk_upsert"]

        if any(k in combined for k in ["deduplication", "merge", "duplicate"]):
            sub_cluster = "3.3 Data Deduplication & Record Merging"
            tools = ["salesforce.soql_query_batch", "salesforce.merge_records"]
        elif any(k in combined for k in ["delete", "purge", "remove"]):
            sub_cluster = "3.4 Data Purges & Cascade Deletions"
            security_score = 8
            tools = ["salesforce.bulk_delete", "salesforce.verify_cascade_safety"]
        elif any(k in combined for k in ["bulk account", "field update", "mass update"]):
            sub_cluster = "3.2 Mass Field Updates & Ownership Transfers"
            tools = ["salesforce.bulk_update", "salesforce.soql_query_batch"]
        else:
            sub_cluster = "3.1 Relational Multi-Object Bulk Data Loads"

    # ---------------------------------------------------------
    # Cluster 2: Schema, Customization & CRM Configuration
    # ---------------------------------------------------------
    elif any(k in cat for k in [
        "feature enhancements", "product configuration", "sales & opportunity",
        "campaigns, marketing", "salesforce & backend admin"
    ]):
        cluster_id = 2
        cluster_name = "Cluster 2: Schema, Customization & CRM Configuration"
        specialist_agent = "SchemaAdminAgent"
        governance_tier = "L2_GATED_APPROVAL"
        security_score = 5
        effort_score = 5
        minutes_saved = 60
        tools = ["salesforce.tooling_create_custom_field", "salesforce.tooling_update_picklist"]

        if any(k in combined for k in ["custom field", "picklist", "enablement"]):
            sub_cluster = "2.1 Custom Fields & Picklist Customizations"
        elif any(k in combined for k in ["layout", "page", "related list"]):
            sub_cluster = "2.2 Page Layouts & Lightning FlexiPages"
            tools = ["salesforce.metadata_deploy_layout", "salesforce.query_layout_metadata"]
        elif any(k in combined for k in ["validation rule", "formula"]):
            sub_cluster = "2.3 Validation Rules & Formula Updates"
            tools = ["salesforce.metadata_deploy_validation_rule", "salesforce.test_validation_rule"]
        elif any(k in combined for k in ["omni", "routing", "auto-response", "auto-solve", "survey"]):
            sub_cluster = "2.4 Omni-Channel Routing & Workflow Automations"
            tools = ["salesforce.update_omni_queue_priority", "salesforce.metadata_deploy_flow"]
        else:
            sub_cluster = "2.5 Communication Templates & Feature Toggles"
            tools = ["salesforce.update_email_template", "salesforce.toggle_feature_flag"]

    # ---------------------------------------------------------
    # Cluster 1: Identity, Access & User Lifecycle
    # ---------------------------------------------------------
    else:
        cluster_id = 1
        cluster_name = "Cluster 1: Identity, Access & User Lifecycle"
        specialist_agent = "IdentityAccessAgent"

        if any(k in combined for k in ["password", "login", "unlock", "mfa", "sso", "passkey", "credential", "biometric"]):
            sub_cluster = "1.3 Credentials, Passwords, MFA & SSO Resets"
            governance_tier = "L1_AUTONOMOUS"
            security_score = 2
            effort_score = 1
            minutes_saved = 20
            tools = ["salesforce.query_user", "salesforce.reset_password"]
        elif any(k in combined for k in ["deactivat", "offboard", "remove user rights", "terminate account"]):
            sub_cluster = "1.4 User Deactivation & Offboarding"
            governance_tier = "L2_GATED_APPROVAL"
            security_score = 6
            effort_score = 4
            minutes_saved = 40
            tools = ["salesforce.deactivate_user", "salesforce.reassign_open_records"]
        elif any(k in combined for k in ["permission set", "profile", "role", "queue", "user rights", "license", "gain"]):
            sub_cluster = "1.2 Permission Sets, Profiles & Roles Management"
            if any(k in combined for k in ["admin", "all data", "elevated", "finance"]):
                governance_tier = "L2_GATED_APPROVAL"
                security_score = 7
                effort_score = 4
                minutes_saved = 45
            else:
                governance_tier = "L1_AUTONOMOUS"
                security_score = 3
                effort_score = 2
                minutes_saved = 30
            tools = ["salesforce.assign_permission_set", "salesforce.update_user_profile"]
        elif any(k in combined for k in ["license", "reallocate", "pool"]):
            sub_cluster = "1.5 License Allocation & Tier Management"
            governance_tier = "L1_AUTONOMOUS"
            security_score = 3
            effort_score = 2
            minutes_saved = 25
            tools = ["salesforce.assign_permission_set_license", "salesforce.query_license_usage"]
        else:
            sub_cluster = "1.1 New User Setup & Account Provisioning"
            governance_tier = "L1_AUTONOMOUS"
            security_score = 3
            effort_score = 2
            minutes_saved = 35
            tools = ["salesforce.query_user", "salesforce.create_user", "salesforce.assign_permission_set"]

    return {
        "cluster_id": cluster_id,
        "cluster_name": cluster_name,
        "sub_cluster_name": sub_cluster,
        "specialist_agent": specialist_agent,
        "governance_tier": governance_tier,
        "security_risk_score": security_score,
        "agent_effort_score": effort_score,
        "estimated_minutes_saved": minutes_saved,
        "recommended_tools": tools
    }

# ---------------------------------------------------------------------------
# Ingestion & Harmonization Pipeline
# ---------------------------------------------------------------------------
def run_unification_and_clustering():
    logger.info("Starting Ticket Data Harmonization & Specialist Agent Clustering...")
    excel_files = sorted(glob.glob(os.path.join(ANALYZED_DIR, "*Cleaned_Classified.xlsx")))
    if not excel_files:
        raise FileNotFoundError(f"No *Cleaned_Classified.xlsx files found in {ANALYZED_DIR}")

    raw_records = []
    logger.info(f"Discovered {len(excel_files)} source Excel workbooks in analyzed data/")

    for fpath in excel_files:
        fname = os.path.basename(fpath)
        xls = pd.ExcelFile(fpath)
        for sname in xls.sheet_names:
            df = pd.read_excel(fpath, sheet_name=sname)
            logger.info(f"Reading {fname} [{sname}]: {len(df)} rows")

            # Identify key columns
            id_col = "Issue key" if "Issue key" in df.columns else ("Issue Key" if "Issue Key" in df.columns else "Request ID")
            title_col = "Summary" if "Summary" in df.columns else "Title"
            desc_col = "Description" if "Description" in df.columns else "Category Description"
            cat_col = "Task Category"
            itype_col = "Issue Type" if "Issue Type" in df.columns else "Alert"
            prio_col = "Priority" if "Priority" in df.columns else None
            status_col = "Status" if "Status" in df.columns else None
            created_col = "Created" if "Created" in df.columns else ("Request Time" if "Request Time" in df.columns else None)
            resolved_col = "Resolved" if "Resolved" in df.columns else ("Due Date/Time" if "Due Date/Time" in df.columns else None)

            # System origin tag
            if "wiley" in fname.lower():
                sys_origin = "Wiley_Salesforce_CRM" if "CRM" in sname else "Wiley_JSM_ITSM"
            elif "clarien" in fname.lower():
                sys_origin = "Clarien_Core_Banking" if "Jira" in sname else "Clarien_Cherwell_ITSM"
            elif "absa" in fname.lower():
                sys_origin = "ABSA_Core_Banking" if "Jira" in sname else "ABSA_Cherwell_ITSM"
            else:
                sys_origin = "Cherwell_ITSM_Desk"

            for _, row in df.iterrows():
                tid = str(row.get(id_col, "")).strip()
                title = str(row.get(title_col, "")).strip()
                desc = str(row.get(desc_col, "")).strip() if pd.notna(row.get(desc_col)) else ""
                cat = str(row.get(cat_col, "")).strip() if pd.notna(row.get(cat_col)) else ""
                itype = str(row.get(itype_col, "Task")).strip() if pd.notna(row.get(itype_col)) else "Task"
                prio = str(row.get(prio_col, "Medium")).strip() if prio_col and pd.notna(row.get(prio_col)) else "Medium"
                status = str(row.get(status_col, "Closed")).strip() if status_col and pd.notna(row.get(status_col)) else "Closed"
                created = str(row.get(created_col, "")).strip() if created_col and pd.notna(row.get(created_col)) else ""
                resolved = str(row.get(resolved_col, "")).strip() if resolved_col and pd.notna(row.get(resolved_col)) else ""

                raw_records.append({
                    "source_file": fname,
                    "source_sheet": sname,
                    "source_system": sys_origin,
                    "ticket_id": tid,
                    "title": title,
                    "description": desc,
                    "legacy_category": cat,
                    "issue_type": itype,
                    "priority": prio,
                    "status": status,
                    "created_at": created,
                    "resolved_at": resolved,
                })

    df_raw = pd.DataFrame(raw_records)
    total_raw = len(df_raw)
    logger.info(f"Total raw records parsed across all sheets: {total_raw}")

    # Deduplication across files (Cherwell SRs and CBBAU Jira defects)
    # Track sources for each deduplicated ticket
    dedup_dict = {}
    for r in raw_records:
        key = (r["ticket_id"], r["title"])
        if key not in dedup_dict:
            r_copy = dict(r)
            r_copy["all_source_occurrences"] = [f"{r['source_file']}::{r['source_sheet']}"]
            dedup_dict[key] = r_copy
        else:
            dedup_dict[key]["all_source_occurrences"].append(f"{r['source_file']}::{r['source_sheet']}")
            # Keep richer description if current has more detail
            if len(r["description"]) > len(dedup_dict[key]["description"]):
                dedup_dict[key]["description"] = r["description"]

    unique_records = list(dedup_dict.values())
    total_unique = len(unique_records)
    logger.info(f"Deduplication complete: {total_unique} unique enterprise support tickets (deduplicated {total_raw - total_unique} duplicates).")

    # Apply 4-Dimensional Classification & Entity Extraction
    classified_records = []
    for r in unique_records:
        # Extract target SObjects / entities
        entities = extract_target_entities(f"{r['title']} {r['description']}")
        clf = classify_ticket(r)

        # Build standardized vector text payload for Qdrant / embedding
        vector_text = (
            f"System: {r['source_system']} | Type: {r['issue_type']} | Priority: {r['priority']}\n"
            f"Summary: {r['title']}\n"
            f"Description: {r['description'][:500]}\n"
            f"Target SObjects: {', '.join(entities)}\n"
            f"Operational Intent: {clf['sub_cluster_name']}"
        )

        record_merged = {
            "ticket_id": r["ticket_id"],
            "title": r["title"],
            "description": r["description"],
            "source_system": r["source_system"],
            "issue_type": r["issue_type"],
            "priority": r["priority"],
            "status": r["status"],
            "created_at": r["created_at"],
            "resolved_at": r["resolved_at"],
            "legacy_category": r["legacy_category"],
            "all_source_occurrences": ", ".join(r["all_source_occurrences"]),
            # 4-Dimensional Similarity Framework Fields:
            "cluster_id": clf["cluster_id"],
            "cluster_name": clf["cluster_name"],
            "sub_cluster_name": clf["sub_cluster_name"],
            "specialist_agent": clf["specialist_agent"],
            "governance_tier": clf["governance_tier"],
            "security_risk_score": clf["security_risk_score"],
            "agent_effort_score": clf["agent_effort_score"],
            "estimated_minutes_saved": clf["estimated_minutes_saved"],
            "target_salesforce_objects": ", ".join(entities),
            "recommended_tools": ", ".join(clf["recommended_tools"]),
            "vector_text_payload": vector_text
        }
        classified_records.append(record_merged)

    df_unified = pd.DataFrame(classified_records)

    # ---------------------------------------------------------------------------
    # Summary Tables & Analytics
    # ---------------------------------------------------------------------------
    cluster_summary = df_unified.groupby(["cluster_id", "cluster_name", "specialist_agent"]).agg(
        total_tickets=("ticket_id", "count"),
        l1_autonomous=("governance_tier", lambda x: (x == "L1_AUTONOMOUS").sum()),
        l2_gated_approval=("governance_tier", lambda x: (x == "L2_GATED_APPROVAL").sum()),
        l3_human_co_pilot=("governance_tier", lambda x: (x == "L3_HUMAN_CO_PILOT").sum()),
        avg_security_risk=("security_risk_score", "mean"),
        avg_agent_effort=("agent_effort_score", "mean"),
        total_human_hours_saved=("estimated_minutes_saved", lambda x: round(x.sum() / 60, 1))
    ).reset_index()
    cluster_summary["share_pct"] = (cluster_summary["total_tickets"] / total_unique * 100).round(1)

    sub_cluster_summary = df_unified.groupby(["cluster_name", "sub_cluster_name", "specialist_agent", "governance_tier"]).agg(
        ticket_count=("ticket_id", "count")
    ).reset_index().sort_values(by=["cluster_name", "ticket_count"], ascending=[True, False])

    tier_summary = df_unified.groupby("governance_tier").agg(
        total_tickets=("ticket_id", "count"),
        total_hours_saved=("estimated_minutes_saved", lambda x: round(x.sum() / 60, 1))
    ).reset_index()
    tier_summary["share_pct"] = (tier_summary["total_tickets"] / total_unique * 100).round(1)

    # ---------------------------------------------------------------------------
    # Export Outputs
    # ---------------------------------------------------------------------------
    # 1. Export Excel Workbook with multiple analytical tabs
    excel_out = os.path.join(OUTPUT_DIR, "master_unified_tickets.xlsx")
    logger.info(f"Exporting Multi-Tab Excel Workbook to {excel_out}...")
    with pd.ExcelWriter(excel_out, engine="openpyxl") as writer:
        df_unified.drop(columns=["vector_text_payload"]).to_excel(writer, sheet_name="All_4340_Tickets", index=False)
        cluster_summary.to_excel(writer, sheet_name="Cluster_Overview", index=False)
        sub_cluster_summary.to_excel(writer, sheet_name="Sub_Cluster_SOPs", index=False)
        tier_summary.to_excel(writer, sheet_name="Governance_Tiers", index=False)

    # 2. Export JSONL (complete with vector text payload for Qdrant indexing)
    jsonl_out = os.path.join(OUTPUT_DIR, "master_unified_tickets.jsonl")
    logger.info(f"Exporting JSONL to {jsonl_out}...")
    with open(jsonl_out, "w", encoding="utf-8") as f:
        for rec in classified_records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # 3. Export CSV (flat representation)
    csv_out = os.path.join(OUTPUT_DIR, "master_unified_tickets.csv")
    logger.info(f"Exporting CSV to {csv_out}...")
    df_unified.to_csv(csv_out, index=False, encoding="utf-8")

    logger.info("=" * 70)
    logger.info("TICKET CONSOLIDATION & CLUSTERING EXECUTION COMPLETED")
    logger.info(f"Total Unique Tickets Processed: {total_unique}")
    logger.info(f"Total Operational Hours Saved by Agent Swarm: {tier_summary['total_hours_saved'].sum():,.1f} Hours")
    logger.info("=" * 70)
    print("\n=== CLUSTER SUMMARY ===")
    print(cluster_summary[["cluster_id", "cluster_name", "total_tickets", "share_pct", "specialist_agent"]])
    print("\n=== GOVERNANCE TIER BREAKDOWN ===")
    print(tier_summary)

if __name__ == "__main__":
    from app.core.tenant_context import DEFAULT_TENANT, use_process_default

    use_process_default(DEFAULT_TENANT)
    run_unification_and_clustering()

