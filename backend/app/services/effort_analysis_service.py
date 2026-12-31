"""
Effort Analysis & Historical Benchmark Service
Parses uploaded historical ticket spreadsheets (.xlsx, .xls, .csv, .tsv),
calculates exact human completion time from start_date -> complete_date,
and compares it against tickets actually solved by the AMS Agent in Jira.
"""

import os
import re
import json
import uuid
import hashlib
import logging
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Set, Tuple
import pandas as pd

from app.services.sheet_parser_service import sheet_parser_service
from app.services import agent_run_store as run_store
from app.services.benchmark_capability_engine import benchmark_capability_engine
from app.services.benchmark_analytics_service import benchmark_analytics_service
from app.services.prediction_engine_service import prediction_engine_service
from app.models.effort_benchmark_models import MeasurementSource
from app.core.tenant_context import PerTenant, current_tenant
from app.core.company_files import company_path

logger = logging.getLogger("nexusops.effort_analysis")

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
DEFAULT_BENCHMARK_STORE_FILE = os.path.join(DATA_DIR, "effort_benchmarks.json")
BENCHMARK_STORE_FILE = DEFAULT_BENCHMARK_STORE_FILE

# Flexible column aliases (lowercased, normalized)
COLUMN_ALIASES = {
    "ticket_id": [
        "ticket_id", "issue_key", "key", "id", "ticket", "issue_id", "case_number",
        "ticket_no", "ticket_number", "incident_id", "incident_number", "number", "reference"
    ],
    "title": ["title", "summary", "subject", "issue_summary", "name", "ticket_title", "short_description"],
    "description": ["description", "details", "body", "issue_description", "notes"],
    "start_date": [
        "start_date", "created_at", "created", "created_date", "create_date", "created_on",
        "creation_date", "started_at", "open_date", "opened_at", "opened", "opened_date",
        "date_created", "date_opened", "start", "start_time", "logged_date", "reported_date", "submitted_date"
    ],
    "complete_date": [
        "complete_date", "completed_date", "resolved_at", "resolved_date", "resolve_date",
        "completed_at", "closed_at", "closed_date", "close_date", "closed", "end_date",
        "resolution_date", "resolved", "complete", "completed", "finish_date", "finished_at",
        "finished_date", "end_time", "date_closed", "date_resolved", "date_completed"
    ],
    "updated_date": ["updated", "updated_at", "updated_date", "last_updated", "modified_at", "modified_date"],
    "explicit_human_hours": ["human_effort_hours", "effort_hours", "hours_spent", "time_spent_hours", "actual_hours", "human_hours", "effort_hrs"],
    "explicit_human_minutes": ["human_effort_minutes", "effort_minutes", "time_spent_minutes", "actual_minutes", "human_minutes"],
    "priority": ["priority", "severity", "urgency"],
    "issue_type": ["issue_type", "type", "issuetype", "ticket_type"],
    "status": ["status", "state", "resolution_status"],
    "category": ["legacy_category", "category", "cluster_name", "sub_cluster_name", "component", "domain"]
}


def _normalize_col_name(col: str) -> str:
    return str(col).strip().lower().replace(" ", "_").replace("-", "_")


def _resolve_column_map(columns: List[str]) -> Dict[str, str]:
    """Maps canonical field names to actual spreadsheet column names."""
    norm_to_actual = {_normalize_col_name(c): c for c in columns}
    resolved: Dict[str, str] = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in norm_to_actual:
                resolved[canonical] = norm_to_actual[alias]
                break
    return resolved


def _parse_datetime(val: Any) -> Optional[datetime]:
    """Safely parses spreadsheet date strings or timestamps into UTC datetime."""
    if val is None or val == "" or (isinstance(val, float) and pd.isna(val)):
        return None
    try:
        ts = pd.to_datetime(val, errors="coerce", utc=True)
        if pd.isna(ts):
            return None
        return ts.to_pydatetime()
    except Exception:
        return None


class EffortAnalysisService:
    """
    Computes exact human completion effort from uploaded spreadsheets (complete_date - start_date)
    and compares it against Jira tickets actually solved by the AMS Agent.
    """

    def __init__(self):
        self._datasets: Dict[str, Dict[str, Any]] = {}
        self._load_store()

    def _load_store(self) -> None:
        if BENCHMARK_STORE_FILE == DEFAULT_BENCHMARK_STORE_FILE:
            try:
                from sqlalchemy import select
                from app.db.session import SyncSessionLocal
                from app.models.db_models import BenchmarkDatasetRecord

                with SyncSessionLocal() as session:
                    rows = session.execute(select(BenchmarkDatasetRecord)).scalars().all()
                    if not rows and os.path.exists(company_path(DEFAULT_BENCHMARK_STORE_FILE)):
                        from app.db.json_state_migration import migrate_json_state_to_db
                        migrate_json_state_to_db(benchmarks_path=DEFAULT_BENCHMARK_STORE_FILE)
                        rows = session.execute(select(BenchmarkDatasetRecord)).scalars().all()
                    self._datasets = {r.id: (r.dataset_payload or {}) for r in rows}
                    return
            except Exception as e:
                logger.debug(f"[EffortAnalysis] PostgreSQL load fallback: {e}")

        if os.path.exists(company_path(BENCHMARK_STORE_FILE)):
            try:
                with open(company_path(BENCHMARK_STORE_FILE), "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        self._datasets = data
                        logger.info(f"[EffortAnalysis] Loaded {len(self._datasets)} historical benchmark datasets from disk.")
            except Exception as e:
                logger.warning(f"[EffortAnalysis] Could not load benchmark store: {e}")

    def _save_store(self) -> None:
        if BENCHMARK_STORE_FILE == DEFAULT_BENCHMARK_STORE_FILE:
            try:
                from sqlalchemy import delete
                from app.db.session import SyncSessionLocal
                from app.models.db_models import BenchmarkDatasetRecord, Tenant, utc_now

                with SyncSessionLocal() as session:
                    keep_ids = []
                    for ds_id, ds in self._datasets.items():
                        keep_ids.append(ds_id)
                        tid = ds.get("tenant_id", "tenant_default") or "tenant_default"
                        if not session.get(Tenant, tid):
                            session.add(Tenant(id=tid, name="Default Organization", slug=tid.replace("tenant_", "") or "default"))
                            session.flush()
                        fhash = str(ds.get("file_hash") or ds_id)
                        rec = session.get(BenchmarkDatasetRecord, ds_id)
                        if rec:
                            rec.dataset_name = str(ds.get("dataset_name") or ds.get("filename") or ds_id)
                            rec.filename = str(ds.get("filename") or f"{ds_id}.xlsx")
                            rec.file_hash = fhash
                            rec.total_tickets = int(ds.get("total_tickets") or 0)
                            rec.analysis_status = str(ds.get("analysis_status") or "COMPLETED")
                            rec.dataset_payload = ds
                            rec.updated_at = utc_now()
                        else:
                            session.add(BenchmarkDatasetRecord(
                                id=ds_id,
                                tenant_id=tid,
                                dataset_name=str(ds.get("dataset_name") or ds.get("filename") or ds_id),
                                filename=str(ds.get("filename") or f"{ds_id}.xlsx"),
                                file_hash=fhash,
                                source=str(ds.get("source") or "EXCEL_UPLOAD"),
                                total_tickets=int(ds.get("total_tickets") or 0),
                                analysis_status=str(ds.get("analysis_status") or "COMPLETED"),
                                uploaded_by=str(ds.get("uploaded_by") or "system"),
                                dataset_payload=ds,
                                created_at=utc_now(),
                                updated_at=utc_now(),
                            ))
                    if keep_ids:
                        session.execute(delete(BenchmarkDatasetRecord).where(BenchmarkDatasetRecord.id.notin_(keep_ids)))
                    else:
                        session.execute(delete(BenchmarkDatasetRecord))
                    session.commit()
                return
            except Exception as e:
                logger.debug(f"[EffortAnalysis] PostgreSQL save fallback: {e}")

        store_dir = os.path.dirname(company_path(BENCHMARK_STORE_FILE)) or DATA_DIR
        os.makedirs(store_dir, exist_ok=True)
        tmp = f"{company_path(BENCHMARK_STORE_FILE)}.tmp.{os.getpid()}"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._datasets, f, indent=2, default=str)
            os.replace(tmp, company_path(BENCHMARK_STORE_FILE))
        except Exception as e:
            logger.warning(f"[EffortAnalysis] Failed to persist benchmark store: {e}")
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception as _exc:
                    logger.debug("Non-fatal exception ignored in %s:%s: %s", 'app/services/effort_analysis_service.py', 188, _exc)

    def ingest_and_analyze_upload(
        self,
        raw_bytes: bytes,
        filename: str,
        uploaded_by: str = "system",
        tenant_id: Optional[str] = None,
        max_rows: int = 2000
    ) -> Dict[str, Any]:
        """
        Parses an uploaded Excel/CSV file, deduplicates by SHA-256 hash per tenant,
        computes exact Human Resolution Duration (complete_date - start_date) vs.
        explicit Human Active Effort, and runs deterministic Capability Assessments.
        """
        tenant_id = tenant_id or current_tenant()
        file_hash = hashlib.sha256(raw_bytes).hexdigest()
        for existing in self._datasets.values():
            if existing.get("file_hash") == file_hash and existing.get("tenant_id", "tenant_default") == tenant_id:
                logger.info(f"[EffortAnalysis] Deduplicated upload '{filename}' -> returning existing {existing['dataset_id']}")
                self._ensure_capability_assessments(existing)
                return existing

        parsed = sheet_parser_service.parse_sheet_bytes(raw_bytes, filename)
        if not parsed.get("success"):
            raise ValueError(parsed.get("error", "Failed to parse uploaded file."))

        records = parsed.get("records", [])
        columns = parsed.get("columns", [])

        # If workbook has multiple sheets, pick the sheet with the most rows if primary sheet is small/empty
        sheet_data = parsed.get("sheet_data") or {}
        if len(sheet_data) > 1:
            best_sheet = max(sheet_data.values(), key=lambda s: s.get("total_rows", 0))
            if best_sheet.get("total_rows", 0) > len(records):
                records = best_sheet.get("records", [])
                columns = best_sheet.get("columns", [])

        if not records:
            raise ValueError(f"Uploaded file '{filename}' contains 0 ticket rows.")

        col_map = _resolve_column_map(columns)
        dataset_id = f"bench_{uuid.uuid4().hex[:10]}"

        analyzed_tickets: List[Dict[str, Any]] = []
        total_rows_in_file = len(records)

        for idx, row in enumerate(records[:max_rows]):
            raw_tid = row.get(col_map.get("ticket_id", ""), "")
            ticket_id = str(raw_tid).strip().upper() if raw_tid else f"HIST-{idx + 1:04d}"

            title = str(row.get(col_map.get("title", ""), "") or f"Historical Ticket {ticket_id}").strip()
            description = str(row.get(col_map.get("description", ""), "") or "").strip()
            priority = str(row.get(col_map.get("priority", ""), "") or "Medium").strip()
            issue_type = str(row.get(col_map.get("issue_type", ""), "") or "Task").strip()
            status = str(row.get(col_map.get("status", ""), "") or "Unknown").strip()
            category = str(row.get(col_map.get("category", ""), "") or "General").strip()

            start_dt = _parse_datetime(row.get(col_map.get("start_date", "")))
            complete_dt = _parse_datetime(row.get(col_map.get("complete_date", "")))

            # If complete_date is empty on a Resolved/Closed/Done ticket, fall back to updated_date
            if complete_dt is None and status.lower() in ("resolved", "done", "closed", "completed"):
                complete_dt = _parse_datetime(row.get(col_map.get("updated_date", "")))

            duration_minutes: Optional[float] = None
            duration_hours: Optional[float] = None
            duration_days: Optional[float] = None
            has_complete_dates = False

            if start_dt and complete_dt and complete_dt >= start_dt:
                diff_sec = (complete_dt - start_dt).total_seconds()
                duration_minutes = round(diff_sec / 60.0, 1)
                duration_hours = round(diff_sec / 3600.0, 2)
                duration_days = round(diff_sec / 86400.0, 2)
                has_complete_dates = True

            # Explicit Human Active Effort (only when explicitly provided in sheet)
            active_human_minutes: Optional[float] = None
            effort_provenance = MeasurementSource.HISTORICAL_DATASET.value if has_complete_dates else MeasurementSource.UNKNOWN.value
            raw_hrs = row.get(col_map.get("explicit_human_hours", ""))
            raw_mins = row.get(col_map.get("explicit_human_minutes", ""))
            try:
                if raw_hrs is not None and raw_hrs != "" and not pd.isna(raw_hrs) and float(raw_hrs) > 0:
                    active_human_minutes = round(float(raw_hrs) * 60.0, 1)
                    effort_provenance = MeasurementSource.HUMAN_REPORTED.value
                elif raw_mins is not None and raw_mins != "" and not pd.isna(raw_mins) and float(raw_mins) > 0:
                    active_human_minutes = round(float(raw_mins), 1)
                    effort_provenance = MeasurementSource.HUMAN_REPORTED.value
            except Exception:
                active_human_minutes = None

            t_item = {
                "ticket_id": ticket_id,
                "title": title,
                "description": description,
                "priority": priority,
                "issue_type": issue_type,
                "status": status,
                "category": category,
                "start_date": start_dt.isoformat() if start_dt else None,
                "complete_date": complete_dt.isoformat() if complete_dt else None,
                "has_complete_dates": has_complete_dates,
                "human_effort": {
                    "duration_minutes": duration_minutes,
                    "duration_hours": duration_hours,
                    "duration_days": duration_days,
                    "active_human_minutes": active_human_minutes,
                    "effort_data_type": (
                        "human_active_effort" if active_human_minutes is not None
                        else ("human_resolution_duration" if has_complete_dates else "unavailable")
                    ),
                    "provenance": effort_provenance
                }
            }
            t_item["capability_assessment"] = benchmark_capability_engine.assess_ticket(t_item).model_dump()
            analyzed_tickets.append(t_item)

        dataset = {
            "dataset_id": dataset_id,
            "tenant_id": tenant_id,
            "filename": filename,
            "file_hash": file_hash,
            "analysis_status": "COMPLETED",
            "uploaded_by": uploaded_by,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
            "total_rows_in_file": total_rows_in_file,
            "analyzed_count": len(analyzed_tickets),
            "detected_columns": col_map,
            "tickets": analyzed_tickets
        }
        dataset["summary"] = self._compute_human_summary(analyzed_tickets)

        # Run Predictive Benchmark Engine (non-destructive; never overwrites actuals)
        try:
            sync_runs = []
            for r in run_store.get_all_runs():
                dur_ms = r.get("duration_ms")
                dur_sec = round(float(dur_ms) / 1000.0, 2) if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None
                cls_data = r.get("classification") or {}
                sync_runs.append({
                    "ticket_id": str(r.get("ticket_id") or "").strip().upper(),
                    "summary": r.get("summary") or "",
                    "priority": r.get("priority") or "Medium",
                    "status": r.get("status"),
                    "specialist_agent": cls_data.get("specialist_agent") or "CoordinatorAgent",
                    "tier": cls_data.get("tier") or "L1",
                    "agent_duration_seconds": dur_sec,
                    "source": "agent_run_store",
                })
            pred_res = prediction_engine_service.predict_dataset(
                dataset_id=dataset_id,
                tickets=analyzed_tickets,
                all_datasets={**self._datasets, dataset_id: {"tenant_id": tenant_id, "tickets": analyzed_tickets, "uploaded_at": dataset["uploaded_at"]}},
                agent_benchmark={"solved_tickets": sync_runs, "all_runs": sync_runs},
                tenant_id=tenant_id,
            )
            dataset["prediction_summary"] = pred_res["summary"]
            dataset["prediction_models"] = pred_res["models"]
            dataset["prediction_engine_version"] = "2.4.0-gbdt"
        except Exception as pe:
            logger.warning(f"[EffortAnalysis] Predictive engine skipped on upload: {pe}")
            dataset["prediction_summary"] = {"error": str(pe)}

        self._datasets[dataset_id] = dataset
        self._save_store()
        logger.info(
            f"[EffortAnalysis] Ingested '{filename}' ({len(analyzed_tickets)} tickets, "
            f"{dataset['summary']['tickets_with_dates']} with start+complete dates) as {dataset_id}"
        )
        return dataset

    def _compute_human_summary(self, tickets: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Computes exact human completion statistics strictly from tickets with valid start & end dates."""
        with_dates = [t for t in tickets if t.get("has_complete_dates")]
        durations_min = sorted([t["human_effort"]["duration_minutes"] for t in with_dates])
        durations_hrs = sorted([t["human_effort"]["duration_hours"] for t in with_dates])

        if durations_min:
            n = len(durations_min)
            avg_min = round(sum(durations_min) / n, 1)
            avg_hrs = round(sum(durations_hrs) / n, 2)
            mid = n // 2
            median_hrs = round(
                durations_hrs[mid] if n % 2 != 0 else (durations_hrs[mid - 1] + durations_hrs[mid]) / 2.0,
                2
            )
            min_hrs = durations_hrs[0]
            max_hrs = durations_hrs[-1]
            total_hrs = round(sum(durations_hrs), 2)
        else:
            avg_min = None
            avg_hrs = None
            median_hrs = None
            min_hrs = None
            max_hrs = None
            total_hrs = 0.0

        # Category breakdown (only averaging over tickets that have complete dates)
        cat_stats: Dict[str, Dict[str, Any]] = {}
        for t in tickets:
            cat = t.get("category") or "General"
            if cat not in cat_stats:
                cat_stats[cat] = {"category": cat, "total_count": 0, "with_dates_count": 0, "total_hours": 0.0}
            cat_stats[cat]["total_count"] += 1
            if t.get("has_complete_dates"):
                cat_stats[cat]["with_dates_count"] += 1
                cat_stats[cat]["total_hours"] += t["human_effort"]["duration_hours"]

        category_breakdown = sorted(
            [
                {
                    "category": v["category"],
                    "total_count": v["total_count"],
                    "with_dates_count": v["with_dates_count"],
                    "avg_human_hours": round(v["total_hours"] / v["with_dates_count"], 2) if v["with_dates_count"] > 0 else None
                }
                for v in cat_stats.values()
                if v["with_dates_count"] > 0
            ],
            key=lambda x: x["with_dates_count"],
            reverse=True
        )[:8]

        return {
            "total_tickets": len(tickets),
            "tickets_with_dates": len(with_dates),
            "tickets_missing_dates": len(tickets) - len(with_dates),
            "avg_human_minutes": avg_min,
            "avg_human_hours": avg_hrs,
            "median_human_hours": median_hrs,
            "min_human_hours": min_hrs,
            "max_human_hours": max_hrs,
            "total_human_hours": total_hrs,
            "category_breakdown": category_breakdown
        }

    async def get_actual_agent_solved_benchmark(self) -> Dict[str, Any]:
        """
        Fetches ONLY tickets actually solved by the AMS Agent in Jira / agent_run_store / DB.
        Never fabricates or estimates agent execution times.
        """
        solved_map: Dict[str, Dict[str, Any]] = {}

        # 1. Collect real runs from agent_run_store
        for r in run_store.get_all_runs():
            tid = str(r.get("ticket_id") or "").strip().upper()
            st = str(r.get("status") or "").lower()
            if not tid:
                continue
            if st in ("completed", "resolved", "success", "executed_verified"):
                dur_ms = r.get("duration_ms")
                dur_sec = round(float(dur_ms) / 1000.0, 2) if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None
                cls_data = r.get("classification") or {}
                solved_map[tid] = {
                    "ticket_id": tid,
                    "summary": r.get("summary") or tid,
                    "priority": r.get("priority") or "Medium",
                    "status": r.get("status"),
                    "specialist_agent": cls_data.get("specialist_agent") or "CoordinatorAgent",
                    "tier": cls_data.get("tier") or "L1",
                    "steps_count": len(r.get("steps") or []),
                    "agent_duration_ms": dur_ms if isinstance(dur_ms, (int, float)) and dur_ms > 0 else None,
                    "agent_duration_seconds": dur_sec,
                    "agent_duration_minutes": round(dur_sec / 60.0, 4) if dur_sec is not None else None,
                    "source": "agent_run_store"
                }

        # 2. Collect real solved Jira tickets and AgentRuns from PostgreSQL
        import sys
        if "pytest" not in sys.modules:
            try:
                from sqlalchemy import select
                from app.db.session import AsyncSessionLocal
                from app.models.db_models import Ticket, AgentRun

                async with AsyncSessionLocal() as db:
                    runs = (await db.execute(select(AgentRun))).scalars().all()
                    for ar in runs:
                        tid = str(ar.ticket_id or "").strip().upper()
                        if not tid:
                            continue
                        st = str(ar.status or "").lower()
                        if st in ("completed", "resolved", "success"):
                            dur_sec = None
                            if ar.started_at and ar.completed_at and ar.completed_at >= ar.started_at:
                                dur_sec = round((ar.completed_at - ar.started_at).total_seconds(), 2)
                            if tid not in solved_map or solved_map[tid]["agent_duration_seconds"] is None:
                                solved_map[tid] = {
                                    "ticket_id": tid,
                                    "summary": ar.summary or tid,
                                    "priority": ar.priority or "Medium",
                                    "status": ar.status,
                                    "specialist_agent": ar.tool_used or "CoordinatorAgent",
                                    "tier": "L1",
                                    "steps_count": 0,
                                    "agent_duration_ms": round(dur_sec * 1000.0, 1) if dur_sec is not None else None,
                                    "agent_duration_seconds": dur_sec,
                                    "agent_duration_minutes": round(dur_sec / 60.0, 4) if dur_sec is not None else None,
                                    "source": "db_agent_run"
                                }

                    tickets = (await db.execute(select(Ticket))).scalars().all()
                    for t in tickets:
                        is_resolved = (
                            str(t.status or "") in ("Resolved", "Done", "Closed")
                            or (t.salesforce_case_id and str(t.salesforce_case_id).startswith("500"))
                        )
                        if not is_resolved:
                            continue
                        tid = str(t.id).strip().upper()
                        jira_cycle_min = None
                        if t.jira_created_at and t.jira_updated_at and t.jira_updated_at >= t.jira_created_at:
                            jira_cycle_min = round((t.jira_updated_at - t.jira_created_at).total_seconds() / 60.0, 2)

                        if tid in solved_map:
                            solved_map[tid]["summary"] = t.summary or solved_map[tid]["summary"]
                            solved_map[tid]["description"] = t.description or ""
                            solved_map[tid]["jira_status"] = t.status
                            solved_map[tid]["priority"] = t.priority or solved_map[tid]["priority"]
                            solved_map[tid]["jira_cycle_minutes"] = jira_cycle_min
                            solved_map[tid]["salesforce_case_id"] = t.salesforce_case_id
                        else:
                            solved_map[tid] = {
                                "ticket_id": tid,
                                "summary": t.summary or tid,
                                "description": t.description or "",
                                "priority": t.priority or "Medium",
                                "status": t.status,
                                "jira_status": t.status,
                                "specialist_agent": "AMS Agent",
                                "tier": "L1/L2",
                                "steps_count": None,
                                "agent_duration_ms": None,
                                "agent_duration_seconds": None,
                                "agent_duration_minutes": None,
                                "jira_cycle_minutes": jira_cycle_min,
                                "salesforce_case_id": t.salesforce_case_id,
                                "source": "jira_resolved_ticket"
                            }
            except Exception as e:
                logger.debug(f"[EffortAnalysis] DB lookup skipped or unavailable: {e}")

        solved_list = sorted(solved_map.values(), key=lambda x: x["ticket_id"])
        timed_runs = [s for s in solved_list if s.get("agent_duration_seconds") is not None]

        if timed_runs:
            secs = sorted([s["agent_duration_seconds"] for s in timed_runs])
            avg_sec = round(sum(secs) / len(secs), 2)
            avg_min = round(avg_sec / 60.0, 4)
            mid = len(secs) // 2
            median_sec = round(secs[mid] if len(secs) % 2 != 0 else (secs[mid - 1] + secs[mid]) / 2.0, 2)
        else:
            avg_sec = None
            avg_min = None
            median_sec = None

        return {
            "total_solved_jira_tickets": len(solved_list),
            "timed_agent_runs_count": len(timed_runs),
            "avg_agent_duration_seconds": avg_sec,
            "avg_agent_duration_minutes": avg_min,
            "median_agent_duration_seconds": median_sec,
            "solved_tickets": solved_list
        }

    def compute_human_vs_agent_comparison(
        self,
        human_summary: Dict[str, Any],
        agent_benchmark: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Compares the uploaded historical Human average completion time (start -> end date)
        against the actual AMS Agent average execution time on solved Jira tickets.
        """
        avg_human_min = human_summary.get("avg_human_minutes")
        avg_human_hrs = human_summary.get("avg_human_hours")
        avg_agent_sec = agent_benchmark.get("avg_agent_duration_seconds")
        avg_agent_min = agent_benchmark.get("avg_agent_duration_minutes")

        if avg_human_min is not None and avg_human_min > 0 and avg_agent_min is not None:
            saved_min = round(max(0.0, avg_human_min - avg_agent_min), 1)
            saved_hrs = round(saved_min / 60.0, 2)
            efficiency_gain_pct = round((saved_min / avg_human_min) * 100.0, 1)
            speedup_factor = round(avg_human_min / max(0.0001, avg_agent_min), 1)
            can_compare = True
        else:
            saved_min = None
            saved_hrs = None
            efficiency_gain_pct = None
            speedup_factor = None
            can_compare = False

        return {
            "can_compare": can_compare,
            "avg_human_hours": avg_human_hrs,
            "avg_human_minutes": avg_human_min,
            "avg_agent_seconds": avg_agent_sec,
            "avg_agent_minutes": avg_agent_min,
            "time_saved_minutes": saved_min,
            "time_saved_hours": saved_hrs,
            "efficiency_gain_pct": efficiency_gain_pct,
            "speedup_factor": speedup_factor
        }

    @staticmethod
    def _tokenize_ticket_text(text: str) -> Set[str]:
        """Extracts normalized domain tokens for ticket similarity matching."""
        stopwords = {
            "the", "and", "for", "with", "in", "to", "of", "a", "an", "is", "on",
            "from", "by", "when", "not", "be", "as", "it", "this", "that", "are",
            "was", "were", "has", "have", "had", "can", "could", "will", "would",
            "should", "request", "jira", "service", "ticket", "issue", "please",
            "unable", "cannot", "using", "into", "new", "after", "before"
        }
        synonyms = {
            "forgot": "reset",
            "unlock": "reset",
            "passwd": "password",
            "pwd": "password",
            "modify": "update",
            "edit": "update",
            "change": "update",
            "changed": "update",
            "add": "create",
            "adding": "create",
            "created": "create",
            "err": "error",
            "exception": "error",
            "fail": "error",
            "failed": "error",
            "failure": "error",
            "acct": "account",
            "perm": "permission",
            "perms": "permission",
            "permissions": "permission",
            "usr": "user",
            "users": "user",
            "records": "record",
            "fields": "field",
            "objects": "object",
            "cases": "case",
            "contacts": "contact",
            "reactivate": "activate"
        }
        raw_tokens = re.findall(r"[a-z0-9_]+", (text or "").lower())
        tokens: Set[str] = set()
        for tok in raw_tokens:
            if len(tok) < 2 or tok in stopwords:
                continue
            tokens.add(synonyms.get(tok, tok))
        return tokens

    @classmethod
    def _compute_ticket_similarity(
        cls,
        jira_ticket: Dict[str, Any],
        excel_ticket: Dict[str, Any]
    ) -> Tuple[float, List[str]]:
        """Computes transparent keyword/domain similarity (0.0-1.0) between a Jira ticket and an Excel row."""
        if jira_ticket.get("ticket_id") and jira_ticket["ticket_id"] == excel_ticket.get("ticket_id"):
            return 1.0, ["exact_ticket_id"]

        jira_text = f"{jira_ticket.get('summary', '')} {jira_ticket.get('description', '')}"
        excel_text = f"{excel_ticket.get('title', '')} {excel_ticket.get('description', '')} {excel_ticket.get('category', '')}"

        j_tokens = cls._tokenize_ticket_text(jira_text)
        e_tokens = cls._tokenize_ticket_text(excel_text)

        if not j_tokens or not e_tokens:
            return 0.0, []

        overlap = sorted(j_tokens & e_tokens)
        if not overlap:
            return 0.0, []

        jaccard = len(overlap) / len(j_tokens | e_tokens)
        containment = len(overlap) / min(len(j_tokens), len(e_tokens))
        score = 0.40 * jaccard + 0.60 * containment

        # Small boost if priority matches
        if str(jira_ticket.get("priority", "")).lower() == str(excel_ticket.get("priority", "")).lower():
            score += 0.04

        return round(min(0.99, score), 2), overlap

    async def match_jira_tickets_with_excel(
        self,
        dataset_id: str,
        agent_benchmark: Optional[Dict[str, Any]] = None,
        min_similarity: float = 0.15,
        top_k: int = 5
    ) -> Dict[str, Any]:
        """
        Analyzes each solved Jira ticket, finds similar historical tickets in the uploaded
        Excel dataset, and compares the agent's actual solve time against the human effort
        of those similar tickets.
        """
        ds = self._datasets.get(dataset_id)
        if not ds:
            raise ValueError(f"Dataset '{dataset_id}' not found.")

        if agent_benchmark is None:
            agent_benchmark = await self.get_actual_agent_solved_benchmark()

        solved_jira = agent_benchmark.get("solved_tickets") or []
        excel_tickets = ds.get("tickets") or []
        # Prefer Excel tickets with complete dates for human time comparison
        timed_excel = [t for t in excel_tickets if t.get("has_complete_dates")]
        candidate_pool = timed_excel if timed_excel else excel_tickets

        jira_matches: List[Dict[str, Any]] = []
        matched_human_avgs_min: List[float] = []
        matched_agent_durs_min: List[float] = []

        for jt in solved_jira:
            scored: List[Tuple[float, List[str], Dict[str, Any]]] = []
            for et in candidate_pool:
                sim, terms = self._compute_ticket_similarity(jt, et)
                if sim >= min_similarity:
                    scored.append((sim, terms, et))

            scored.sort(key=lambda x: x[0], reverse=True)
            top_matches = scored[:top_k]

            similar_items = []
            valid_human_mins = []
            valid_human_hrs = []

            for sim, terms, et in top_matches:
                h_hrs = et.get("human_effort", {}).get("duration_hours")
                h_min = et.get("human_effort", {}).get("duration_minutes")
                if h_min is not None:
                    valid_human_mins.append(h_min)
                    valid_human_hrs.append(h_hrs)

                similar_items.append({
                    "excel_ticket_id": et.get("ticket_id"),
                    "excel_title": et.get("title"),
                    "excel_category": et.get("category"),
                    "excel_priority": et.get("priority"),
                    "start_date": et.get("start_date"),
                    "complete_date": et.get("complete_date"),
                    "has_complete_dates": et.get("has_complete_dates"),
                    "duration_hours": h_hrs,
                    "duration_minutes": h_min,
                    "similarity_score": sim,
                    "similarity_pct": round(sim * 100),
                    "matched_terms": terms
                })

            sim_human_avg_hrs = round(sum(valid_human_hrs) / len(valid_human_hrs), 2) if valid_human_hrs else None
            sim_human_avg_min = round(sum(valid_human_mins) / len(valid_human_mins), 1) if valid_human_mins else None

            agent_sec = jt.get("agent_duration_seconds")
            agent_min = jt.get("agent_duration_minutes")

            time_saved_min = None
            time_saved_hrs = None
            efficiency_gain_pct = None
            speedup_factor = None

            if sim_human_avg_min is not None and sim_human_avg_min > 0 and agent_min is not None:
                time_saved_min = round(max(0.0, sim_human_avg_min - agent_min), 1)
                time_saved_hrs = round(time_saved_min / 60.0, 2)
                efficiency_gain_pct = round((time_saved_min / sim_human_avg_min) * 100.0, 1)
                speedup_factor = round(sim_human_avg_min / max(0.0001, agent_min), 1)
                matched_human_avgs_min.append(sim_human_avg_min)
                matched_agent_durs_min.append(agent_min)
            elif sim_human_avg_min is not None:
                matched_human_avgs_min.append(sim_human_avg_min)

            jira_matches.append({
                "jira_ticket_id": jt.get("ticket_id"),
                "jira_summary": jt.get("summary"),
                "jira_status": jt.get("jira_status") or jt.get("status"),
                "jira_priority": jt.get("priority"),
                "specialist_agent": jt.get("specialist_agent"),
                "tier": jt.get("tier"),
                "agent_duration_seconds": agent_sec,
                "agent_duration_minutes": agent_min,
                "similar_matches_count": len(similar_items),
                "similar_excel_tickets": similar_items,
                "similar_human_avg_hours": sim_human_avg_hrs,
                "similar_human_avg_minutes": sim_human_avg_min,
                "time_saved_minutes": time_saved_min,
                "time_saved_hours": time_saved_hrs,
                "efficiency_gain_pct": efficiency_gain_pct,
                "speedup_factor": speedup_factor
            })

        with_matches = [m for m in jira_matches if m["similar_matches_count"] > 0]
        matched_human_avg_min = round(sum(matched_human_avgs_min) / len(matched_human_avgs_min), 1) if matched_human_avgs_min else None
        matched_human_avg_hrs = round(matched_human_avg_min / 60.0, 2) if matched_human_avg_min is not None else None
        matched_agent_avg_min = round(sum(matched_agent_durs_min) / len(matched_agent_durs_min), 4) if matched_agent_durs_min else None
        matched_agent_avg_sec = round(matched_agent_avg_min * 60.0, 2) if matched_agent_avg_min is not None else None

        can_compare_matched = (
            matched_human_avg_min is not None
            and matched_human_avg_min > 0
            and matched_agent_avg_min is not None
        )
        if can_compare_matched:
            m_saved_min = round(max(0.0, matched_human_avg_min - matched_agent_avg_min), 1)
            m_saved_hrs = round(m_saved_min / 60.0, 2)
            m_eff_pct = round((m_saved_min / matched_human_avg_min) * 100.0, 1)
            m_speedup = round(matched_human_avg_min / max(0.0001, matched_agent_avg_min), 1)
        else:
            m_saved_min = None
            m_saved_hrs = None
            m_eff_pct = None
            m_speedup = None

        return {
            "dataset_id": dataset_id,
            "matched_summary": {
                "jira_tickets_analyzed": len(solved_jira),
                "jira_tickets_with_matches": len(with_matches),
                "can_compare": can_compare_matched,
                "matched_human_avg_hours": matched_human_avg_hrs,
                "matched_human_avg_minutes": matched_human_avg_min,
                "matched_agent_avg_seconds": matched_agent_avg_sec,
                "matched_agent_avg_minutes": matched_agent_avg_min,
                "matched_time_saved_hours": m_saved_hrs,
                "matched_time_saved_minutes": m_saved_min,
                "matched_efficiency_gain_pct": m_eff_pct,
                "matched_speedup_factor": m_speedup
            },
            "jira_matches": jira_matches
        }

    def _ensure_capability_assessments(self, ds: Dict[str, Any]) -> None:
        """Backfills deterministic CapabilityAssessments on legacy datasets uploaded before v2."""
        changed = False
        for t in ds.get("tickets", []):
            if not t.get("capability_assessment"):
                t["capability_assessment"] = benchmark_capability_engine.assess_ticket(t).model_dump()
                changed = True
        if changed:
            self._save_store()

    async def get_overview_v2(
        self,
        dataset_id: str,
        tenant_id: Optional[str] = None,
        filters: Optional[Dict[str, Optional[str]]] = None
    ) -> Dict[str, Any]:
        """
        Builds the complete Effort Benchmark 2.0 4-tab payload for a dataset
        with consistent filtering, provenance, and real execution telemetry.
        """
        tenant_id = tenant_id or current_tenant()
        ds = self.get_dataset(dataset_id, tenant_id=tenant_id)
        if not ds:
            raise ValueError(f"Dataset '{dataset_id}' not found.")

        self._ensure_capability_assessments(ds)
        agent_benchmark = await self.get_actual_agent_solved_benchmark()

        # Lazily run or refresh predictions if missing or outdated on dataset
        tickets_list = ds.get("tickets", [])
        if tickets_list and (
            not ds.get("prediction_summary")
            or not tickets_list[0].get("predictions")
            or ds.get("prediction_engine_version") != "2.4.0-gbdt"
        ):
            try:
                pred_res = prediction_engine_service.predict_dataset(
                    dataset_id=dataset_id,
                    tickets=tickets_list,
                    all_datasets=self._datasets,
                    agent_benchmark=agent_benchmark,
                    tenant_id=tenant_id,
                )
                ds["prediction_summary"] = pred_res["summary"]
                ds["prediction_models"] = pred_res["models"]
                ds["prediction_engine_version"] = "2.4.0-gbdt"
                self._save_store()
            except Exception as pe:
                logger.warning(f"[EffortAnalysis] Lazy predictive backfill failed: {pe}")

        # Enrich all tickets with real execution records before filtering
        all_enriched = benchmark_analytics_service.build_execution_records(
            tickets_list, agent_benchmark
        )

        f = filters or {}
        filtered = benchmark_analytics_service.apply_filters(
            all_enriched,
            cluster=f.get("cluster"),
            subtype=f.get("subtype"),
            priority=f.get("priority"),
            capability_category=f.get("capability_category"),
            tier=f.get("tier"),
            outcome=f.get("outcome"),
            status=f.get("status"),
            search=f.get("search")
        )

        # Available filter options from full dataset
        clusters = sorted({(t.get("capability_assessment") or {}).get("cluster_name", "") for t in all_enriched if (t.get("capability_assessment") or {}).get("cluster_name")})
        priorities = sorted({str(t.get("priority") or "") for t in all_enriched if t.get("priority")})
        tiers = sorted({(t.get("capability_assessment") or {}).get("governance_tier", "") for t in all_enriched if (t.get("capability_assessment") or {}).get("governance_tier")})

        similarity_analysis = await self.match_jira_tickets_with_excel(
            dataset_id=dataset_id,
            agent_benchmark=agent_benchmark
        )

        # Build projected comparisons strictly from predicted values (never mixed with realized savings)
        projected_rows = []
        for t in filtered:
            preds = t.get("predictions") or {}
            he = t.get("human_effort") or {}
            ph = preds.get("predicted_human_active_effort_minutes")
            pa = preds.get("predicted_agent_execution_minutes")
            ah = he.get("active_human_minutes")
            eff_h = ah if ah is not None else ph
            if eff_h is not None and pa is not None:
                projected_rows.append({
                    "ticket_id": t.get("ticket_id"),
                    "title": t.get("title"),
                    "human_effort_minutes": eff_h,
                    "human_provenance": "HUMAN_REPORTED" if ah is not None else "PREDICTED",
                    "predicted_agent_minutes": pa,
                    "agent_provenance": "PREDICTED",
                    "projected_difference_minutes": round(eff_h - pa, 2),
                    "human_confidence": (preds.get("human_effort_prediction") or {}).get("confidence"),
                    "agent_confidence": (preds.get("agent_execution_prediction") or {}).get("confidence"),
                    "is_projected_estimate": True,
                })

        accuracy_report = prediction_engine_service.get_accuracy_report(
            tenant_id=tenant_id, dataset_id=dataset_id
        )

        return {
            "dataset_id": dataset_id,
            "filename": ds.get("filename"),
            "uploaded_by": ds.get("uploaded_by"),
            "uploaded_at": ds.get("uploaded_at"),
            "analysis_status": ds.get("analysis_status", "COMPLETED"),
            "detected_columns": ds.get("detected_columns", {}),
            "total_tickets_in_dataset": len(all_enriched),
            "filtered_tickets_count": len(filtered),
            "filter_options": {
                "clusters": clusters,
                "priorities": priorities,
                "tiers": tiers
            },
            "human_summary": ds.get("summary", {}),
            "actual_ai_performance": benchmark_analytics_service.compute_actual_ai_performance(filtered, agent_benchmark),
            "capability_coverage": benchmark_analytics_service.compute_capability_coverage(filtered),
            "human_vs_ai_comparison": benchmark_analytics_service.compute_human_vs_ai_comparison(filtered, agent_benchmark, similarity_analysis),
            "automation_opportunity": benchmark_analytics_service.compute_automation_opportunity(filtered),
            "predictive_analytics": {
                "summary": ds.get("prediction_summary", {}),
                "models": ds.get("prediction_models", {}),
                "accuracy": accuracy_report,
                "projected_comparisons": projected_rows[:100],
            },
            "tickets_preview": filtered[:200]
        }

    async def get_ticket_drilldown(
        self,
        dataset_id: str,
        ticket_id: str,
        tenant_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Returns complete Effort Benchmark 2.0 drill-down for a single ticket."""
        tenant_id = tenant_id or current_tenant()
        ds = self.get_dataset(dataset_id, tenant_id=tenant_id)
        if not ds:
            return None
        self._ensure_capability_assessments(ds)
        clean_tid = ticket_id.strip().upper()
        target = next((t for t in ds.get("tickets", []) if t.get("ticket_id") == clean_tid), None)
        if not target:
            return None
        agent_benchmark = await self.get_actual_agent_solved_benchmark()
        enriched = benchmark_analytics_service.build_execution_records([target], agent_benchmark)[0]
        return enriched

    def list_datasets(self, tenant_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns metadata and summaries for all uploaded benchmark datasets for a tenant."""
        tenant_id = tenant_id or current_tenant()
        items = []
        for ds_id, ds in self._datasets.items():
            ds_tenant = ds.get("tenant_id", "tenant_default")
            if tenant_id != "tenant_default" and ds_tenant != tenant_id:
                continue
            items.append({
                "dataset_id": ds_id,
                "tenant_id": ds_tenant,
                "filename": ds.get("filename"),
                "file_hash": ds.get("file_hash"),
                "analysis_status": ds.get("analysis_status", "COMPLETED"),
                "uploaded_by": ds.get("uploaded_by"),
                "uploaded_at": ds.get("uploaded_at"),
                "total_rows_in_file": ds.get("total_rows_in_file", 0),
                "analyzed_count": ds.get("analyzed_count", 0),
                "summary": ds.get("summary", {})
            })
        items.sort(key=lambda x: x.get("uploaded_at") or "", reverse=True)
        return items

    def get_dataset(self, dataset_id: str, tenant_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        tenant_id = tenant_id or current_tenant()
        ds = self._datasets.get(dataset_id)
        if not ds:
            return None
        ds_tenant = ds.get("tenant_id", "tenant_default")
        if tenant_id != "tenant_default" and ds_tenant != tenant_id:
            return None
        return ds

    def delete_dataset(self, dataset_id: str, tenant_id: Optional[str] = None) -> bool:
        tenant_id = tenant_id or current_tenant()
        ds = self.get_dataset(dataset_id, tenant_id=tenant_id)
        if not ds:
            return False
        del self._datasets[dataset_id]
        self._save_store()
        return True


effort_analysis_service = PerTenant(EffortAnalysisService)
