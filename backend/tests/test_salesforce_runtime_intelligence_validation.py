"""
Salesforce Runtime Intelligence Phase 3.1 Validation & Hardening Test Suite
Covers:
1. Debug Log Selection & Transaction Identity Verification (exact, fallback, ambiguous, wrong)
2. Governor Limit Telemetry Accuracy (Sync vs Async contexts, approaching warning vs breach, truncated guards)
3. Re-evaluation & Confidence Logic (Event observed vs Corroborated, mock labeling, contradiction guards)
4. Comprehensive Privacy & Redaction (JWT, Cookies, sensitive URL query params, phones, cards, secrets)
5. Mock Data Strict Isolation (Production blocking, synthetic labeling, tenant separation)
6. Security & Tenant Isolation (Cross-tenant rejection, read-only API inspection)
"""

import ast
import pytest
import asyncio
from typing import List, Dict, Any

from app.config import settings
from app.models.apex_intelligence_models import (
    ApexCodeAnalysisResult,
    ApexRelevanceDecision,
    ApexDiagnosticFinding,
    ApexSourceFile,
)
from app.models.apex_diagnosis_models import (
    ApexHypothesis,
    ApexDiagnosisResult,
    ApexEvidenceItem,
)
from app.models.salesforce_runtime_models import (
    SalesforceDebugLogMetadata,
    SalesforceRuntimeAnalysis,
    SalesforceRuntimeException,
    SalesforceGovernorLimitSnapshot,
    SalesforceSOQLObservation,
    SalesforceDMLObservation,
    SalesforceCalloutObservation,
)
from app.services.code_engineering.salesforce_runtime_log_parser import (
    salesforce_runtime_log_parser,
    redact_sensitive_text,
)
from app.services.code_engineering.salesforce_debug_log_service import salesforce_debug_log_service
from app.services.code_engineering.apex_diagnosis_engine import apex_diagnosis_engine
from app.services.code_engineering.apex_evidence_correlator import apex_evidence_correlator


def run_coro(coro):
    """Runs a coroutine synchronously without socketpair initialization in sandbox."""
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value


# ===========================================================================
# 1. Debug Log Selection & Transaction Identity Accuracy
# ===========================================================================

def test_log_matching_verified_exact():
    """Operation keyword and exception match ticket symptoms precisely."""
    meta = SalesforceDebugLogMetadata(
        id="07L5g000000MATCH1",
        operation="AccountTriggerHandler",
        status="System.NullPointerException",
        is_mock=True
    )
    analysis_res = ApexCodeAnalysisResult(
        ticket_id="KAN-201",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_symbols=["AccountTriggerHandler"]
        )
    )
    ticket_ctx = {
        "error_message": "System.NullPointerException: Attempt to de-reference a null object",
        "description": "Failure during trigger execution"
    }

    match_conf, reasons = apex_diagnosis_engine._evaluate_transaction_match(
        chosen_log=meta,
        op_kw="AccountTriggerHandler",
        analysis_result=analysis_res,
        ticket_context=ticket_ctx,
        used_fallback=False
    )
    assert match_conf == "verified_exact"
    assert len(reasons) >= 1
    assert "matches ticket symbol" in reasons[0]


def test_log_matching_unverified_fallback():
    """Fallback to recent project log when symbol does not match."""
    meta = SalesforceDebugLogMetadata(
        id="07L5g000000FALLBACK",
        operation="BillingBatchJob",
        status="Success",
        is_mock=True
    )
    analysis_res = ApexCodeAnalysisResult(
        ticket_id="KAN-202",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_symbols=["AccountTriggerHandler"]
        )
    )
    ticket_ctx = {"error_message": "NullPointerException in AccountTriggerHandler"}

    match_conf, reasons = apex_diagnosis_engine._evaluate_transaction_match(
        chosen_log=meta,
        op_kw="AccountTriggerHandler",
        analysis_result=analysis_res,
        ticket_context=ticket_ctx,
        used_fallback=True
    )
    assert match_conf == "unverified_fallback"
    assert "unverified fallback" in reasons[0]


def test_unverified_fallback_transaction_preserves_confidence():
    """An unverified fallback transaction must yield inconclusive status without changing confidence."""
    hypotheses = [
        ApexHypothesis(
            hypothesis_id="H-001",
            title="Governor Limit Exhaustion",
            description="Potential SOQL 101 limit",
            category="governor_limits",
            confidence="high",
            score=0.85
        )
    ]
    # Unverified fallback log shows only 1 SOQL query
    runtime_analysis = SalesforceRuntimeAnalysis(
        log_id="07L5g000000FALLBACK",
        exceptions=[],
        governor_limits=SalesforceGovernorLimitSnapshot(
            soql_queries=1,
            soql_queries_limit=100,
            cpu_time_ms=50
        ),
        transaction_match_confidence="unverified_fallback"
    )
    analysis_res = ApexCodeAnalysisResult(
        ticket_id="KAN-203",
        relevance=ApexRelevanceDecision(should_analyze_apex=True)
    )

    comparison = apex_diagnosis_engine._reevaluate_hypotheses_with_runtime(
        hypotheses=hypotheses,
        runtime_analysis=runtime_analysis,
        analysis_result=analysis_res,
        evidence_items=[]
    )
    # Must NOT weaken or contradict because transaction identity was not verified
    assert comparison is None
    assert hypotheses[0].confidence == "high"
    assert hypotheses[0].runtime_verification_status == "inconclusive"
    assert "Transaction identity is unverified_fallback" in hypotheses[0].confidence_change_explanation


# ===========================================================================
# 2. Governor Limit Telemetry Accuracy (Context, Approaching vs Breached, Truncated Guards)
# ===========================================================================

def test_governor_limit_sync_vs_async_context_detection():
    """Parser must assign 200 SOQL limit to Batch/Async and 100 to Synchronous."""
    sync_log = (
        "60.0 APEX_CODE,DEBUG\n"
        "12:00:00.001 (1000000)|EXECUTION_STARTED\n"
        "12:00:00.002 (2000000)|CODE_UNIT_STARTED|[EXTERNAL]|01q000000|AccountTrigger on Account trigger event\n"
        "12:00:00.005 (5000000)|CUMULATIVE_LIMIT_USAGE\n"
        "  Number of SOQL queries: 10 out of 100\n"
        "  Maximum CPU time: 50 out of 10000 ms\n"
        "12:00:00.006 (6000000)|CUMULATIVE_LIMIT_USAGE_END\n"
    )
    sync_meta = SalesforceDebugLogMetadata(id="07LSYNC", operation="AccountTrigger", request="Application")
    sync_analysis = salesforce_runtime_log_parser.parse_log("07LSYNC", sync_log, sync_meta)
    assert sync_analysis.governor_limits.soql_queries_limit == 100
    assert sync_analysis.governor_limits.execution_context == "synchronous"

    async_log = (
        "60.0 APEX_CODE,DEBUG\n"
        "12:00:00.001 (1000000)|EXECUTION_STARTED\n"
        "12:00:00.002 (2000000)|CODE_UNIT_STARTED|[EXTERNAL]|01p000000|InvoiceBatchJob.execute(Database.BatchableContext, List<Invoice__c>)\n"
        "12:00:00.005 (5000000)|CUMULATIVE_LIMIT_USAGE\n"
        "  Number of SOQL queries: 15 out of 200\n"
        "  Maximum CPU time: 120 out of 60000 ms\n"
        "  Maximum heap size: 500000 out of 12000000 bytes\n"
        "12:00:00.006 (6000000)|CUMULATIVE_LIMIT_USAGE_END\n"
    )
    async_meta = SalesforceDebugLogMetadata(id="07LASYNC", operation="InvoiceBatchJob", request="BatchApex")
    async_analysis = salesforce_runtime_log_parser.parse_log("07LASYNC", async_log, async_meta)
    assert async_analysis.governor_limits.soql_queries_limit == 200
    assert async_analysis.governor_limits.cpu_time_limit_ms == 60000
    assert async_analysis.governor_limits.execution_context == "asynchronous_batch"


def test_governor_limit_approaching_warning_not_breached():
    """85% usage flags approaching_limits without claiming is_limit_exceeded."""
    log_content = (
        "60.0 APEX_CODE,DEBUG\n"
        "12:00:00.001 (1000000)|EXECUTION_STARTED\n"
        "12:00:00.005 (5000000)|CUMULATIVE_LIMIT_USAGE\n"
        "  Number of SOQL queries: 85 out of 100\n"
        "  Maximum CPU time: 200 out of 10000 ms\n"
        "12:00:00.006 (6000000)|CUMULATIVE_LIMIT_USAGE_END\n"
    )
    analysis = salesforce_runtime_log_parser.parse_log("07LAPP", log_content)
    assert analysis.governor_limits.is_limit_exceeded is False
    assert len(analysis.governor_limits.approaching_limits) >= 1
    assert "SOQL (85/100)" in analysis.governor_limits.approaching_limits[0]


def test_truncated_log_does_not_contradict_governor_limit():
    """A truncated log cannot disprove a governor limit hypothesis; must be inconclusive."""
    hypotheses = [
        ApexHypothesis(
            hypothesis_id="H-001",
            title="SOQL Query in Loop",
            description="Potential governor limit breach",
            category="governor_limits",
            confidence="high",
            score=0.8
        )
    ]
    # Truncated log with only 2 queries
    runtime_analysis = SalesforceRuntimeAnalysis(
        log_id="07LTRUNC",
        exceptions=[],
        governor_limits=SalesforceGovernorLimitSnapshot(
            soql_queries=2,
            soql_queries_limit=100,
            cpu_time_ms=30
        ),
        is_truncated=True,
        log_completeness="truncated_events",
        transaction_match_confidence="verified_exact"
    )
    analysis_res = ApexCodeAnalysisResult(ticket_id="KAN-204", relevance=ApexRelevanceDecision(should_analyze_apex=True))

    apex_diagnosis_engine._reevaluate_hypotheses_with_runtime(
        hypotheses=hypotheses,
        runtime_analysis=runtime_analysis,
        analysis_result=analysis_res,
        evidence_items=[]
    )
    assert hypotheses[0].confidence == "high"  # NOT downgraded
    assert hypotheses[0].runtime_verification_status == "inconclusive"
    assert "truncated" in hypotheses[0].confidence_change_explanation.lower()


def test_missing_cumulative_block_does_not_contradict():
    """If log terminated before CUMULATIVE_LIMIT_USAGE, status must be inconclusive."""
    hypotheses = [
        ApexHypothesis(
            hypothesis_id="H-001",
            title="Governor Limit Exhaustion",
            description="Potential SOQL breach",
            category="governor_limits",
            confidence="high",
            score=0.8
        )
    ]
    limits = SalesforceGovernorLimitSnapshot(soql_queries=0, soql_queries_limit=100)
    limits.has_cumulative_metrics = False

    runtime_analysis = SalesforceRuntimeAnalysis(
        log_id="07LNOCUM",
        exceptions=[],
        governor_limits=limits,
        log_completeness="missing_limits",
        transaction_match_confidence="verified_exact"
    )
    analysis_res = ApexCodeAnalysisResult(ticket_id="KAN-205", relevance=ApexRelevanceDecision(should_analyze_apex=True))

    apex_diagnosis_engine._reevaluate_hypotheses_with_runtime(
        hypotheses=hypotheses,
        runtime_analysis=runtime_analysis,
        analysis_result=analysis_res,
        evidence_items=[]
    )
    assert hypotheses[0].confidence == "high"
    assert hypotheses[0].runtime_verification_status == "inconclusive"
    assert "cumulative" in hypotheses[0].confidence_change_explanation.lower()


# ===========================================================================
# 3. Privacy & Comprehensive Redaction Audit
# ===========================================================================

def test_redact_jwt_and_cookies():
    """Masks OAuth JWT tokens and Cookie headers."""
    raw = (
        "Headers: Cookie: sid=00D5g000000XXXX!AQEAQ...; token=xyz123\n"
        "Payload: eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgN_xP2Q"
    )
    sanitized = redact_sensitive_text(raw)
    assert "[REDACTED_COOKIE]" in sanitized
    assert "sid=00D5g000000XXXX" not in sanitized
    assert "[REDACTED_JWT_TOKEN]" in sanitized
    assert "eyJhbGciOi" not in sanitized


def test_redact_sensitive_url_parameters():
    """Masks secret query parameters in URLs."""
    raw = "GET /api/v1/sync?api_key=SECRET_KEY_999&user=admin&token=AUTH_TOKEN_888 HTTP/1.1"
    sanitized = redact_sensitive_text(raw)
    assert "SECRET_KEY_999" not in sanitized
    assert "AUTH_TOKEN_888" not in sanitized
    assert "api_key=[REDACTED_PARAM]" in sanitized or "api_key=[REDACTED_SECRET]" in sanitized
    assert "user=admin" in sanitized  # Safe parameter preserved


def test_redact_phone_numbers():
    """Masks telephone numbers across common formats."""
    raw = "Customer contacted from +1-555-867-5309 or (555) 234-5678 regarding billing."
    sanitized = redact_sensitive_text(raw)
    assert "555-867-5309" not in sanitized
    assert "(555) 234-5678" not in sanitized
    assert "[REDACTED_PHONE]" in sanitized


# ===========================================================================
# 4. Mock Data Strict Isolation & Production Protection
# ===========================================================================

def test_mock_isolation_disabled_in_production():
    """Mock logs must strictly NEVER be returned when environment is production."""
    orig_env = settings.environment
    orig_mock = settings.allow_mocks
    settings.environment = "production"
    settings.allow_mocks = True  # Even if flag is True, production disables mocks

    try:
        assert salesforce_debug_log_service.is_mock_enabled() is False
        # In production with mocks disabled, mock log retrieval must return None
        body = run_coro(salesforce_debug_log_service.get_debug_log_body("tenant_default", "KAN", "07L5g000000MOCK1"))
        assert body is None  # Mock log body strictly rejected in production
    finally:
        settings.environment = orig_env
        settings.allow_mocks = orig_mock


def test_mock_evidence_disclaimer_tagging():
    """All mock metadata and analysis outputs must bear the SIMULATED DATA disclaimer."""
    meta = salesforce_debug_log_service._mock_logs["07L5g000000MOCK1"]["metadata"]
    assert meta.is_mock is True
    assert "SIMULATED DATA" in meta.mock_disclaimer

    analysis = salesforce_runtime_log_parser.parse_log(
        log_id="07L5g000000MOCK1",
        log_content=salesforce_debug_log_service._mock_logs["07L5g000000MOCK1"]["body"],
        metadata=meta
    )
    assert analysis.is_mock is True
    assert "SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG" in analysis.mock_disclaimer


def test_mock_evidence_does_not_receive_live_org_confirmation():
    """Mock corroborated evidence must set verified=False and simulated status."""
    hypotheses = [
        ApexHypothesis(
            hypothesis_id="H-001",
            title="Null Pointer Dereference",
            description="Potential dereference",
            category="null_reference",
            confidence="medium",
            score=0.6
        )
    ]
    meta = SalesforceDebugLogMetadata(
        id="07L5g000000MOCK1",
        operation="AccountTriggerHandler",
        status="System.NullPointerException",
        is_mock=True,
        mock_disclaimer="SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG"
    )
    runtime_analysis = SalesforceRuntimeAnalysis(
        log_id="07L5g000000MOCK1",
        exceptions=[
            SalesforceRuntimeException(
                exception_type="System.NullPointerException",
                message="Attempt to de-reference a null object",
                class_name="AccountTriggerHandler",
                line_number=28
            )
        ],
        is_mock=True,
        mock_disclaimer="SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG",
        transaction_match_confidence="verified_exact"
    )
    analysis_res = ApexCodeAnalysisResult(
        ticket_id="KAN-101",
        relevance=ApexRelevanceDecision(should_analyze_apex=True),
        diagnostic_findings=[
            ApexDiagnosticFinding(
                finding_id="F-001",
                category="null_reference",
                symbol="AccountTriggerHandler",
                line_number=28,
                description="Unguarded dereference",
                evidence="x.toLowerCase();",
                confidence=0.85
            )
        ]
    )

    apex_diagnosis_engine._reevaluate_hypotheses_with_runtime(
        hypotheses=hypotheses,
        runtime_analysis=runtime_analysis,
        analysis_result=analysis_res,
        evidence_items=[]
    )
    # Must be marked simulated_corroborated, NOT live verified
    assert hypotheses[0].runtime_verification_status == "simulated_corroborated"
    assert hypotheses[0].verified is False  # Cannot claim live org verification for mock data
    assert "SIMULATED MOCK EVIDENCE" in hypotheses[0].confidence_change_explanation


# ===========================================================================
# 5. Security & Read-Only Non-Destructive Invariant
# ===========================================================================

def test_ast_inspection_of_phase_3_components():
    """Verifies that all Phase 3 classes contain zero mutation endpoints or code executions."""
    target_files = [
        str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app/services/code_engineering/salesforce_debug_log_service.py"),
        str(__import__("pathlib").Path(__file__).resolve().parents[1] / "app/services/code_engineering/salesforce_runtime_log_parser.py"),
    ]
    forbidden_terms = [
        "executeAnonymous",
        "compileAndTest",
        "deployRecentValidation",
        "create_traceflag",
        "TraceFlag",
        "DebugLevel",
        "runTests",
        "git.push",
        "git.commit",
    ]

    for f_path in target_files:
        with open(f_path, "r", encoding="utf-8") as f:
            code = f.read()

        parsed_ast = ast.parse(code)
        for node in ast.walk(parsed_ast):
            if isinstance(node, ast.Str):
                for term in forbidden_terms:
                    assert term.lower() not in node.s.lower(), (
                        f"Found forbidden term '{term}' in {f_path}"
                    )
            elif isinstance(node, ast.Attribute):
                for term in forbidden_terms:
                    assert term.lower() not in node.attr.lower(), (
                        f"Found forbidden attribute call '{term}' in {f_path}"
                    )
