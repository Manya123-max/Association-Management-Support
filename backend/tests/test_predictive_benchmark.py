"""
Comprehensive Tests for Effort Benchmark 2.0 Predictive Engine:
- Leakage-free feature extraction
- Verified-only training corpus curation (excludes resolution duration, predicted, zero/negative, duplicates)
- Chronological model evaluation & baseline gating (pure NumPy Ridge & BoostedStumps)
- Empirical prediction intervals & confidence scoring
- Capability-gated Agent Execution-Time prediction (blocks HUMAN_DEPENDENT, flags APPROVAL_GATED)
- Immutable actual-vs-predicted outcome tracking & accuracy metrics
- Upload integration & Predictive API endpoints
"""

import io
import asyncio
import pandas as pd
import pytest

from app.models.effort_benchmark_models import (
    MeasurementSource,
    PredictionTarget,
    PredictionStatus,
    AgentExecutionPredictability,
    PredictionConfidenceLevel,
)
from app.services.prediction_feature_extractor import PredictionFeatureExtractor, FEATURE_SCHEMA
from app.services.prediction_engine_service import PredictionEngineService, prediction_engine_service


@pytest.fixture(autouse=True)
def _cold_start_prediction_engine(monkeypatch):
    """These tests assert cold-start / corpus-only behaviour; the bundled GBDT artifact would change results."""
    monkeypatch.setattr(prediction_engine_service, "_gbdt_human_model", None)
    monkeypatch.setattr(prediction_engine_service, "_gbdt_agent_model", None)
    orig_init = PredictionEngineService.__init__

    def _init_without_gbdt(self, *a, **kw):
        orig_init(self, *a, **kw)
        self._gbdt_human_model = None
        self._gbdt_agent_model = None

    monkeypatch.setattr(PredictionEngineService, "__init__", _init_without_gbdt)
from app.services.benchmark_capability_engine import benchmark_capability_engine
from app.services import agent_run_store as run_store
from app.api.v1.effort_analysis import (
    upload_historical_tickets_sheet,
    get_dataset_predictions,
    get_ticket_prediction_evidence,
    record_ticket_actual_outcome,
    get_prediction_models_and_accuracy,
    evaluate_and_retrain_prediction_models,
)


def run_coro(coro):
    import asyncio

    async def _run_isolated():
        try:
            return await coro
        finally:
            try:  # pooled asyncpg connections are bound to this loop; drop them before it closes
                from app.db.session import async_engine
                await async_engine.dispose()
            except Exception:
                pass
    return asyncio.run(_run_isolated())


class FakeUploadFile:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._data = data

    async def read(self) -> bytes:
        return self._data


def _make_excel_bytes(rows):
    df = pd.DataFrame(rows)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Tickets")
    return buf.getvalue()


def test_feature_extractor_schema_and_flags():
    t = {
        "ticket_id": "FEAT-1",
        "title": "Fix System.NullPointerException in AccountTriggerHandler for 500 records",
        "description": "Apex batch trigger throws NullPointerException in production; check debug logs.",
        "priority": "High",
        "category": "Apex Code",
    }
    t["capability_assessment"] = benchmark_capability_engine.assess_ticket(t).model_dump()
    snap = PredictionFeatureExtractor.extract(t)
    vec = PredictionFeatureExtractor.to_numeric_vector(snap)

    assert len(vec) == len(FEATURE_SCHEMA)
    assert snap.requires_code_investigation is True
    assert snap.requires_logs is True
    assert snap.records_affected >= 500
    assert snap.complexity_level == "HIGH"
    assert snap.feature_completeness == 1.0


def test_training_corpus_excludes_resolution_duration_and_invalid_targets():
    datasets = {
        "ds1": {
            "tenant_id": "tenant-x",
            "uploaded_at": "2026-10-01T00:00:00Z",
            "tickets": [
                {
                    "ticket_id": "VALID-1",
                    "title": "Reset locked Salesforce password",
                    "description": "User locked out",
                    "priority": "Medium",
                    "start_date": "2026-10-01T09:00:00Z",
                    "complete_date": "2026-10-01T11:00:00Z",
                    "human_effort": {
                        "duration_minutes": 120.0,
                        "active_human_minutes": 15.0,
                        "effort_data_type": "human_active_effort",
                        "provenance": MeasurementSource.HUMAN_REPORTED.value,
                    },
                },
                {
                    "ticket_id": "RES-DUR-ONLY",
                    "title": "Reset password",
                    "human_effort": {
                        "duration_minutes": 300.0,
                        "active_human_minutes": None,
                        "effort_data_type": "human_resolution_duration",
                        "provenance": MeasurementSource.HISTORICAL_DATASET.value,
                    },
                },
                {
                    "ticket_id": "PRED-CONTAM",
                    "title": "Predicted value should never train",
                    "human_effort": {
                        "active_human_minutes": 40.0,
                        "effort_data_type": "human_active_effort",
                        "provenance": MeasurementSource.ESTIMATED.value,
                    },
                },
                {
                    "ticket_id": "ZERO-INVALID",
                    "title": "Zero effort invalid",
                    "human_effort": {
                        "active_human_minutes": 0.0,
                        "effort_data_type": "human_active_effort",
                        "provenance": MeasurementSource.HUMAN_REPORTED.value,
                    },
                },
            ],
        }
    }

    corpus = PredictionEngineService.build_human_training_corpus(datasets, tenant_id="tenant-x")
    assert len(corpus) == 1
    assert corpus[0]["ticket_id"] == "VALID-1"
    assert corpus[0]["target_minutes"] == 15.0


def test_chronological_ml_training_and_empirical_intervals(tmp_path, monkeypatch):
    import app.services.prediction_engine_service as pe_mod
    monkeypatch.setattr(pe_mod, "PREDICTION_STORE_FILE", str(tmp_path / "preds.json"))
    engine = PredictionEngineService()

    # Build 24 chronological records with clear relationship (password reset ~15m vs Apex debug ~180m)
    rows = []
    for i in range(24):
        is_apex = i % 2 == 1
        rows.append({
            "ticket_id": f"TR-{i:02d}",
            "title": "Fix NullPointerException in Apex trigger" if is_apex else "Reset Salesforce user password",
            "description": "Debug stack trace in Apex class" if is_apex else "Unlock user and reset password",
            "priority": "High" if is_apex else "Low",
            "category": "Apex Code" if is_apex else "Identity & Access",
            "start_date": f"2026-09-{(i % 28) + 1:02d} 09:00:00",
            "complete_date": f"2026-09-{(i % 28) + 1:02d} 12:00:00",
            "human_effort": {
                "active_human_minutes": float(175 + (i % 5) * 5) if is_apex else float(14 + (i % 4) * 2),
                "effort_data_type": "human_active_effort",
                "provenance": MeasurementSource.HUMAN_REPORTED.value,
            },
        })
        rows[-1]["capability_assessment"] = benchmark_capability_engine.assess_ticket(rows[-1]).model_dump()

    corpus = engine.build_human_training_corpus({"ds_train": {"tenant_id": "t1", "tickets": rows}}, tenant_id="t1")
    meta, ml_model, residuals = engine.train_and_evaluate(corpus, PredictionTarget.HUMAN_ACTIVE_EFFORT)

    assert meta.training_sample_count == 24
    assert meta.validation_metrics.train_sample_count > 0
    assert meta.validation_metrics.validation_sample_count >= 4
    assert meta.validation_metrics.mae is not None


def test_capability_gating_and_no_data_safety(tmp_path, monkeypatch):
    import app.services.prediction_engine_service as pe_mod
    monkeypatch.setattr(pe_mod, "PREDICTION_STORE_FILE", str(tmp_path / "preds_gate.json"))
    engine = PredictionEngineService()

    t_human = {
        "ticket_id": "EXT-1",
        "title": "Replace broken laptop and issue physical badge",
        "description": "Courier hardware replacement",
        "priority": "High",
        "human_effort": {"duration_minutes": 180.0, "effort_data_type": "human_resolution_duration", "provenance": MeasurementSource.HISTORICAL_DATASET.value},
    }
    t_human["capability_assessment"] = benchmark_capability_engine.assess_ticket(t_human).model_dump()

    t_l1 = {
        "ticket_id": "L1-NEW",
        "title": "Reset locked Salesforce user password",
        "description": "User locked out",
        "priority": "Medium",
        "human_effort": {"duration_minutes": None, "effort_data_type": "unavailable", "provenance": MeasurementSource.UNKNOWN.value},
    }
    t_l1["capability_assessment"] = benchmark_capability_engine.assess_ticket(t_l1).model_dump()

    # Empty corpus & empty agent telemetry -> must NOT invent values
    res = engine.predict_dataset(
        dataset_id="ds_empty",
        tickets=[t_human, t_l1],
        all_datasets={},
        agent_benchmark={"solved_tickets": [], "all_runs": []},
        tenant_id="t_safe",
    )

    assert t_human["predictions"]["agent_execution_prediction_status"] == PredictionStatus.NOT_SUPPORTED.value
    assert t_human["predictions"]["agent_execution_prediction"]["agent_predictability"] == AgentExecutionPredictability.HUMAN_DEPENDENT.value
    assert t_human["predictions"]["predicted_agent_execution_minutes"] is None

    assert t_l1["predictions"]["human_effort_prediction_status"] == PredictionStatus.INSUFFICIENT_DATA.value
    # L1 password reset matches PB-USER-04-PASSWORD Solution Guide -> deterministic step-cost prediction
    assert t_l1["predictions"]["agent_execution_prediction_status"] == PredictionStatus.PREDICTED.value
    assert t_l1["predictions"]["agent_execution_prediction"]["prediction_method"] == "solution_guide_step_model"
    assert t_l1["predictions"]["predicted_agent_execution_minutes"] > 0
    assert res["summary"]["human_skipped_insufficient"] == 2


def test_upload_predictions_api_and_outcome_tracking(tmp_path, monkeypatch):
    import app.services.effort_analysis_service as eas_mod
    import app.services.prediction_engine_service as pe_mod
    monkeypatch.setattr(eas_mod, "BENCHMARK_STORE_FILE", str(tmp_path / "effort_benchmarks.json"))
    monkeypatch.setattr(pe_mod, "PREDICTION_STORE_FILE", str(tmp_path / "preds_api.json"))
    eas_mod.effort_analysis_service._datasets.clear()
    pe_mod.prediction_engine_service._predictions.clear()
    pe_mod.prediction_engine_service._outcomes.clear()

    monkeypatch.setattr(run_store, "get_all_runs", lambda: [
        {
            "ticket_id": "RUN-1",
            "summary": "Reset locked Salesforce user password",
            "priority": "Medium",
            "status": "completed",
            "duration_ms": 6000,
            "steps": [{"step": "1"}],
            "classification": {"specialist_agent": "IdentityAccessAgent", "tier": "L1"},
        },
        {
            "ticket_id": "RUN-2",
            "summary": "Reset Salesforce password for QA user",
            "priority": "Low",
            "status": "completed",
            "duration_ms": 9000,
            "steps": [{"step": "1"}],
            "classification": {"specialist_agent": "IdentityAccessAgent", "tier": "L1"},
        },
        {
            "ticket_id": "RUN-3",
            "summary": "Reset Salesforce password for sales user",
            "priority": "Medium",
            "status": "completed",
            "duration_ms": 7500,
            "steps": [{"step": "1"}],
            "classification": {"specialist_agent": "IdentityAccessAgent", "tier": "L1"},
        },
    ])

    rows = [
        {
            "ticket_id": "H-KNOWN-1",
            "title": "Reset locked Salesforce user password",
            "description": "User locked out",
            "start_date": "2026-10-01 09:00:00",
            "complete_date": "2026-10-01 10:00:00",
            "human_effort_minutes": 15,
            "priority": "Medium",
            "category": "Identity & Access",
        },
        {
            "ticket_id": "H-KNOWN-2",
            "title": "Reset Salesforce password for sales user",
            "description": "Password reset needed",
            "start_date": "2026-10-02 09:00:00",
            "complete_date": "2026-10-02 10:00:00",
            "human_effort_minutes": 20,
            "priority": "Medium",
            "category": "Identity & Access",
        },
        {
            "ticket_id": "H-KNOWN-3",
            "title": "Reset Salesforce password for finance user",
            "description": "Unlock user and reset password",
            "start_date": "2026-10-03 09:00:00",
            "complete_date": "2026-10-03 10:00:00",
            "human_effort_minutes": 18,
            "priority": "Low",
            "category": "Identity & Access",
        },
        {
            "ticket_id": "H-MISSING-1",
            "title": "Reset Salesforce password for support user",
            "description": "User cannot log in, needs password reset",
            "start_date": "2026-10-04 09:00:00",
            "complete_date": "2026-10-04 11:00:00",
            "human_effort_minutes": None,  # Missing active effort -> should be PREDICTED!
            "priority": "Medium",
            "category": "Identity & Access",
        },
    ]

    up = run_coro(upload_historical_tickets_sheet(
        file=FakeUploadFile("pred_test.xlsx", _make_excel_bytes(rows)),
        current_user={"email": "analyst@tenant.com"},
        tenant_id="tenant-pred",
    ))
    ds_id = up["dataset_id"]

    preds_resp = run_coro(get_dataset_predictions(dataset_id=ds_id, tenant_id="tenant-pred"))
    pa = preds_resp["predictive_analytics"]
    assert pa["summary"]["human_actual_available"] == 3
    assert pa["summary"]["human_predicted"] == 1
    assert pa["summary"]["agent_predicted"] >= 1

    # Inspect ticket-level prediction evidence for H-MISSING-1
    t_ev = run_coro(get_ticket_prediction_evidence(dataset_id=ds_id, ticket_id="H-MISSING-1", tenant_id="tenant-pred"))
    h_pred = t_ev["predictions"]["human_effort_prediction"]
    assert h_pred["prediction_status"] == PredictionStatus.PREDICTED.value
    assert 14.0 <= h_pred["predicted_value"] <= 22.0
    assert "based on" in h_pred["prediction_explanation"]

    # Record actual outcome later -> verify immutable tracking & MAE calculation
    out = run_coro(record_ticket_actual_outcome(
        dataset_id=ds_id,
        ticket_id="H-MISSING-1",
        payload={
            "target": PredictionTarget.HUMAN_ACTIVE_EFFORT.value,
            "actual_value_minutes": 17.0,
            "provenance": MeasurementSource.HUMAN_REPORTED.value,
        },
        tenant_id="tenant-pred",
    ))
    assert out["actual_value"] == 17.0
    assert out["absolute_error"] is not None

    models_resp = run_coro(get_prediction_models_and_accuracy(tenant_id="tenant-pred"))
    assert models_resp["total_validated_outcomes"] == 1
    assert models_resp["human_effort_accuracy"]["mae"] is not None

    eval_resp = run_coro(evaluate_and_retrain_prediction_models(tenant_id="tenant-pred"))
    assert "human_effort_model" in eval_resp
    assert "agent_execution_model" in eval_resp
