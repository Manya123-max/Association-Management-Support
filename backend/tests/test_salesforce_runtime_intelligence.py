"""
Test Suite for Salesforce Runtime Intelligence (Phase 3)
Verifies:
1. Deterministic Runtime Log Parser (exceptions, SOQL, DML, limits, execution flow, redaction).
2. PII, Token, Secret, and Authorization Header Redaction.
3. Read-Only Debug Log Retrieval Service & Bounded Limits.
4. Tenant Scoping & Cross-Tenant Access Rejection.
5. Runtime Evidence Correlator (corroboration with source, N+1 query loops).
6. Diagnosis Re-evaluation (confidence elevation, contradiction, comparison).
7. Read-Only Safety Boundary & Call Path Inspection.
"""

import ast
import inspect
from pathlib import Path
import pytest
from typing import Dict, Any, List

from app.config import settings
from app.models.apex_intelligence_models import (
    ApexCodeAnalysisResult,
    ApexRelevanceDecision,
    ApexSourceStructure,
    ApexSourceFile,
    ApexDiagnosticFinding,
    ApexSymbol,
    ApexExecutionBoundary
)
from app.models.apex_diagnosis_models import (
    ApexDiagnosisResult,
    ApexHypothesis,
    ApexEvidenceItem
)
from app.models.salesforce_runtime_models import (
    SalesforceDebugLogMetadata,
    SalesforceRuntimeAnalysis,
    SalesforceRuntimeException,
    SalesforceGovernorLimitSnapshot,
    SalesforceSOQLObservation
)
from app.services.code_engineering.salesforce_runtime_log_parser import (
    salesforce_runtime_log_parser,
    redact_sensitive_text
)
from app.services.code_engineering.salesforce_debug_log_service import (
    salesforce_debug_log_service
)
from app.services.code_engineering.apex_evidence_correlator import (
    apex_evidence_correlator
)
from app.services.code_engineering.apex_diagnosis_engine import (
    apex_diagnosis_engine
)


def run_coro(coro):
    """Runs a coroutine synchronously without socketpair initialization in sandbox."""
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


# ---------------------------------------------------------------------------
# 1. Deterministic Parser Tests
# ---------------------------------------------------------------------------

def test_parse_null_pointer_exception_and_stack_trace():
    """Verify parsing of System.NullPointerException and stack frames."""
    raw_log = (
        "60.0 APEX_CODE,FINEST;APEX_PROFILING,INFO\n"
        "12:00:00.001 (1000)|EXECUTION_STARTED\n"
        "12:00:00.002 (2000)|CODE_UNIT_STARTED|[EXTERNAL]|01q5g000000XXXX|AccountTrigger on Account trigger event BEFORE_UPDATE\n"
        "12:00:00.005 (5000)|METHOD_ENTRY|[10]|01p5g000000YYYY|AccountTriggerHandler.handleBeforeUpdate(List<Account>)\n"
        "12:00:00.020 (20000)|EXCEPTION_THROWN|[28]|System.NullPointerException: Attempt to de-reference a null object\n"
        "12:00:00.021 (21000)|FATAL_ERROR|System.NullPointerException: Attempt to de-reference a null object\n"
        "Class.AccountTriggerHandler.handleBeforeUpdate: line 28, column 1\n"
        "Trigger.AccountTrigger: line 6, column 1\n"
        "12:00:00.030 (30000)|CUMULATIVE_LIMIT_USAGE\n"
        "  Number of SOQL queries: 2 out of 100\n"
        "  Number of DML statements: 0 out of 150\n"
        "  Maximum CPU time: 45 out of 10000 ms\n"
        "  Maximum heap size: 10200 out of 6000000 bytes\n"
        "12:00:00.031 (31000)|CUMULATIVE_LIMIT_USAGE_END\n"
    )

    analysis = salesforce_runtime_log_parser.parse_log("07L5g000000TEST1", raw_log)
    assert analysis.status == "completed"
    assert len(analysis.exceptions) >= 1

    exc = analysis.exceptions[0]
    assert exc.exception_type == "System.NullPointerException"
    assert "Attempt to de-reference a null object" in exc.message
    assert exc.class_name == "AccountTriggerHandler"
    assert exc.method_name == "handleBeforeUpdate"
    assert exc.line_number == 28
    assert exc.column_number == 1
    assert "Class.AccountTriggerHandler.handleBeforeUpdate: line 28" in exc.stack_trace

    # Cumulative limits
    assert analysis.governor_limits is not None
    assert analysis.governor_limits.soql_queries == 2
    assert analysis.governor_limits.cpu_time_ms == 45


def test_parse_governor_limit_exception_and_soql_frequency():
    """Verify parsing of 101 SOQL queries and repetitive query loop detection."""
    raw_log = (
        "60.0 APEX_CODE,FINEST\n"
        "12:00:00.001 (1000)|EXECUTION_STARTED\n"
    )
    for i in range(1, 102):
        raw_log += f"12:00:00.{i:03d} ({i*1000})|SOQL_EXECUTE_BEGIN|[35]|Aggregations:0|SELECT Id FROM Contact WHERE AccountId = '0015g0000000001'\n"
        raw_log += f"12:00:00.{i:03d} ({i*1000+500})|SOQL_EXECUTE_END|[35]|Rows:1\n"

    raw_log += (
        "12:00:01.000 (1000000)|EXCEPTION_THROWN|[35]|System.LimitException: Too many SOQL queries: 101\n"
        "12:00:01.001 (1001000)|FATAL_ERROR|System.LimitException: Too many SOQL queries: 101\n"
        "Class.MemberBatch.execute: line 35, column 1\n"
        "12:00:01.010 (1010000)|CUMULATIVE_LIMIT_USAGE\n"
        "  Number of SOQL queries: 101 out of 100 ******* CLOSE TO LIMIT\n"
        "  Maximum CPU time: 650 out of 10000 ms\n"
        "12:00:01.011 (1011000)|CUMULATIVE_LIMIT_USAGE_END\n"
    )

    analysis = salesforce_runtime_log_parser.parse_log("07L5g000000TEST2", raw_log)
    assert len(analysis.exceptions) >= 1
    exc = analysis.exceptions[0]
    assert exc.exception_type == "System.LimitException"
    assert "Too many SOQL queries: 101" in exc.message
    assert exc.line_number == 35

    assert len(analysis.soql_observations) == 1
    soql_obs = analysis.soql_observations[0]
    assert soql_obs.count == 101
    assert soql_obs.is_in_loop_suspect is True
    assert 35 in soql_obs.line_numbers

    assert analysis.governor_limits.soql_queries == 101
    assert analysis.governor_limits.soql_queries_limit == 100


def test_parse_dml_and_callout_events():
    """Verify parsing of DML statements and external callout events."""
    raw_log = (
        "60.0 APEX_CODE,DEBUG\n"
        "12:00:00.005 (5000)|DML_BEGIN|[42]|Op:Insert|Type:Case|Rows:3\n"
        "12:00:00.010 (10000)|CALLOUT_REQUEST|[50]|https://api.external-service.com/v1/notify?key=SECRET123|POST\n"
        "12:00:00.020 (20000)|CALLOUT_RESPONSE|[50]|Status:200\n"
    )

    analysis = salesforce_runtime_log_parser.parse_log("07L5g000000TEST3", raw_log)
    assert len(analysis.dml_observations) == 1
    dml = analysis.dml_observations[0]
    assert dml.operation == "Insert"
    assert dml.object_name == "Case"
    assert dml.rows == 3
    assert dml.line_number == 42

    assert len(analysis.callout_observations) == 1
    callout = analysis.callout_observations[0]
    assert callout.method == "POST"
    assert "https://api.external-service.com/v1/notify" in callout.endpoint
    assert "SECRET123" not in callout.endpoint  # Query secret redacted


def test_redact_sensitive_text():
    """Verify redaction of bearer tokens, session IDs, email addresses, credit cards, and passwords."""
    raw_text = (
        "User email: john.doe@company.com attempted login with "
        "password = 'SuperSecret123!' and Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.test and "
        "session ID 00D5g000000ABCDEF!AQ4AQH.SecretSessionKeyLongStringHere and card 4111 2222 3333 4444"
    )
    redacted = redact_sensitive_text(raw_text)
    assert "john.doe@company.com" not in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "SuperSecret123!" not in redacted
    assert "[REDACTED_SECRET]" in redacted
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    assert "[REDACTED_AUTH_HEADER]" in redacted or "[REDACTED_TOKEN]" in redacted
    assert "SecretSessionKeyLongStringHere" not in redacted
    assert "[REDACTED_SESSION_ID]" in redacted
    assert "4111 2222 3333 4444" not in redacted
    assert "[REDACTED_CARD]" in redacted


def test_empty_and_truncated_log_handling():
    """Verify graceful handling of empty content and maximum event truncation."""
    empty_analysis = salesforce_runtime_log_parser.parse_log("07L_EMPTY", "")
    assert empty_analysis.status == "empty"
    assert len(empty_analysis.parsing_limitations) >= 1

    orig_limit = settings.salesforce_runtime_max_events
    try:
        settings.salesforce_runtime_max_events = 5
        long_log = "\n".join([f"12:00:00.{i:03d} ({i*1000})|USER_DEBUG|[1]|DEBUG|Line {i}" for i in range(20)])
        trunc_analysis = salesforce_runtime_log_parser.parse_log("07L_TRUNC", long_log)
        assert trunc_analysis.status == "truncated"
        assert trunc_analysis.is_truncated is True
        assert any("threshold" in lim.lower() for lim in trunc_analysis.parsing_limitations)
    finally:
        settings.salesforce_runtime_max_events = orig_limit


# ---------------------------------------------------------------------------
# 2. Retrieval Service & Tenant Scoping Tests
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _offline_salesforce(monkeypatch):
    """Keep these tests on the in-memory mock logs even when .env contains real Salesforce credentials."""
    from app.services.salesforce_service import salesforce_service as _sf
    monkeypatch.setattr(_sf, "sf", None, raising=False)
    monkeypatch.setattr(_sf, "_connected", False, raising=False)
    monkeypatch.setattr(_sf, "is_configured", lambda: False)


def test_salesforce_debug_log_service_mock_retrieval():
    """Verify listing and retrieving mock debug logs for authorized projects."""
    orig_mock = settings.allow_mocks
    settings.allow_mocks = True
    try:
        logs = run_coro(
            salesforce_debug_log_service.list_debug_logs(
                tenant_id="tenant_default",
                jira_project_key="KAN"
            )
        )
        assert len(logs) >= 1
        assert any(l.id == "07L5g000000MOCK1" for l in logs)

        body = run_coro(
            salesforce_debug_log_service.get_debug_log_body(
                tenant_id="tenant_default",
                jira_project_key="KAN",
                log_id="07L5g000000MOCK1"
            )
        )
        assert body is not None
        assert "NullPointerException" in body
    finally:
        settings.allow_mocks = orig_mock


def test_salesforce_debug_log_service_cross_tenant_rejection():
    """Verify that accessing logs under an unauthorized tenant raises PermissionError."""
    with pytest.raises((ValueError, PermissionError)):
        run_coro(
            salesforce_debug_log_service.get_org_context(
                tenant_id="tenant_attacker",
                jira_project_key="KAN"
            )
        )


# ---------------------------------------------------------------------------
# 3. Evidence Correlation Tests
# ---------------------------------------------------------------------------

def test_evidence_correlation_with_runtime_analysis():
    """Verify that runtime exceptions and telemetry map to EV-RT-* evidence items."""
    analysis_res = ApexCodeAnalysisResult(
        ticket_id="KAN-101",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_symbols=["AccountTriggerHandler"]
        ),
        files_inspected=[
            ApexSourceFile(
                path="force-app/main/default/classes/AccountTriggerHandler.cls",
                content="public class AccountTriggerHandler { public static void handle() { String x = null; x.toLowerCase(); } }",
                source_type="class",
                size_bytes=100
            )
        ]
    )

    runtime_analysis = SalesforceRuntimeAnalysis(
        log_id="07L5g000000TEST_CORR",
        exceptions=[
            SalesforceRuntimeException(
                exception_type="System.NullPointerException",
                message="Attempt to de-reference a null object",
                class_name="AccountTriggerHandler",
                method_name="handle",
                line_number=28
            )
        ],
        governor_limits=SalesforceGovernorLimitSnapshot(
            soql_queries=2,
            soql_queries_limit=100,
            cpu_time_ms=40
        )
    )

    evidence_items = apex_evidence_correlator.correlate(
        analysis_result=analysis_res,
        ticket_context={"summary": "Null pointer in account update"},
        runtime_analysis=runtime_analysis
    )

    rt_evidence = [e for e in evidence_items if e.source == "runtime_debug_log"]
    assert len(rt_evidence) >= 2

    exc_item = next(e for e in rt_evidence if e.evidence_id.startswith("EV-RT-EXC"))
    assert "System.NullPointerException" in exc_item.description
    assert exc_item.file_path == "force-app/main/default/classes/AccountTriggerHandler.cls"
    assert exc_item.verified is True

    gov_item = next(e for e in rt_evidence if e.evidence_id.startswith("EV-RT-GOV"))
    assert "2/100 SOQL" in gov_item.description


# ---------------------------------------------------------------------------
# 4. Diagnosis Re-evaluation Tests
# ---------------------------------------------------------------------------

def test_diagnosis_reevaluation_elevates_confidence():
    """Verify that matching runtime exception promotes confidence from medium to high and runtime_confirmed."""
    orig_hypotheses = [
        ApexHypothesis(
            hypothesis_id="H-001",
            title="Null Pointer Dereference",
            description="Potential dereference in trigger handler",
            category="null_reference",
            confidence="medium",
            score=0.6,
            affected_components=["AccountTriggerHandler"]
        )
    ]

    runtime_analysis = SalesforceRuntimeAnalysis(
        log_id="07L5g000000ELEV",
        exceptions=[
            SalesforceRuntimeException(
                exception_type="System.NullPointerException",
                message="Attempt to de-reference a null object",
                class_name="AccountTriggerHandler",
                line_number=28
            )
        ]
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
                confidence=0.8
            )
        ]
    )

    comparison = apex_diagnosis_engine._reevaluate_hypotheses_with_runtime(
        hypotheses=orig_hypotheses,
        runtime_analysis=runtime_analysis,
        analysis_result=analysis_res,
        evidence_items=[]
    )

    updated_h = orig_hypotheses[0]
    assert updated_h.confidence == "high"
    assert updated_h.previous_confidence == "medium"
    assert updated_h.runtime_verification_status == "runtime_confirmed"
    assert updated_h.verified is True
    assert comparison is not None
    assert comparison["before_confidence"] == "medium"
    assert comparison["after_confidence"] == "high"


def test_diagnosis_reevaluation_weakens_governor_limits_when_contradicted():
    """Verify that low query counts in debug log weaken an uncorroborated governor limit hypothesis."""
    orig_hypotheses = [
        ApexHypothesis(
            hypothesis_id="H-001",
            title="SOQL Query in Loop",
            description="Potential governor limit violation from static loop query",
            category="governor_limits",
            confidence="high",
            score=0.8,
            affected_components=["AccountTriggerHandler"]
        )
    ]

    # Debug log shows only 1 SOQL query and low CPU, with NO LimitException
    runtime_analysis = SalesforceRuntimeAnalysis(
        log_id="07L5g000000CONTRADICT",
        exceptions=[],
        governor_limits=SalesforceGovernorLimitSnapshot(
            soql_queries=1,
            soql_queries_limit=100,
            cpu_time_ms=30
        )
    )

    analysis_res = ApexCodeAnalysisResult(ticket_id="KAN-101", relevance=ApexRelevanceDecision(should_analyze_apex=True))

    comparison = apex_diagnosis_engine._reevaluate_hypotheses_with_runtime(
        hypotheses=orig_hypotheses,
        runtime_analysis=runtime_analysis,
        analysis_result=analysis_res,
        evidence_items=[]
    )

    updated_h = orig_hypotheses[0]
    assert updated_h.confidence == "medium"  # Weakened from high
    assert updated_h.previous_confidence == "high"
    assert updated_h.runtime_verification_status == "runtime_contradicted"
    assert comparison is not None
    assert comparison["before_confidence"] == "high"
    assert comparison["after_confidence"] == "medium"


# ---------------------------------------------------------------------------
# 5. Full End-to-End Diagnosis Integration Test
# ---------------------------------------------------------------------------

def test_full_e2e_apex_diagnosis_with_runtime_intelligence():
    """Verify diagnose_ticket with Phase 3 runtime intelligence enabled."""
    orig_diag_enabled = settings.apex_diagnosis_enabled
    orig_rt_enabled = settings.salesforce_runtime_intelligence_enabled
    orig_mock = settings.allow_mocks
    settings.apex_diagnosis_enabled = True
    settings.salesforce_runtime_intelligence_enabled = True
    settings.allow_mocks = True

    try:
        # Provide ticket context matching mock log 1
        ticket_context = {
            "summary": "NullPointerException in AccountTriggerHandler line 28",
            "description": "User experienced Attempt to de-reference a null object when updating account",
            "error_message": "System.NullPointerException: Attempt to de-reference a null object"
        }

        analysis_res = ApexCodeAnalysisResult(
            ticket_id="KAN-101",
            relevance=ApexRelevanceDecision(
                should_analyze_apex=True,
                extracted_symbols=["AccountTriggerHandler"],
                extracted_exception="System.NullPointerException"
            ),
            files_inspected=[
                ApexSourceFile(
                    path="force-app/main/default/classes/AccountTriggerHandler.cls",
                    content="public class AccountTriggerHandler { public static void handle() { String x = null; x.toLowerCase(); } }",
                    source_type="class",
                    size_bytes=100
                )
            ],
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

        result: ApexDiagnosisResult = run_coro(
            apex_diagnosis_engine.diagnose_ticket(
                ticket_id="KAN-101",
                ticket_context=ticket_context,
                tenant_id="tenant_default",
                analysis_result=analysis_res,
                include_runtime=True
            )
        )

        assert result.diagnosis_status == "completed"
        assert result.runtime_investigation_status == "analyzed"
        assert len(result.debug_logs_analyzed) >= 1
        assert result.primary_hypothesis is not None
        assert result.primary_hypothesis.category == "null_reference"
        assert result.primary_hypothesis.confidence == "high"
        assert result.primary_hypothesis.runtime_verification_status in (
            "runtime_confirmed", "runtime_supported", "simulated_corroborated", "simulated_supported"
        )
        assert result.is_mock is True
        assert result.runtime_analysis is not None
        assert result.execution_boundary.code_modified is False
        assert result.execution_boundary.salesforce_org_modified is False

        # Diagnostic plan has runtime inspection step
        assert len(result.diagnostic_plan) >= 1
        assert any("Review Salesforce Debug Log" in step.action for step in result.diagnostic_plan)

    finally:
        settings.apex_diagnosis_enabled = orig_diag_enabled
        settings.salesforce_runtime_intelligence_enabled = orig_rt_enabled
        settings.allow_mocks = orig_mock


# ---------------------------------------------------------------------------
# 6. Read-Only Safety Boundary & Call-Path Inspection
# ---------------------------------------------------------------------------

def test_phase_3_strictly_read_only_code_inspection():
    """
    Statically analyzes Phase 3 Python files via AST to guarantee that ZERO
    write, mutation, execution, or deployment methods exist in the codebase.
    """
    prohibited_function_names = {
        "create_trace_flag",
        "set_debug_level",
        "update_debug_level",
        "execute_anonymous",
        "execute_test",
        "run_test",
        "deploy_metadata",
        "create_branch",
        "commit_file",
        "push_commit",
        "create_pull_request"
    }

    files_to_check = [
        (Path(__file__).resolve().parents[1] / "app/services/code_engineering/salesforce_debug_log_service.py"),
        (Path(__file__).resolve().parents[1] / "app/services/code_engineering/salesforce_runtime_log_parser.py"),
        (Path(__file__).resolve().parents[1] / "app/services/code_engineering/apex_evidence_correlator.py"),
        (Path(__file__).resolve().parents[1] / "app/services/code_engineering/apex_diagnosis_engine.py"),
    ]

    for file_path in files_to_check:
        assert file_path.exists(), f"File {file_path} must exist."
        tree = ast.parse(file_path.read_text(encoding="utf-8"))

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                assert node.name not in prohibited_function_names, (
                    f"PROHIBITED MUTATION METHOD FOUND: {node.name} in {file_path}"
                )
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    assert node.func.id not in prohibited_function_names, (
                        f"PROHIBITED MUTATION CALL FOUND: {node.func.id} in {file_path}"
                    )
                elif isinstance(node.func, ast.Attribute):
                    assert node.func.attr not in prohibited_function_names, (
                        f"PROHIBITED MUTATION CALL FOUND: {node.func.attr} in {file_path}"
                    )
