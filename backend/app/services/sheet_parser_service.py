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
                sheet_data_dict = {}
                sheets_found = []
            elif fname_lower.endswith((".xlsx", ".xls")):
                excel_file = pd.ExcelFile(io.BytesIO(raw_bytes))
                sheets_found = excel_file.sheet_names
                sheet_data_dict = {}
                all_combined_records = []
                primary_df = None
                
                for s_name in sheets_found:
                    s_df = pd.read_excel(excel_file, sheet_name=s_name)
                    s_cols = [str(c).strip() for c in s_df.columns]
                    s_df.columns = s_cols
                    for c in s_df.select_dtypes(include=["object"]).columns:
                        s_df[c] = s_df[c].apply(lambda x: x.strip() if isinstance(x, str) else x)
                    s_df = s_df.where(pd.notnull(s_df), None)
                    s_recs = s_df.to_dict(orient="records")
                    s_clean = []
                    for row in s_recs:
                        clean_row = {}
                        for k, v in row.items():
                            if pd.isna(v) or v is pd.NaT:
                                clean_row[k] = None
                            elif hasattr(v, "isoformat"):
                                clean_row[k] = v.isoformat()
                            else:
                                clean_row[k] = v
                        s_clean.append(clean_row)
                    sheet_data_dict[s_name] = {
                        "columns": s_cols,
                        "records": s_clean,
                        "total_rows": len(s_clean)
                    }
                    all_combined_records.extend(s_clean)
                    if primary_df is None:
                        primary_df = s_df

                df = primary_df if primary_df is not None else pd.DataFrame()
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

            logger.info(f"Successfully parsed '{filename}': {len(clean_records)} rows, {len(cleaned_columns)} columns across {len(sheets_found)} sheets")
            return {
                "success": True,
                "filename": filename,
                "sheets": sheets_found,
                "sheet_data": sheet_data_dict,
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
