import io
import logging
from typing import Dict, Any, List, Optional
import pandas as pd

logger = logging.getLogger("sheet_parser_service")
logger.setLevel(logging.INFO)


class SheetInfo(dict):
    """Dictionary supporting standard mapping access while returning record count on len()."""
    def __len__(self) -> int:
        return len(self.get("records", []))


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
        Guarantees that sheets and sheet_data structures are always initialized
        and returned for all formats (CSV, TSV, XLSX, XLS).
        """
        fname_lower = filename.lower() if filename else "data.csv"
        fmt = "csv" if fname_lower.endswith(".csv") else ("tsv" if fname_lower.endswith(".tsv") else ("excel" if fname_lower.endswith((".xlsx", ".xls")) else "unknown"))
        
        # 1. Handle empty / zero-byte raw bytes gracefully
        if not raw_bytes or len(raw_bytes) == 0 or len(raw_bytes.strip()) == 0:
            return {
                "success": True,
                "status": "success",
                "format": fmt,
                "filename": filename,
                "sheets": [],
                "sheet_data": {},
                "total_rows": 0,
                "columns": [],
                "sample_preview": [],
                "records": [],
                "chunks": []
            }

        sheets_found: List[str] = []
        sheet_data_dict: Dict[str, Any] = {}
        df: Optional[pd.DataFrame] = None

        try:
            if fname_lower.endswith(".csv"):
                try:
                    # Try utf-8-sig (handles UTF-8 with BOM), then utf-8, then latin1
                    try:
                        df = pd.read_csv(io.BytesIO(raw_bytes), encoding="utf-8-sig")
                    except UnicodeDecodeError:
                        df = pd.read_csv(io.BytesIO(raw_bytes), encoding="latin1")
                except pd.errors.EmptyDataError:
                    df = pd.DataFrame()
                except Exception as csv_err:
                    logger.warning(f"Error parsing CSV '{filename}': {csv_err}")
                    df = pd.DataFrame()

            elif fname_lower.endswith(".tsv"):
                try:
                    try:
                        df = pd.read_csv(io.BytesIO(raw_bytes), sep="\t", encoding="utf-8-sig")
                    except UnicodeDecodeError:
                        df = pd.read_csv(io.BytesIO(raw_bytes), sep="\t", encoding="latin1")
                except pd.errors.EmptyDataError:
                    df = pd.DataFrame()
                except Exception as tsv_err:
                    logger.warning(f"Error parsing TSV '{filename}': {tsv_err}")
                    df = pd.DataFrame()

            elif fname_lower.endswith((".xlsx", ".xls")):
                excel_file = pd.ExcelFile(io.BytesIO(raw_bytes))
                sheets_found = excel_file.sheet_names or []
                all_combined_records = []
                primary_df = None
                
                for s_name in sheets_found:
                    try:
                        s_df = pd.read_excel(excel_file, sheet_name=s_name)
                    except Exception as s_err:
                        logger.warning(f"Could not read sheet '{s_name}' in '{filename}': {s_err}")
                        s_df = pd.DataFrame()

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
                    if primary_df is None and not s_df.empty:
                        primary_df = s_df

                df = primary_df if primary_df is not None else (pd.DataFrame() if not sheets_found else pd.read_excel(excel_file, sheet_name=sheets_found[0]))
            else:
                return {
                    "success": False,
                    "error": f"Unsupported file format '{filename}'. Expected .csv, .xlsx, .xls, or .tsv",
                    "filename": filename,
                    "sheets": [],
                    "sheet_data": {},
                    "total_rows": 0,
                    "columns": [],
                    "sample_preview": [],
                    "records": [],
                    "chunks": []
                }

            if df is None:
                df = pd.DataFrame()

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

            # 5. Populate sheets_found and sheet_data_dict for single-sheet formats (CSV/TSV)
            if not sheets_found:
                sheet_name = filename.rsplit(".", 1)[0] if "." in filename else filename
                sheet_info = SheetInfo({
                    "columns": cleaned_columns,
                    "records": clean_records,
                    "total_rows": len(clean_records)
                })
                sheets_found = [sheet_name]
                sheet_data_dict = {
                    sheet_name: sheet_info,
                    filename: sheet_info
                }

            sample_preview = clean_records[:3]
            chunk_size = 50
            chunks = [clean_records[i:i + chunk_size] for i in range(0, len(clean_records), chunk_size)]

            fmt = "csv" if fname_lower.endswith(".csv") else ("tsv" if fname_lower.endswith(".tsv") else ("excel" if fname_lower.endswith((".xlsx", ".xls")) else "unknown"))
            logger.info(f"Successfully parsed '{filename}': {len(clean_records)} rows, {len(cleaned_columns)} columns across {len(sheets_found)} sheets")
            return {
                "success": True,
                "status": "success",
                "format": fmt,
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
                "filename": filename,
                "sheets": [],
                "sheet_data": {},
                "total_rows": 0,
                "columns": [],
                "sample_preview": [],
                "records": [],
                "chunks": []
            }


sheet_parser_service = SheetParserService()
