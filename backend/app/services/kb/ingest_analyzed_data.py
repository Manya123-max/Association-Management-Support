import os
import glob
import json
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional
import pandas as pd

try:
    from qdrant_client import QdrantClient
    from qdrant_client.http import models as qmodels
    HAS_QDRANT = True
except ImportError:
    HAS_QDRANT = False

logger = logging.getLogger("ingest_analyzed_data")
logging.basicConfig(level=logging.INFO)

# Dynamic path resolution to analyzed data directory
DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent.parent.parent / "analyzed data"
ANALYZED_DATA_DIR = os.getenv("ANALYZED_DATA_DIR", str(DEFAULT_DATA_DIR))
QDRANT_HOST = os.getenv("QDRANT_HOST", "localhost")
QDRANT_PORT = int(os.getenv("QDRANT_PORT", 6333))


class RAGDataIngestor:
    """
    Dynamic Ingestion Pipeline for Enterprise Ticket Datasets:
    - Preserves Created, Resolved, Assignee, and Story Points metadata.
    - Calculates empirical elapsed human turnaround days ((resolved - created) / 86400).
    - Disaggregates tickets into genuine Jira spaces (CRMF, GIT, EM, EUS, SEC, CHG, PRB, CBBAU, Cherwell).
    - Deduplicates identical sheets (e.g. 83 CBBAU banking tickets and 223 common Service_Requests).
    - Generates structured RAG payloads and saves JSON fallback for offline retrieval.
    """

    def __init__(self, data_dir: str = ANALYZED_DATA_DIR):
        self.data_dir = data_dir
        self.client = None
        self.seen_ticket_ids = set()
        self.seen_runbook_keys = set()
        if HAS_QDRANT:
            try:
                self.client = QdrantClient(host=QDRANT_HOST, port=QDRANT_PORT, timeout=5)
                logger.info(f"Connected to Qdrant at {QDRANT_HOST}:{QDRANT_PORT}")
            except Exception as e:
                logger.warning(f"Could not connect to Qdrant: {e}. Ingestor will generate JSON KB fallback.")

    def derive_sf_agent_tier(self, priority: str, defect_classification: str = "") -> str:
        """
        Derives Tier 1 / Tier 2 / Tier 3 routing dynamically.
        """
        p_upper = str(priority or "").upper()
        c_upper = str(defect_classification or "").upper()

        if p_upper in ["BLOCKER", "CRITICAL", "P1"] or c_upper == "PRODUCT ISSUE":
            return "L3"
        if p_upper in ["HIGH", "P2"] or c_upper in ["SOLUTION REQUIRED", "NEW REQUIREMENT", "REQUIREMENT UPDATE"]:
            return "L2"
        return "L1"

    def clean_text(self, val: Any) -> str:
        if pd.isna(val) or val is None:
            return ""
        return str(val).strip()

    def determine_space_key(self, ticket_id: str, source_file: str, sheet_name: str = "") -> str:
        """
        Extracts genuine Jira project space key rather than artificial customer label.
        """
        if ticket_id and "-" in ticket_id:
            prefix = ticket_id.split("-")[0].strip().upper()
            if prefix and not prefix.isdigit():
                return prefix

        if "CRM_Prod" in sheet_name:
            return "CRMF"
        for jsm_space in ["GIT", "EM", "EUS", "SEC", "CHG", "PRB"]:
            if jsm_space in sheet_name.upper():
                return jsm_space
        if "Clarien" in source_file or "ABSA" in source_file:
            return "CBBAU"
        if "Wiley" in source_file:
            return "CRMF"
        return "ITSM_GENERAL"

    def process_jira_defects(self, df: pd.DataFrame, source_file: str, sheet_name: str = "") -> List[Dict[str, Any]]:
        """
        Processes Jira defect tracking sheets containing rich Root Cause Analysis (RCA),
        preserving created/resolved timestamps, assignees, and turnaround metrics.
        """
        records = []
        for idx, row in df.iterrows():
            summary = self.clean_text(row.get("Summary"))
            description = self.clean_text(row.get("Description"))
            rca = self.clean_text(row.get("RCA"))
            task_category = self.clean_text(row.get("Task Category"))
            module = self.clean_text(row.get("Module") or row.get("Business Area"))
            priority = self.clean_text(row.get("Priority") or row.get("Severity"))
            defect_class = self.clean_text(row.get("Defect Classification"))
            ticket_id = self.clean_text(row.get("Issue key") or row.get("Issue Key") or f"TICK-{idx+1}")
            cherwell_id = self.clean_text(row.get("Requirement ID (Cherwell)"))
            assignee = self.clean_text(row.get("Assignee"))

            story_points_raw = row.get("Story Points")
            story_points = None
            if pd.notna(story_points_raw):
                try:
                    story_points = float(story_points_raw)
                except Exception:
                    pass

            if not summary and not description:
                continue

            # Deduplication gate (e.g. CBBAU duplicated across Clarien and ABSA sheets)
            if ticket_id in self.seen_ticket_ids:
                continue
            self.seen_ticket_ids.add(ticket_id)

            project_space = self.determine_space_key(ticket_id, source_file, sheet_name)
            agent_tier = self.derive_sf_agent_tier(priority, defect_class)

            # Preserve dates and compute elapsed calendar turnaround days
            created_raw = row.get("Created")
            resolved_raw = row.get("Resolved")
            created_iso = ""
            resolved_iso = ""
            turnaround_days = None

            if pd.notna(created_raw):
                try:
                    dt = pd.to_datetime(created_raw)
                    created_iso = dt.isoformat()
                except Exception:
                    created_iso = str(created_raw)

            if pd.notna(resolved_raw):
                try:
                    dt = pd.to_datetime(resolved_raw)
                    resolved_iso = dt.isoformat()
                except Exception:
                    resolved_iso = str(resolved_raw)

            if pd.notna(created_raw) and pd.notna(resolved_raw):
                try:
                    c_dt = pd.to_datetime(created_raw)
                    r_dt = pd.to_datetime(resolved_raw)
                    diff_seconds = (r_dt - c_dt).total_seconds()
                    if diff_seconds >= 0:
                        turnaround_days = round(diff_seconds / 86400.0, 2)
                except Exception:
                    turnaround_days = None

            # Construct composite embedding string capturing diagnostic & operational profile
            embedding_text = (
                f"[Space: {project_space}] [Category: {task_category or 'General'}] "
                f"[Module: {module or 'General'}] [Priority: {priority or 'Medium'}] "
                f"[Classification: {defect_class or 'Unspecified'}] [Tier: {agent_tier}]\n"
                f"Title: {summary}\n"
                f"Symptom: {description[:300] if description else summary}\n"
                f"Root Cause: {rca if rca else 'Standard operational defect'}\n"
                f"Resolution Pattern: Apply {defect_class or 'Fix'} logic in {module or 'Salesforce Core'}."
            )

            payload = {
                "ticket_id": ticket_id,
                "project_id": project_space,
                "source_file": os.path.basename(source_file),
                "sheet_name": sheet_name,
                "ticket_source": "jira_defect",
                "title": summary,
                "task_category": task_category,
                "module": module,
                "priority": priority,
                "defect_classification": defect_class,
                "sf_agent_tier": agent_tier,
                "rca_text": rca,
                "cherwell_id": cherwell_id,
                "assignee": assignee,
                "story_points": story_points,
                "created_at": created_iso,
                "resolved_at": resolved_iso,
                "turnaround_days": turnaround_days,
                "description": description[:500],
                "embedding_text": embedding_text,
                "confidence_score": 1.0 if rca else 0.8
            }
            records.append(payload)

        return records

    def process_itsm_service_requests(self, df: pd.DataFrame, source_file: str, sheet_name: str = "") -> List[Dict[str, Any]]:
        """
        Processes ITSM runbook service requests and deduplicates shared sheets.
        """
        records = []
        project_space = self.determine_space_key("", source_file, sheet_name)

        for idx, row in df.iterrows():
            title = self.clean_text(row.get("Title") or row.get("Summary"))
            category = self.clean_text(row.get("Task Category"))
            original_subcat = self.clean_text(row.get("Original Sub-Category") or row.get("Original Category"))
            request_id = self.clean_text(row.get("Request ID") or row.get("Issue Key") or f"SR-{idx+1}")
            status = self.clean_text(row.get("Status"))
            priority = self.clean_text(row.get("Priority") or "Medium")
            assignee = self.clean_text(row.get("Assignee"))

            if not title and not category:
                continue

            # Deduplication gate for identical Service_Requests sheets
            dedup_key = f"{request_id}:{title}:{category}"
            if dedup_key in self.seen_runbook_keys:
                continue
            self.seen_runbook_keys.add(dedup_key)

            agent_tier = self.derive_sf_agent_tier(priority)

            created_raw = row.get("Created")
            resolved_raw = row.get("Resolved")
            created_iso = ""
            resolved_iso = ""
            turnaround_days = None

            if pd.notna(created_raw):
                try:
                    dt = pd.to_datetime(created_raw)
                    created_iso = dt.isoformat()
                except Exception:
                    created_iso = str(created_raw)

            if pd.notna(resolved_raw):
                try:
                    dt = pd.to_datetime(resolved_raw)
                    resolved_iso = dt.isoformat()
                except Exception:
                    resolved_iso = str(resolved_raw)

            if pd.notna(created_raw) and pd.notna(resolved_raw):
                try:
                    c_dt = pd.to_datetime(created_raw)
                    r_dt = pd.to_datetime(resolved_raw)
                    diff_seconds = (r_dt - c_dt).total_seconds()
                    if diff_seconds >= 0:
                        turnaround_days = round(diff_seconds / 86400.0, 2)
                except Exception:
                    turnaround_days = None

            embedding_text = (
                f"[Space: {project_space}] [Domain: {category or 'Service Desk'}] [Tier: {agent_tier}]\n"
                f"Operation: {title}\n"
                f"Original Subcategory: {original_subcat}\n"
                f"Execution Pattern: Automated runbook procedure for {category} in environment SFT3/PROD."
            )

            payload = {
                "runbook_id": request_id,
                "project_id": project_space,
                "source_file": os.path.basename(source_file),
                "sheet_name": sheet_name,
                "ticket_source": "itsm_service_request",
                "title": title,
                "task_category": category,
                "original_subcategory": original_subcat,
                "status": status,
                "sf_agent_tier": agent_tier,
                "assignee": assignee,
                "created_at": created_iso,
                "resolved_at": resolved_iso,
                "turnaround_days": turnaround_days,
                "embedding_text": embedding_text,
                "confidence_score": 0.95 if status.lower() in ["closed", "resolved"] else 0.75
            }
            records.append(payload)

        return records

    def process_all_files(self) -> Dict[str, List[Dict[str, Any]]]:
        """
        Scans analyzed data directory for .xlsx and .csv files and extracts all unique records.
        """
        jira_records = []
        itsm_records = []

        files = sorted(glob.glob(os.path.join(self.data_dir, "*.xlsx"))) + sorted(glob.glob(os.path.join(self.data_dir, "*.csv")))
        logger.info(f"Found {len(files)} dataset files to process in {self.data_dir}")

        for fpath in files:
            fname = os.path.basename(fpath)
            # Skip analysis reports, only process raw classified datasets
            if "Data_Analysis_Report" in fname or "DATA_ANALYSIS_REPORT" in fname:
                continue

            logger.info(f"Processing dataset file: {fname}")

            if fname.endswith(".xlsx"):
                try:
                    xl = pd.ExcelFile(fpath)
                    for sheet in xl.sheet_names:
                        df = xl.parse(sheet)
                        logger.info(f"  Reading sheet '{sheet}' ({len(df)} rows)")
                        if any(col in df.columns for col in ["RCA", "Defect Classification", "Issue key", "Issue Key", "Module"]):
                            jira_records.extend(self.process_jira_defects(df, fname, sheet))
                        elif any(col in df.columns for col in ["Request ID", "Original Sub-Category", "Original Category", "Task Category"]):
                            itsm_records.extend(self.process_itsm_service_requests(df, fname, sheet))
                        elif "CRM_Prod" in sheet:
                            jira_records.extend(self.process_jira_defects(df, fname, sheet))
                        elif "JSM" in sheet or "Service_Request" in sheet:
                            itsm_records.extend(self.process_itsm_service_requests(df, fname, sheet))
                except Exception as e:
                    logger.error(f"Error reading {fname}: {e}")
            elif fname.endswith(".csv"):
                try:
                    df = pd.read_csv(fpath)
                    logger.info(f"  Reading CSV '{fname}' ({len(df)} rows)")
                    if any(col in df.columns for col in ["RCA", "Defect Classification", "Module"]):
                        jira_records.extend(self.process_jira_defects(df, fname, "csv_sheet"))
                    else:
                        itsm_records.extend(self.process_itsm_service_requests(df, fname, "csv_sheet"))
                except Exception as e:
                    logger.error(f"Error reading {fname}: {e}")

        logger.info(f"Extraction summary: {len(jira_records)} unique Jira Defect Records, {len(itsm_records)} unique ITSM Runbook Records")
        return {
            "jira_resolution_kb": jira_records,
            "itsm_runbook_kb": itsm_records
        }

    def save_json_fallback(self, data: Dict[str, List[Dict[str, Any]]], output_path: str = None):
        """
        Saves ingested dataset records as structured JSON files for local RAG retrieval fallback.
        """
        if output_path is None:
            output_path = os.path.join(os.path.dirname(__file__), "ingested_kb_fallback.json")

        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        logger.info(f"Successfully saved fallback JSON Knowledge Base to {output_path}")


def run_ingestion():
    ingestor = RAGDataIngestor()
    extracted_data = ingestor.process_all_files()
    ingestor.save_json_fallback(extracted_data)
    logger.info(
        f"Ingestion Complete! Extracted {len(extracted_data['jira_resolution_kb'])} Jira RCA patterns "
        f"and {len(extracted_data['itsm_runbook_kb'])} ITSM operational runbooks."
    )


if __name__ == "__main__":
    run_ingestion()
