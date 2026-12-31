"""
Idempotent migration from legacy JSON state files into PostgreSQL tables.
Can be run at startup or standalone (`python -m app.db.json_state_migration`).
"""
import json
import logging
import os
import time
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.tenant_context import is_default_tenant
from app.db.session import SyncSessionLocal
from app.models.db_models import (
    AgentRunStateRecord,
    AppNotificationRecord,
    ApprovalStateRecord,
    ApprovalUsedHashRecord,
    BenchmarkDatasetRecord,
    EpisodicTrajectoryRecord,
    ExecutionUndoLogRecord,
    PredictionModelMetadataRecord,
    PredictionRecord,
    RunbookToolRegistryRecord,
    Tenant,
    utc_now,
)

logger = logging.getLogger("db.json_state_migration")

DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data"))
APP_DATA_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))


def _ensure_tenant(session, tenant_id: str) -> str:
    tid = tenant_id or "tenant_default"
    if not session.get(Tenant, tid):
        session.add(Tenant(id=tid, name="Default Organization", slug=tid.replace("tenant_", "") or "default"))
        session.flush()
    return tid


def _read_json(path: Optional[str]) -> Any:
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"[JsonStateMigration] Could not read {path}: {e}")
        return None


def migrate_json_state_to_db(
    *,
    approvals_path: Optional[str] = None,
    agent_runs_path: Optional[str] = None,
    notifications_path: Optional[str] = None,
    benchmarks_path: Optional[str] = None,
    predictions_path: Optional[str] = None,
    gbdt_model_path: Optional[str] = None,
    runbook_registry_path: Optional[str] = None,
    episodic_path: Optional[str] = None,
    undo_dir: Optional[str] = None,
) -> Dict[str, int]:
    """
    Imports any existing legacy JSON state files into PostgreSQL idempotently.
    Existing database rows are never overwritten.
    """
    counts: Dict[str, int] = {
        "approvals": 0,
        "used_hashes": 0,
        "agent_runs": 0,
        "notifications": 0,
        "benchmarks": 0,
        "predictions": 0,
        "prediction_models": 0,
        "runbook_registry": 0,
        "episodic_trajectories": 0,
        "undo_logs": 0,
    }

    if not is_default_tenant():
        # These files were written before there were other companies, so they are the first company's data.
        return counts

    default_approvals = approvals_path if approvals_path is not None else os.path.join(DATA_DIR, "approval_store.json")
    default_runs = agent_runs_path if agent_runs_path is not None else os.path.join(DATA_DIR, "agent_runs.json")
    default_notifs = notifications_path if notifications_path is not None else os.path.join(DATA_DIR, "notifications.json")
    default_bench = benchmarks_path if benchmarks_path is not None else os.path.join(DATA_DIR, "effort_benchmarks.json")
    default_preds = predictions_path if predictions_path is not None else os.path.join(DATA_DIR, "benchmark_predictions.json")
    default_gbdt = gbdt_model_path if gbdt_model_path is not None else (
        os.path.join(APP_DATA_DIR, "effort_prediction_models.json")
        if os.path.exists(os.path.join(APP_DATA_DIR, "effort_prediction_models.json"))
        else os.path.join(DATA_DIR, "effort_prediction_models.json")
    )
    default_runbook = runbook_registry_path if runbook_registry_path is not None else "tool_registry.json"
    default_episodic = episodic_path if episodic_path is not None else os.path.join(DATA_DIR, "memory", "episodic_trajectories.json")
    default_undo = undo_dir if undo_dir is not None else os.path.join(DATA_DIR, "undo_logs")

    with SyncSessionLocal() as session:
        # 1. Approval store
        app_data = _read_json(default_approvals)
        if isinstance(app_data, dict):
            approvals_map = app_data.get("approvals", {}) or {}
            for state_kind, bucket_key in (("pending", "pending_plans"), ("resolved", "resolved_plans")):
                for issue_key, plan_payload in (app_data.get(bucket_key, {}) or {}).items():
                    clean_key = str(issue_key).upper().strip()
                    p_hash = (plan_payload or {}).get("plan_hash")
                    app_rec = None
                    if p_hash and f"{clean_key}:{p_hash}" in approvals_map:
                        app_rec = approvals_map[f"{clean_key}:{p_hash}"]
                    elif clean_key in approvals_map:
                        app_rec = approvals_map[clean_key]
                    stmt = pg_insert(ApprovalStateRecord).values(
                        issue_key=clean_key,
                        state_kind=state_kind,
                        plan_hash=p_hash,
                        status=str((plan_payload or {}).get("status") or ("PENDING_APPROVAL" if state_kind == "pending" else "EXECUTED_VERIFIED")),
                        plan_payload=plan_payload or {},
                        approval_record=app_rec,
                        updated_at=utc_now(),
                    ).on_conflict_do_nothing(index_elements=["issue_key"])
                    res = session.execute(stmt)
                    counts["approvals"] += int(res.rowcount or 0)

            for raw_h in app_data.get("used_hashes", []) or []:
                if isinstance(raw_h, (list, tuple)) and len(raw_h) >= 2:
                    issue_key, p_hash = str(raw_h[0]), str(raw_h[1])
                elif isinstance(raw_h, (list, tuple)) and len(raw_h) == 1:
                    issue_key, p_hash = "", str(raw_h[0])
                else:
                    issue_key, p_hash = "", str(raw_h)
                if not p_hash:
                    continue
                stmt = pg_insert(ApprovalUsedHashRecord).values(
                    plan_hash=p_hash,
                    issue_key=issue_key,
                    used_at=utc_now(),
                ).on_conflict_do_nothing(index_elements=["plan_hash", "issue_key"])
                res = session.execute(stmt)
                counts["used_hashes"] += int(res.rowcount or 0)

        # 2. Agent run store
        runs_data = _read_json(default_runs)
        if isinstance(runs_data, list):
            for r in runs_data:
                if not isinstance(r, dict) or not r.get("run_id"):
                    continue
                run_id = str(r["run_id"])
                stmt = pg_insert(AgentRunStateRecord).values(
                    run_id=run_id,
                    ticket_id=(str(r.get("ticket_id")).upper() if r.get("ticket_id") else None),
                    status=str(r.get("status") or "completed"),
                    started_at_ts=float(r.get("started_at") or time.time()),
                    payload=r,
                    updated_at=utc_now(),
                ).on_conflict_do_nothing(index_elements=["run_id"])
                res = session.execute(stmt)
                counts["agent_runs"] += int(res.rowcount or 0)

        # 3. Notifications
        notifs_data = _read_json(default_notifs)
        if isinstance(notifs_data, list):
            for n in notifs_data:
                if not isinstance(n, dict) or not n.get("id"):
                    continue
                stmt = pg_insert(AppNotificationRecord).values(
                    id=str(n["id"]),
                    ticket_id=str(n.get("ticketId") or n.get("ticket_id") or ""),
                    notif_type=str(n.get("type") or n.get("notif_type") or "info"),
                    title=str(n.get("title") or "")[:512],
                    message=str(n.get("message") or ""),
                    severity=str(n.get("severity") or "info"),
                    operational_priority=n.get("operationalPriority"),
                    effort_level=n.get("effortLevel"),
                    security_risk=n.get("securityRisk"),
                    sfdc_case_id=n.get("sfdcCaseId"),
                    sfdc_url=n.get("sfdcUrl"),
                    summary=n.get("summary"),
                    recipient_email=(str(n.get("recipientEmail") or n.get("recipient_email")).lower() if (n.get("recipientEmail") or n.get("recipient_email")) else None),
                    recipient_name=n.get("recipientName"),
                    action_url=n.get("actionUrl"),
                    unread=bool(n.get("unread", True)),
                    created_at_ts=float(n.get("timestamp") or time.time()),
                    extra_payload={k: v for k, v in n.items() if k not in {
                        "id", "ticketId", "ticket_id", "type", "notif_type", "title", "message",
                        "severity", "operationalPriority", "effortLevel", "securityRisk",
                        "sfdcCaseId", "sfdcUrl", "summary", "recipientEmail", "recipient_email",
                        "recipientName", "actionUrl", "unread", "timestamp"
                    }},
                ).on_conflict_do_nothing(index_elements=["id"])
                res = session.execute(stmt)
                counts["notifications"] += int(res.rowcount or 0)

        # 4. Benchmarks
        bench_data = _read_json(default_bench)
        if isinstance(bench_data, dict):
            for ds_id, ds in bench_data.items():
                if not isinstance(ds, dict):
                    continue
                tid = _ensure_tenant(session, ds.get("tenant_id", "tenant_default"))
                fhash = str(ds.get("file_hash") or ds_id)
                stmt = pg_insert(BenchmarkDatasetRecord).values(
                    id=str(ds.get("dataset_id") or ds_id),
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
                ).on_conflict_do_nothing(index_elements=["id"])
                # Also guard unique (tenant_id, file_hash)
                exists_hash = session.execute(
                    select(BenchmarkDatasetRecord.id).where(
                        BenchmarkDatasetRecord.tenant_id == tid,
                        BenchmarkDatasetRecord.file_hash == fhash,
                    )
                ).scalar_one_or_none()
                if not exists_hash:
                    res = session.execute(stmt)
                    counts["benchmarks"] += int(res.rowcount or 0)

        # 5. Predictions & models
        preds_data = _read_json(default_preds)
        if isinstance(preds_data, dict):
            for pid, p_rec in (preds_data.get("predictions", {}) or {}).items():
                if not isinstance(p_rec, dict):
                    continue
                tid = _ensure_tenant(session, p_rec.get("tenant_id", "tenant_default"))
                stmt = pg_insert(PredictionRecord).values(
                    id=str(p_rec.get("prediction_id") or pid),
                    tenant_id=tid,
                    dataset_id=p_rec.get("dataset_id"),
                    ticket_id=str(p_rec.get("ticket_id") or ""),
                    prediction_target=str(p_rec.get("prediction_target") or "human_active_effort_minutes"),
                    predicted_value=p_rec.get("predicted_value"),
                    lower_bound=p_rec.get("lower_bound"),
                    upper_bound=p_rec.get("upper_bound"),
                    confidence_level=str(p_rec.get("confidence_level") or "INSUFFICIENT"),
                    status=str(p_rec.get("status") or "INSUFFICIENT_DATA"),
                    prediction_method=str(p_rec.get("prediction_method") or "none"),
                    model_version=str(p_rec.get("model_version") or "2.0.0"),
                    feature_snapshot=p_rec.get("feature_snapshot") or {},
                    evidence_json=p_rec,
                    explanation=str(p_rec.get("explanation") or ""),
                    provenance=str(p_rec.get("provenance") or "ESTIMATED"),
                    created_at=utc_now(),
                ).on_conflict_do_nothing(index_elements=["id"])
                res = session.execute(stmt)
                counts["predictions"] += int(res.rowcount or 0)

            for m_key, m_meta in (preds_data.get("models", {}) or {}).items():
                if not isinstance(m_meta, dict):
                    continue
                mid = str(m_meta.get("model_id") or m_key)
                stmt = pg_insert(PredictionModelMetadataRecord).values(
                    id=mid,
                    target=str(m_meta.get("target") or m_key),
                    model_type=str(m_meta.get("model_type") or "similarity"),
                    version=str(m_meta.get("version") or "2.0.0"),
                    training_timestamp=utc_now(),
                    training_sample_count=int(m_meta.get("training_sample_count") or 0),
                    feature_schema=m_meta.get("feature_schema") or [],
                    validation_metrics=m_meta.get("validation_metrics") or {},
                    model_status=str(m_meta.get("model_status") or "INSUFFICIENT_DATA"),
                    deployment_status=str(m_meta.get("deployment_status") or "NOT_DEPLOYED"),
                    model_artifact=m_meta,
                ).on_conflict_do_nothing(index_elements=["id"])
                res = session.execute(stmt)
                counts["prediction_models"] += int(res.rowcount or 0)

        gbdt_art = _read_json(default_gbdt)
        if isinstance(gbdt_art, dict) and (gbdt_art.get("human_effort_model") or gbdt_art.get("agent_execution_model")):
            stmt = pg_insert(PredictionModelMetadataRecord).values(
                id="gbdt_bundle_default",
                target="gbdt_effort_bundle",
                model_type="PureNumpyGBDT",
                version=str(gbdt_art.get("model_version") or "effort-gbdt-v1.0"),
                training_timestamp=utc_now(),
                training_sample_count=int(gbdt_art.get("train_samples") or 0),
                feature_schema=gbdt_art.get("feature_schema") or [],
                validation_metrics={
                    "human_metrics": (gbdt_art.get("human_effort_model") or {}).get("validation_metrics", {}),
                    "agent_metrics": (gbdt_art.get("agent_execution_model") or {}).get("validation_metrics", {}),
                },
                model_status="ACTIVE",
                deployment_status="DEPLOYED",
                model_artifact=gbdt_art,
            ).on_conflict_do_nothing(index_elements=["id"])
            res = session.execute(stmt)
            counts["prediction_models"] += int(res.rowcount or 0)

        # 6. Runbook registry
        reg_data = _read_json(default_runbook)
        if isinstance(reg_data, dict) and reg_data:
            stmt = pg_insert(RunbookToolRegistryRecord).values(
                registry_key="default",
                registry_payload=reg_data,
                updated_at=utc_now(),
            ).on_conflict_do_nothing(index_elements=["registry_key"])
            res = session.execute(stmt)
            counts["runbook_registry"] += int(res.rowcount or 0)

        # 7. Episodic trajectories
        ep_data = _read_json(default_episodic)
        if isinstance(ep_data, list):
            for idx, item in enumerate(ep_data):
                if not isinstance(item, dict):
                    continue
                ep_id = str(item.get("id") or f"ep_mig_{idx}_{item.get('ticket_id', '')}_{int(float(item.get('timestamp', 0)))}")
                stmt = pg_insert(EpisodicTrajectoryRecord).values(
                    id=ep_id,
                    ticket_id=str(item.get("ticket_id") or ""),
                    project_id=str(item.get("project_id") or ""),
                    category=str(item.get("category") or "general"),
                    symptom_summary=str(item.get("symptom_summary") or ""),
                    extracted_hints=item.get("extracted_hints") or [],
                    executed_tools=item.get("executed_tools") or [],
                    execution_outcome=str(item.get("execution_outcome") or "SUCCESS"),
                    human_approval=bool(item.get("human_approval", True)),
                    recorded_at_ts=float(item.get("timestamp") or time.time()),
                ).on_conflict_do_nothing(index_elements=["id"])
                res = session.execute(stmt)
                counts["episodic_trajectories"] += int(res.rowcount or 0)

        # 8. Undo logs
        if default_undo and os.path.isdir(default_undo):
            for fname in os.listdir(default_undo):
                if not fname.endswith(".json"):
                    continue
                run_id = fname[:-5]
                u_data = _read_json(os.path.join(default_undo, fname))
                if isinstance(u_data, dict):
                    stmt = pg_insert(ExecutionUndoLogRecord).values(
                        run_id=str(u_data.get("run_id") or run_id),
                        created_ids=u_data.get("created_ids") or {},
                        deleted_snapshots=u_data.get("deleted_snapshots") or [],
                        created_at=utc_now(),
                    ).on_conflict_do_nothing(index_elements=["run_id"])
                    res = session.execute(stmt)
                    counts["undo_logs"] += int(res.rowcount or 0)

        session.commit()

    return counts


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    result = migrate_json_state_to_db()
    print(json.dumps(result, indent=2))
