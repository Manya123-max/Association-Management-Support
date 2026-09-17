import io
import logging
from typing import Dict, Any, List, Optional
import pandas as pd

logger = logging.getLogger("sheet_parser_service")
logger.setLevel(logging.INFO)


class SheetParserService:
    """
    Parses spreadsheet attachments (.csv, .xlsx, .xls, .tsv) into clean dictionaries
    ready for Claude schema mapping and Salesforce insertion.
    """

    @staticmethod
    def parse_sheet_bytes(raw_bytes: bytes, filename: str) -> Dict[str, Any]:
        """
        Parses raw bytes of a tabular file, sanitizes columns and values,
        replaces NaNs with None, and returns records and preview rows.
        """
        if not raw_bytes or len(raw_bytes) == 0:
            return {
                "success": False,
                "error": "Spreadsheet file is empty (0 bytes).",
                "total_rows": 0,
                "columns": [],
                "records": []
            }

        fname_lower = filename.lower()
        try:
            if fname_lower.endswith(".csv"):
                # Try UTF-8 first, fall back to latin1 if encoding issues
                try:
                    df = pd.read_csv(io.BytesIO(raw_bytes))
                except UnicodeDecodeError:
                    df = pd.read_csv(io.BytesIO(raw_bytes), encoding="latin1")
            elif fname_lower.endswith(".tsv"):
                df = pd.read_csv(io.BytesIO(raw_bytes), sep="\t")
            elif fname_lower.endswith((".xlsx", ".xls")):
                df = pd.read_excel(io.BytesIO(raw_bytes))
            else:
                return {
                    "success": False,
                    "error": f"Unsupported file format '{filename}'. Expected .csv, .xlsx, .xls, or .tsv",
                    "total_rows": 0,
                    "columns": [],
                    "records": []
                }

            # 1. Clean Column Names
            cleaned_columns = []
            for col in df.columns:
                col_str = str(col).strip()
                cleaned_columns.append(col_str)
            df.columns = cleaned_columns

            # 2. Trim string values across all object columns
            for col in df.select_dtypes(include=["object"]).columns:
                df[col] = df[col].apply(lambda x: x.strip() if isinstance(x, str) else x)

            # 3. Clean NaN / NaT values to None
            df = df.where(pd.notnull(df), None)

            # 4. Extract records
            records = df.to_dict(orient="records")
            clean_records = []
            for row in records:
                clean_row = {}
                for k, v in row.items():
                    if pd.isna(v) or v is pd.NaT:
                        clean_row[k] = None
                    elif hasattr(v, "isoformat"):
                        clean_row[k] = v.isoformat()
                    else:
                        clean_row[k] = v
                clean_records.append(clean_row)

            sample_preview = clean_records[:3]
            chunk_size = 50
            chunks = [clean_records[i:i + chunk_size] for i in range(0, len(clean_records), chunk_size)]

            logger.info(f"Successfully parsed '{filename}': {len(clean_records)} rows, {len(cleaned_columns)} columns")
            return {
                "success": True,
                "filename": filename,
                "total_rows": len(clean_records),
                "columns": cleaned_columns,
                "sample_preview": sample_preview,
                "records": clean_records,
                "chunks": chunks
            }

        except Exception as e:
            logger.error(f"Failed to parse sheet '{filename}': {e}")
            return {
                "success": False,
                "error": f"Failed to parse spreadsheet '{filename}': {str(e)}",
                "total_rows": 0,
                "columns": [],
                "records": []
            }


sheet_parser_service = SheetParserService()
