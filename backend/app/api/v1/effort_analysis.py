"""
Effort Benchmark 2.0 & Historical Effort Analysis API Router
Provides tenant-isolated endpoints for:
- Uploading historical ticket Excel/CSV datasets (with SHA-256 deduplication)
- Listing, inspecting, and deleting datasets
- Effort Benchmark 2.0 4-tab analytics (overview, actual-performance, capability-coverage, effort-comparison, opportunities)
- Ticket-level drill-down & capability assessments
- Similar-ticket matching against solved Jira tickets
"""

import asyncio
import logging
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query, Body, status

from app.core.auth import get_current_user, get_current_tenant_id, require_role
from app.services.effort_analysis_service import effort_analysis_service
from app.services.prediction_engine_service import prediction_engine_service
from app.models.effort_benchmark_models import MeasurementSource, PredictionTarget

logger = logging.getLogger("nexusops.effort_analysis_api")

router = APIRouter(
    prefix="/effort-analysis",
    tags=["Effort Benchmark 2.0 & Historical Effort Analysis"],
    dependencies=[Depends(get_current_user)]
)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


def _resolve_tenant(tenant_id: Any) -> str:
    return tenant_id if isinstance(tenant_id, str) and tenant_id else "default"


@router.post("/upload", response_model=Dict[str, Any])
async def upload_historical_tickets_sheet(
    file: UploadFile = File(...),
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator", "engineer"])),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """
    Uploads an Excel (.xlsx/.xls) or CSV/TSV spreadsheet of historical tickets,
    deduplicates by file hash per tenant, runs deterministic capability assessments,
    and returns Effort Benchmark 2.0 analysis alongside real agent telemetry.
    """
    filename = file.filename or "historical_tickets.xlsx"
    lower_name = filename.lower()
    if not lower_name.endswith((".xlsx", ".xls", ".csv", ".tsv")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an Excel (.xlsx, .xls) or CSV/TSV file."
        )

    raw_bytes = await file.read()
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File exceeds maximum upload size of 25 MB."
        )

    uploader = current_user.get("email") or current_user.get("username", "operator")
    resolved_tenant = tenant_id if isinstance(tenant_id, str) and tenant_id else "default"
    try:
        dataset = await asyncio.to_thread(
            effort_analysis_service.ingest_and_analyze_upload,
            raw_bytes=raw_bytes,
            filename=filename,
            uploaded_by=uploader,
            tenant_id=resolved_tenant
        )
        overview_v2 = await effort_analysis_service.get_overview_v2(
            dataset_id=dataset["dataset_id"],
            tenant_id=resolved_tenant
        )
        return {
            **dataset,
            "overview_v2": overview_v2,
            "comparison": overview_v2.get("human_vs_ai_comparison", {}),
            "agent_benchmark": {
                "solved_tickets": overview_v2["actual_ai_performance"].get("workspace_solved_jira_tickets", []),
                "total_solved_jira_tickets": len(overview_v2["actual_ai_performance"].get("workspace_solved_jira_tickets", [])),
                "avg_agent_duration_seconds": overview_v2["actual_ai_performance"]["kpis"].get("avg_agent_execution_seconds")
            },
            "similarity_analysis": overview_v2["human_vs_ai_comparison"].get("similarity_supporting_evidence")
        }
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"[EffortAnalysisAPI] Upload failed for {filename}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to analyze uploaded spreadsheet. Please check server logs for details."
        )


@router.get("/agent-benchmark", response_model=Dict[str, Any])
async def get_actual_agent_benchmark():
    """Returns effort metrics strictly from Jira tickets actually solved by the AMS Agent."""
    return await effort_analysis_service.get_actual_agent_solved_benchmark()


@router.get("/datasets", response_model=List[Dict[str, Any]])
async def list_benchmark_datasets(tenant_id: str = Depends(get_current_tenant_id)):
    """Lists all uploaded historical ticket benchmark datasets for the authorized tenant."""
    return effort_analysis_service.list_datasets(tenant_id=_resolve_tenant(tenant_id))


@router.get("/datasets/{dataset_id}", response_model=Dict[str, Any])
async def get_benchmark_dataset(
    dataset_id: str,
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Retrieves an analyzed historical ticket dataset with Effort Benchmark 2.0 overview."""
    resolved_tenant = _resolve_tenant(tenant_id)
    ds = effort_analysis_service.get_dataset(dataset_id, tenant_id=resolved_tenant)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Dataset '{dataset_id}' not found.")

    overview_v2 = await effort_analysis_service.get_overview_v2(dataset_id=dataset_id, tenant_id=resolved_tenant)
    tickets = ds.get("tickets", [])
    return {
        **ds,
        "tickets": tickets[offset:offset + limit],
        "pagination": {
            "total": len(tickets),
            "limit": limit,
            "offset": offset
        },
        "overview_v2": overview_v2,
        "similarity_analysis": overview_v2["human_vs_ai_comparison"].get("similarity_supporting_evidence")
    }


@router.get("/datasets/{dataset_id}/overview", response_model=Dict[str, Any])
async def get_benchmark_overview_v2(
    dataset_id: str,
    cluster: Optional[str] = Query(default=None),
    subtype: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    capability_category: Optional[str] = Query(default=None),
    tier: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    ticket_status: Optional[str] = Query(default=None, alias="status"),
    search: Optional[str] = Query(default=None),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Returns Effort Benchmark 2.0 4-tab analytics payload with consistent multi-dimensional filtering."""
    try:
        return await effort_analysis_service.get_overview_v2(
            dataset_id=dataset_id,
            tenant_id=tenant_id,
            filters={
                "cluster": cluster,
                "subtype": subtype,
                "priority": priority,
                "capability_category": capability_category,
                "tier": tier,
                "outcome": outcome,
                "status": ticket_status,
                "search": search
            }
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@router.get("/datasets/{dataset_id}/actual-performance", response_model=Dict[str, Any])
async def get_actual_ai_performance(
    dataset_id: str,
    cluster: Optional[str] = Query(default=None),
    capability_category: Optional[str] = Query(default=None),
    tier: Optional[str] = Query(default=None),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Tab 1 endpoint: Realized AI performance strictly from verified execution records."""
    try:
        ov = await effort_analysis_service.get_overview_v2(
            dataset_id=dataset_id,
            tenant_id=tenant_id,
            filters={"cluster": cluster, "capability_category": capability_category, "tier": tier}
        )
        return ov["actual_ai_performance"]
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@router.get("/datasets/{dataset_id}/capability-coverage", response_model=Dict[str, Any])
async def get_capability_coverage(
    dataset_id: str,
    cluster: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    tier: Optional[str] = Query(default=None),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Tab 2 endpoint: AI Capability Coverage (C1/C2/C3/C4) across evaluated historical tickets."""
    try:
        ov = await effort_analysis_service.get_overview_v2(
            dataset_id=dataset_id,
            tenant_id=tenant_id,
            filters={"cluster": cluster, "priority": priority, "tier": tier}
        )
        return ov["capability_coverage"]
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@router.get("/datasets/{dataset_id}/effort-comparison", response_model=Dict[str, Any])
async def get_effort_comparison(
    dataset_id: str,
    cluster: Optional[str] = Query(default=None),
    capability_category: Optional[str] = Query(default=None),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Tab 3 endpoint: Fair, provenance-tagged Human vs. AI cohort effort comparison."""
    try:
        ov = await effort_analysis_service.get_overview_v2(
            dataset_id=dataset_id,
            tenant_id=tenant_id,
            filters={"cluster": cluster, "capability_category": capability_category}
        )
        return ov["human_vs_ai_comparison"]
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@router.get("/datasets/{dataset_id}/opportunities", response_model=Dict[str, Any])
async def get_automation_opportunities(
    dataset_id: str,
    cluster: Optional[str] = Query(default=None),
    priority: Optional[str] = Query(default=None),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Tab 4 endpoint: Projected automation opportunities & capability gaps."""
    try:
        ov = await effort_analysis_service.get_overview_v2(
            dataset_id=dataset_id,
            tenant_id=tenant_id,
            filters={"cluster": cluster, "priority": priority}
        )
        return ov["automation_opportunity"]
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@router.get("/datasets/{dataset_id}/tickets/{ticket_id}", response_model=Dict[str, Any])
async def get_ticket_drilldown(
    dataset_id: str,
    ticket_id: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Returns full ticket drill-down including human effort provenance, capability factors, and execution telemetry."""
    res = await effort_analysis_service.get_ticket_drilldown(dataset_id, ticket_id, tenant_id=tenant_id)
    if not res:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Ticket '{ticket_id}' not found in dataset '{dataset_id}'.")
    return res


@router.get("/datasets/{dataset_id}/similar-matches", response_model=Dict[str, Any])
async def get_similar_ticket_matches(
    dataset_id: str,
    min_similarity: float = Query(default=0.15, ge=0.0, le=1.0),
    top_k: int = Query(default=5, ge=1, le=20),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Matches solved Jira tickets against similar historical tickets in the uploaded Excel dataset."""
    resolved_tenant = _resolve_tenant(tenant_id)
    if not effort_analysis_service.get_dataset(dataset_id, tenant_id=resolved_tenant):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Dataset '{dataset_id}' not found.")
    min_sim = float(min_similarity) if isinstance(min_similarity, (int, float)) else 0.15
    k = int(top_k) if isinstance(top_k, int) else 5
    return await effort_analysis_service.match_jira_tickets_with_excel(
        dataset_id=dataset_id,
        min_similarity=min_sim,
        top_k=k
    )


@router.delete("/datasets/{dataset_id}", response_model=Dict[str, Any])
async def delete_benchmark_dataset(
    dataset_id: str,
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator", "engineer"])),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Deletes an uploaded benchmark dataset for the authorized tenant."""
    deleted = effort_analysis_service.delete_dataset(dataset_id, tenant_id=_resolve_tenant(tenant_id))
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Dataset '{dataset_id}' not found.")
    return {"deleted": True, "dataset_id": dataset_id}


# =====================================================================
# Predictive Benchmark Engine Endpoints
# =====================================================================

@router.get("/datasets/{dataset_id}/predictions", response_model=Dict[str, Any])
async def get_dataset_predictions(
    dataset_id: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Returns prediction summary, model metadata, accuracy metrics, and per-ticket prediction evidence."""
    resolved_tenant = _resolve_tenant(tenant_id)
    try:
        ov = await effort_analysis_service.get_overview_v2(dataset_id=dataset_id, tenant_id=resolved_tenant)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    return {
        "dataset_id": dataset_id,
        "predictive_analytics": ov.get("predictive_analytics", {}),
        "records": prediction_engine_service.get_dataset_predictions(dataset_id, tenant_id=resolved_tenant),
    }


@router.get("/datasets/{dataset_id}/tickets/{ticket_id}/prediction", response_model=Dict[str, Any])
async def get_ticket_prediction_evidence(
    dataset_id: str,
    ticket_id: str,
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Returns detailed prediction evidence and feature snapshot for a single ticket."""
    resolved_tenant = _resolve_tenant(tenant_id)
    res = await effort_analysis_service.get_ticket_drilldown(dataset_id, ticket_id, tenant_id=resolved_tenant)
    if not res:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Ticket '{ticket_id}' not found.")
    return {
        "dataset_id": dataset_id,
        "ticket_id": res.get("ticket_id"),
        "feature_snapshot": res.get("feature_snapshot"),
        "predictions": res.get("predictions"),
    }


@router.post("/datasets/{dataset_id}/tickets/{ticket_id}/actual-outcome", response_model=Dict[str, Any])
async def record_ticket_actual_outcome(
    dataset_id: str,
    ticket_id: str,
    payload: Dict[str, Any] = Body(...),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Records an actual observed human effort or agent execution time against an immutable prediction."""
    resolved_tenant = _resolve_tenant(tenant_id)
    ds = effort_analysis_service.get_dataset(dataset_id, tenant_id=resolved_tenant)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Dataset '{dataset_id}' not found.")

    raw_target = str(payload.get("target") or PredictionTarget.HUMAN_ACTIVE_EFFORT.value)
    try:
        target = PredictionTarget(raw_target)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid prediction target '{raw_target}'.")

    raw_val = payload.get("actual_value_minutes")
    if raw_val is None or not isinstance(raw_val, (int, float)) or raw_val <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="actual_value_minutes must be > 0.")

    raw_prov = str(payload.get("provenance") or MeasurementSource.HUMAN_REPORTED.value)
    try:
        prov = MeasurementSource(raw_prov)
    except ValueError:
        prov = MeasurementSource.HUMAN_REPORTED

    try:
        outcome = prediction_engine_service.record_actual_outcome(
            dataset_id=dataset_id,
            ticket_id=ticket_id,
            target=target,
            actual_value=float(raw_val),
            provenance=prov,
            tenant_id=resolved_tenant,
            cohort=str(payload.get("cohort") or "Unclassified"),
        )
        return outcome.model_dump()
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))


@router.get("/predictions/models", response_model=Dict[str, Any])
async def get_prediction_models_and_accuracy(tenant_id: str = Depends(get_current_tenant_id)):
    """Returns registered prediction model metadata, validation metrics, and accuracy report."""
    return prediction_engine_service.get_accuracy_report(tenant_id=_resolve_tenant(tenant_id))


@router.post("/predictions/evaluate", response_model=Dict[str, Any])
async def evaluate_and_retrain_prediction_models(
    current_user: Dict[str, Any] = Depends(require_role(["admin", "operator", "engineer"])),
    tenant_id: str = Depends(get_current_tenant_id)
):
    """Re-evaluates prediction models chronologically against verified tenant training data."""
    resolved_tenant = _resolve_tenant(tenant_id)
    agent_benchmark = await effort_analysis_service.get_actual_agent_solved_benchmark()
    human_corpus = prediction_engine_service.build_human_training_corpus(
        effort_analysis_service._datasets, tenant_id=resolved_tenant
    )
    agent_corpus = prediction_engine_service.build_agent_training_corpus(agent_benchmark)
    h_meta, _, _ = prediction_engine_service.train_and_evaluate(human_corpus, PredictionTarget.HUMAN_ACTIVE_EFFORT)
    a_meta, _, _ = prediction_engine_service.train_and_evaluate(agent_corpus, PredictionTarget.AGENT_EXECUTION_TIME)
    return {
        "human_effort_model": h_meta.model_dump(),
        "agent_execution_model": a_meta.model_dump(),
    }
