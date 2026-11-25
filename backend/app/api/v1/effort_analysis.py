"""
Effort Analysis & Historical Benchmark API Router
Provides endpoints to upload historical ticket Excel/CSV sheets,
compute exact human completion times (start_date -> complete_date),
and compare against Jira tickets actually solved by the AMS Agent.
"""

import logging
from typing import Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Query, status

from app.core.auth import get_current_user
from app.services.effort_analysis_service import effort_analysis_service

logger = logging.getLogger("nexusops.effort_analysis_api")

router = APIRouter(
    prefix="/effort-analysis",
    tags=["Historical Effort Analysis & Agent Benchmark"],
    dependencies=[Depends(get_current_user)]
)

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


@router.post("/upload", response_model=Dict[str, Any])
async def upload_historical_tickets_sheet(
    file: UploadFile = File(...),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Uploads an Excel (.xlsx/.xls) or CSV/TSV spreadsheet of historical tickets,
    computes exact human completion time from start_date -> complete_date,
    and compares it against Jira tickets actually solved by the AMS Agent.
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
    try:
        dataset = effort_analysis_service.ingest_and_analyze_upload(
            raw_bytes=raw_bytes,
            filename=filename,
            uploaded_by=uploader
        )
        agent_benchmark = await effort_analysis_service.get_actual_agent_solved_benchmark()
        comparison = effort_analysis_service.compute_human_vs_agent_comparison(
            dataset["summary"], agent_benchmark
        )
        similarity_analysis = await effort_analysis_service.match_jira_tickets_with_excel(
            dataset_id=dataset["dataset_id"],
            agent_benchmark=agent_benchmark
        )
        return {
            **dataset,
            "agent_benchmark": agent_benchmark,
            "comparison": comparison,
            "similarity_analysis": similarity_analysis
        }
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        logger.error(f"[EffortAnalysisAPI] Upload failed for {filename}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to analyze uploaded spreadsheet: {str(e)}"
        )


@router.get("/agent-benchmark", response_model=Dict[str, Any])
async def get_actual_agent_benchmark():
    """Returns effort metrics strictly from Jira tickets actually solved by the AMS Agent."""
    return await effort_analysis_service.get_actual_agent_solved_benchmark()


@router.get("/datasets", response_model=List[Dict[str, Any]])
async def list_benchmark_datasets():
    """Lists all uploaded historical ticket benchmark datasets."""
    return effort_analysis_service.list_datasets()


@router.get("/datasets/{dataset_id}", response_model=Dict[str, Any])
async def get_benchmark_dataset(
    dataset_id: str,
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0)
):
    """Retrieves an analyzed historical ticket dataset alongside real agent-solved Jira comparisons."""
    ds = effort_analysis_service.get_dataset(dataset_id)
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Dataset '{dataset_id}' not found.")

    agent_benchmark = await effort_analysis_service.get_actual_agent_solved_benchmark()
    comparison = effort_analysis_service.compute_human_vs_agent_comparison(
        ds["summary"], agent_benchmark
    )
    similarity_analysis = await effort_analysis_service.match_jira_tickets_with_excel(
        dataset_id=dataset_id,
        agent_benchmark=agent_benchmark
    )
    tickets = ds.get("tickets", [])
    return {
        **ds,
        "tickets": tickets[offset:offset + limit],
        "pagination": {
            "total": len(tickets),
            "limit": limit,
            "offset": offset
        },
        "agent_benchmark": agent_benchmark,
        "comparison": comparison,
        "similarity_analysis": similarity_analysis
    }


@router.get("/datasets/{dataset_id}/similar-matches", response_model=Dict[str, Any])
async def get_similar_ticket_matches(
    dataset_id: str,
    min_similarity: float = Query(default=0.15, ge=0.0, le=1.0),
    top_k: int = Query(default=5, ge=1, le=20)
):
    """Matches solved Jira tickets against similar historical tickets in the uploaded Excel dataset."""
    try:
        return await effort_analysis_service.match_jira_tickets_with_excel(
            dataset_id=dataset_id,
            min_similarity=min_similarity,
            top_k=top_k
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
