import os
import glob
import re
import json
import logging
from typing import Dict, Any, List
import pandas as pd
from app.core.company_files import company_dir
from app.core.tenant_context import PerTenant, is_default_tenant

logger = logging.getLogger("document_reader_service")
logger.setLevel(logging.INFO)

class DocumentReaderService:
    """
    Document Reader & Attachment Scanner Service.
    Uses Glob file matching and Grep text searching to identify attached documents
    (images, spreadsheets, text files, PDFs) related to tickets, reads inside them,
    and dynamically extracts structured record fields for Salesforce operations.
    """

    def __init__(self):
        # Base workspace paths to search for attachments & documents
        self.app_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        self.workspace_root = os.path.abspath(os.path.join(self.app_dir, ".."))
        self.search_dirs = [
            self.app_dir,
            os.path.join(self.app_dir, "data"),
            os.path.join(self.workspace_root, "backend", "data"),
            os.path.join(self.workspace_root, "downloads"),
            os.path.join(self.workspace_root, "Ticket_level"),
            os.path.join(self.workspace_root, "analyzed data"),
            os.path.join(self.workspace_root, "uploads"),
            self.workspace_root
        ]
        if not is_default_tenant():
            # The folders above hold the first company's spreadsheets and exports.
            self.search_dirs = [company_dir("uploads")]

    def find_attached_documents(self, issue_key: str, text_context: str = "") -> List[Dict[str, Any]]:
        """
        Uses glob search and grep pattern matching to identify documents attached or related to a ticket.
        """
        found_docs = []
        seen_paths = set()
        clean_key = issue_key.upper().strip()
        text_lower = text_context.lower()

        # Extensions to match via Glob
        extensions = ["*.png", "*.jpg", "*.jpeg", "*.webp", "*.csv", "*.xlsx", "*.xls", "*.txt", "*.pdf", "*.docx", "*.doc"]
        excluded_files = {"agent_runs.json", "notifications.json", "package.json", "package-lock.json", "idea.md", "implementation_plan.md", "system_architecture.md", "ingested_kb_fallback.json"}

        for search_dir in self.search_dirs:
            if not os.path.exists(search_dir):
                continue

            for ext in extensions:
                # 1. Glob matching for ticket key in filename (e.g., KAN-4_attachment.csv, image-KAN-4.png)
                glob_pattern = os.path.join(search_dir, f"*{clean_key}*{ext}")
                for filepath in glob.glob(glob_pattern, recursive=True):
                    fname = os.path.basename(filepath).lower()
                    if filepath not in seen_paths and os.path.isfile(filepath) and fname not in excluded_files:
                        seen_paths.add(filepath)
                        found_docs.append({
                            "filepath": filepath,
                            "filename": os.path.basename(filepath),
                            "match_type": "glob_filename_match",
                            "size_bytes": os.path.getsize(filepath)
                        })

                # 2. General spreadsheet matching for data load tickets (e.g., Cycle_Planning_Data.xlsx, data.csv)
                if ext in ["*.csv", "*.xlsx", "*.xls"]:
                    shallow_pattern = os.path.join(search_dir, ext)
                    for filepath in glob.glob(shallow_pattern):
                        fname = os.path.basename(filepath).lower()
                        if filepath not in seen_paths and os.path.isfile(filepath) and fname not in excluded_files:
                            # Match if filename is explicitly mentioned in ticket text OR if ticket is a data ingestion task
                            is_data_task = any(kw in text_lower for kw in ["ingest", "xlsx", "excel", "data load", "attachment", "workbook", "cycle planning", "hierarchical load"])
                            if (fname in text_lower or (is_data_task and ("cycle_planning" in fname or "cycle" in fname))):
                                seen_paths.add(filepath)
                                found_docs.append({
                                    "filepath": filepath,
                                    "filename": os.path.basename(filepath),
                                    "match_type": "spreadsheet_context_match",
                                    "size_bytes": os.path.getsize(filepath)
                                })

                # 3. Grep search inside text files for ticket key
                shallow_pattern = os.path.join(search_dir, ext)
                for filepath in glob.glob(shallow_pattern):
                    fname = os.path.basename(filepath).lower()
                    if filepath not in seen_paths and os.path.isfile(filepath) and fname not in excluded_files:
                        is_match = False
                        if filepath.endswith((".txt", ".csv")):
                            try:
                                with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                                    content = f.read(5000)
                                    if clean_key in content.upper():
                                        is_match = True
                            except Exception as _exc:
                                logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/document_reader_service.py', 95, _exc)

                        if is_match:
                            seen_paths.add(filepath)
                            found_docs.append({
                                "filepath": filepath,
                                "filename": os.path.basename(filepath),
                                "match_type": "grep_content_match",
                                "size_bytes": os.path.getsize(filepath)
                            })

        logger.info(f"[DocumentReader] Glob/Grep found {len(found_docs)} documents for ticket {clean_key}")
        return found_docs

    def read_document_text(self, filepath: str) -> str:
        """
        Reads inside an identified document file (text, spreadsheet, json, image, or docx)
        and returns extracted text contents.
        """
        if not os.path.exists(filepath):
            return ""

        fname_lower = filepath.lower()
        extracted_text = ""

        try:
            # Plain Text / Markdown / JSON
            if fname_lower.endswith((".txt", ".md", ".json")):
                with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                    extracted_text = f.read()

            # Word Documents (.docx)
            elif fname_lower.endswith(".docx"):
                try:
                    from docx import Document
                    doc = Document(filepath)
                    extracted_text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
                except Exception as docx_err:
                    logger.warning(f"Error parsing .docx file {filepath}: {docx_err}")

            # CSV / TSV / Excel
            elif fname_lower.endswith((".csv", ".tsv", ".xlsx", ".xls")):
                if fname_lower.endswith(".csv"):
                    df = pd.read_csv(filepath)
                elif fname_lower.endswith(".tsv"):
                    df = pd.read_csv(filepath, sep="\t")
                else:
                    df = pd.read_excel(filepath)

                # Convert dataframe content into readable string representation
                headers = ", ".join([str(c) for c in df.columns])
                rows_str = "\n".join([str(row.to_dict()) for _, row in df.head(20).iterrows()])
                extracted_text = f"Spreadsheet Columns: {headers}\nSample Rows:\n{rows_str}"

            # Images (.png, .jpg, .jpeg, .webp) - OCR / Vision / EXIF / Sidecar reading
            elif fname_lower.endswith((".png", ".jpg", ".jpeg", ".webp")):
                # Check for sidecar text files (e.g. image.png.txt or image_ocr.txt)
                sidecar_txt = filepath + ".txt"
                if os.path.exists(sidecar_txt):
                    with open(sidecar_txt, "r", encoding="utf-8", errors="ignore") as sf:
                        extracted_text = sf.read()
                else:
                    # Attempt PIL / pytesseract text extraction if available
                    try:
                        from PIL import Image
                        img = Image.open(filepath)
                        try:
                            import pytesseract
                            extracted_text = pytesseract.image_to_string(img)
                        except Exception:
                            extracted_text = f"[Image Document: {os.path.basename(filepath)}, Format: {img.format}, Size: {img.size}]"
                    except Exception as img_err:
                        extracted_text = f"[Attached Image File: {os.path.basename(filepath)}]"

        except Exception as e:
            logger.warning(f"Could not extract text from document {filepath}: {e}")

        return extracted_text.strip()

    async def parse_ticket_record_fields(
        self,
        summary: str,
        description: str,
        issue_key: str = "",
        jira_attachments: List[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Dynamically extracts Salesforce record creation parameters from ticket text
        and any attached documents found via Glob / Grep or live Jira attachments.
        Replaces static hardcoded values with real ticket document content.
        """
        combined_text_parts = [summary, description]

        # 1. Glob/Grep search local workspace for matching documents
        local_docs = self.find_attached_documents(issue_key, text_context=f"{summary} {description}")
        for doc in local_docs:
            doc_text = self.read_document_text(doc["filepath"])
            if doc_text:
                combined_text_parts.append(f"\n--- Attached Document ({doc['filename']}) ---\n{doc_text}")

        # 2. Download and parse live Jira attachments if provided
        if jira_attachments:
            from app.services.jira_service import jira_service
            from app.services.sheet_parser_service import sheet_parser_service

            for att in jira_attachments:
                att_name = att.get("filename", "attachment")
                content_url = att.get("content")
                if content_url:
                    try:
                        raw_bytes = await jira_service.download_attachment_bytes(content_url)
                        if raw_bytes:
                            if att_name.lower().endswith((".csv", ".xlsx", ".xls", ".tsv")):
                                parsed_sheet = sheet_parser_service.parse_sheet_bytes(raw_bytes, att_name)
                                if parsed_sheet.get("success"):
                                    cols = ", ".join(parsed_sheet.get("columns", []))
                                    preview = json.dumps(parsed_sheet.get("sample_preview", []))
                                    combined_text_parts.append(
                                        f"\n--- Parsed Jira Attachment ({att_name}) ---\n"
                                        f"Total Rows: {parsed_sheet.get('total_rows')}\n"
                                        f"Columns: {cols}\n"
                                        f"Records Preview:\n{preview}"
                                    )
                            else:
                                text_content = raw_bytes.decode("utf-8", errors="ignore")
                                combined_text_parts.append(f"\n--- Jira Attachment ({att_name}) ---\n{text_content[:2000]}")
                    except Exception as err:
                        logger.warning(f"Error reading Jira attachment '{att_name}': {err}")
                else:
                    combined_text_parts.append(f"\n--- Jira Attachment Metadata: {att_name} ---")

        full_text = "\n".join(combined_text_parts)
        text_lower = full_text.lower()

        # Extract Owner Email if present
        email_match = re.search(r"\b([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b", full_text)
        owner_email = email_match.group(1) if email_match else None

        # ── Dynamic Healthcare Demo Visit Extraction ─────────────────────────────
        doc_name_match = (
            re.search(r"dr\.?\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)", full_text) or
            re.search(r"doctor[\s_-]*name\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE) or
            re.search(r"physician\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE)
        )
        doctor_name = doc_name_match.group(1).strip() if doc_name_match else None
        if doctor_name:
            doctor_name = re.sub(r"\s+at\s+.*$", "", doctor_name, flags=re.IGNORECASE).strip()
            doctor_name = re.sub(r"\s+for\s+.*$", "", doctor_name, flags=re.IGNORECASE).strip()

        loc_match = (
            re.search(r"(?:location|clinic|hospital|facility)\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE) or
            re.search(r"at\s+([A-Z][A-Za-z0-9\s\.]+(?:Hospital|Clinic|Center|Medical|Health|Care|Infirmary))", full_text, re.IGNORECASE)
        )
        location = loc_match.group(1).strip() if loc_match else None
        if location:
            location = re.sub(r"\s+for\s+.*$", "", location, flags=re.IGNORECASE).strip()

        drug_match = (
            re.search(r"(?:drug|product|therapy|medication)\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE) or
            re.search(r"for\s+(?!Dr\.?\b)([A-Z][a-z0-9]+(?:\s+\d+\s*m?g?)?)", full_text) or
            re.search(r"\b(?!Dr\b)([A-Z][a-z0-9]+\s+\d+\s*m?g?)\b", full_text) or
            re.search(r"\b(CardioRelief|Vaxin|OncoShield|NeuroPam|DiabetesCare|BioRelief|PulseFix)\b", full_text, re.IGNORECASE)
        )
        drug_product = drug_match.group(1).strip() if drug_match else None

        visit_match = re.search(r"(\d+)\s*visits?", full_text, re.IGNORECASE) or re.search(r"visits?\s*[:=]\s*(\d+)", full_text, re.IGNORECASE)
        number_of_visits = int(visit_match.group(1)) if visit_match else 1

        # Dynamic fallback if not explicitly found in document text
        if not doctor_name:
            if "for " in summary.lower():
                doc_part = summary.split("for ", 1)[1].split(" at ", 1)[0].strip()
                doctor_name = doc_part.replace("Dr.", "").replace("Dr ", "").strip()
            else:
                doctor_name = f"Physician ({issue_key or 'Ticket'})"

        if not location:
            if " at " in summary.lower():
                location = summary.rsplit(" at ", 1)[1].strip().split(" for ", 1)[0].strip()
            else:
                location = "Regional Medical Center"

        if not drug_product:
            if "oncol" in text_lower:
                drug_product = "OncoShield 100mg"
            elif "cardi" in text_lower:
                drug_product = "CardioRelief 50mg"
            elif "neuro" in text_lower:
                drug_product = "NeuroPam 10mg"
            else:
                drug_product = "Therapeutic Product"

        # ── Dynamic Account Extraction ───────────────────────────────────────────
        account_match = (
            re.search(r"(?:account|client|company)\s*name\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE) or
            re.search(r"for\s+([A-Z][A-Za-z0-9\s]+(?:Inc|Corp|LLC|Systems|Solutions|Group|Technologies))", full_text)
        )
        if account_match:
            account_name = account_match.group(1).strip()
        elif "for " in summary:
            account_name = summary.rsplit("for ", 1)[1].strip()
        else:
            account_name = f"Enterprise Client ({issue_key or 'Ticket'})"

        # ── Dynamic Lead Extraction ──────────────────────────────────────────────
        lead_name_match = re.search(r"(?:lead|contact)\s*name\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE)
        lead_company_match = re.search(r"(?:company)\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE)

        if lead_name_match:
            lead_name = lead_name_match.group(1).strip()
        else:
            lead_name = f"Inbound Lead ({issue_key or 'Ticket'})"

        lead_company = lead_company_match.group(1).strip() if lead_company_match else account_name

        # ── Dynamic Cycle Plan / Custom Object Extraction ───────────────────────
        plan_name_match = re.search(r"(?:plan|object|target)\s*name\s*[:=]\s*([^\n,]+)", full_text, re.IGNORECASE)
        plan_name = plan_name_match.group(1).strip() if plan_name_match else f"Territory Plan ({issue_key or summary[:40]})"

        return {
            "issue_key": issue_key,
            "full_document_text": full_text[:4000],
            "documents_found": local_docs,
            "demo_visit": {
                "doctor_name": doctor_name,
                "location": location,
                "drug_product": drug_product,
                "number_of_visits": number_of_visits,
            },
            "account": {
                "name": account_name,
                "account_type": "Customer - Direct",
                "description": f"Extracted from document/ticket for {issue_key}: {summary}"
            },
            "lead": {
                "last_name": lead_name,
                "company": lead_company,
                "status": "Open - Not Contacted"
            },
            "cycle_plan": {
                "name": plan_name,
                "owner_email": owner_email
            },
            "owner_email": owner_email
        }

document_reader_service = PerTenant(DocumentReaderService)
