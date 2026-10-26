import os
import logging
from typing import Dict, Any, List, Optional
import pandas as pd
from app.config import settings

logger = logging.getLogger("workbook_loader")

def get_cycle_planning_workbook_path() -> str:
    """
    Resolves the Cycle_Planning_Data.xlsx workbook path from:
    1. Environment variable: CYCLE_PLANNING_WORKBOOK_PATH or CYCLE_PLANNING_DATA_PATH
    2. settings.cycle_planning_workbook_path
    3. Standard Docker path: /app/data/Cycle_Planning_Data.xlsx
    4. Local backend data paths: <workspace>/backend/data/Cycle_Planning_Data.xlsx
    5. Fallback paths (e.g. user downloads)
    """
    env_path = os.getenv("CYCLE_PLANNING_WORKBOOK_PATH") or os.getenv("CYCLE_PLANNING_DATA_PATH")
    if env_path:
        return env_path

    if getattr(settings, "cycle_planning_workbook_path", None):
        return settings.cycle_planning_workbook_path

    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    candidates = [
        "/app/data/Cycle_Planning_Data.xlsx",
        os.path.join(backend_dir, "data", "Cycle_Planning_Data.xlsx"),
        os.path.abspath(os.path.join(backend_dir, "..", "data", "Cycle_Planning_Data.xlsx")),
        os.path.abspath(os.path.join(backend_dir, "..", "Cycle_Planning_Data.xlsx")),
        os.path.join(os.path.expanduser("~"), "Downloads", "Cycle_Planning_Data.xlsx"),
        r"C:\Users\manya\Downloads\Cycle_Planning_Data.xlsx",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c

    # Return standard container path if in Linux/Docker environment, else backend data path
    if os.path.exists("/app/data"):
        return "/app/data/Cycle_Planning_Data.xlsx"
    return os.path.join(backend_dir, "data", "Cycle_Planning_Data.xlsx")

def load_cycle_planning_workbook(file_path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """
    Reads the Golden Cycle Planning Excel workbook into structured sheet data:
    {
        sheet_name: {
            "columns": [...],
            "records": [...]
        }
    }
    Raises FileNotFoundError with explicit diagnostic instructions if the workbook is missing.
    """
    resolved_path = file_path or get_cycle_planning_workbook_path()
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(
            f"Cycle Planning workbook required but not found at '{resolved_path}'. "
            "Configure CYCLE_PLANNING_WORKBOOK_PATH environment variable or place Cycle_Planning_Data.xlsx in /app/data/ or backend/data/."
        )

    excel_file = pd.ExcelFile(resolved_path)
    sheet_data = {}
    for sheet_name in excel_file.sheet_names:
        df = pd.read_excel(resolved_path, sheet_name=sheet_name)
        sheet_data[sheet_name] = {
            "columns": list(df.columns),
            "records": df.to_dict(orient="records")
        }
    return sheet_data
