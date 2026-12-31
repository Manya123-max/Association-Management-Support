"""
Comprehensive Test Suite for Phase 2: Salesforce Apex Diagnosis Engine
Validates:
- Evidence Correlation across ticket symptoms, stack frames, source symbols, and static hazards
- Hypothesis Generation across the 7 Apex defect categories
- Explainable Confidence Scoring and Missing Evidence tracking
- Actionable Diagnostic Plan and Educational Manual Remediation Steps
- Resolution Guidance and Live API integration
- Graceful Fallback and Feature Flag gating (APEX_DIAGNOSIS_ENABLED)
- Strict Read-Only Boundary and Zero Mutation verification
"""

import sys
import os
import inspect
from pathlib import Path
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

backend_path = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_path not in sys.path:
    sys.path.insert(0, backend_path)

from app.config import settings
from app.models.apex_intelligence_models import (
    ApexRelevanceDecision,
    ApexSourceFile,
    ApexSymbol,
    ApexDependency,
    ApexDiagnosticFinding,
    ApexSourceStructure,
    ApexExecutionBoundary,
    ApexCodeAnalysisResult,
)
from app.models.apex_diagnosis_models import (
    ApexEvidenceItem,
    ApexHypothesis,
    ApexDiagnosticStep,
    ApexManualResolutionStep,
    ApexDiagnosisResult,
)
from app.services.code_engineering.apex_evidence_correlator import apex_evidence_correlator
from app.services.code_engineering.apex_diagnosis_engine import apex_diagnosis_engine


def run_coroutine(coro):
    """Executes a coroutine cleanly without requiring network loopback socketpairs."""
    result = None
    stack = [coro]
    val = None
    while stack:
        curr = stack[-1]
        try:
            nxt = curr.send(val)
            val = None
            if hasattr(nxt, '__await__'):
                stack.append(nxt.__await__())
            elif hasattr(nxt, 'send'):
                stack.append(nxt)
            else:
                val = nxt
        except StopIteration as ex:
            stack.pop()
            val = ex.value
            if not stack:
                result = val
    return result


# ==============================================================================
# FIXTURES & HELPERS
# ==============================================================================

@pytest.fixture
def mock_analysis_null_pointer():
    """Generates an ApexCodeAnalysisResult for a NullPointerException scenario."""
    return ApexCodeAnalysisResult(
        ticket_id="KAN-101",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            confidence=0.95,
            reason="Detected NullPointerException stack trace",
            detected_indicators=["System.NullPointerException", "Class.AccountService.updateAccount"],
            extracted_symbols=["AccountService"],
            extracted_exception="System.NullPointerException",
            extracted_method="updateAccount",
            extracted_line_number=42,
            stack_frames=[
                {
                    "kind": "Class",
                    "symbol": "AccountService",
                    "method": "updateAccount",
                    "line": 42,
                    "column": 1,
                    "raw": "Class.AccountService.updateAccount: line 42, column 1"
                }
            ]
        ),
        repository_resolved="org/salesforce-repo",
        files_inspected=[
            ApexSourceFile(
                path="force-app/main/default/classes/AccountService.cls",
                source_type="class",
                size_bytes=1200,
                content_preview="public with sharing class AccountService {\n  public static void updateAccount(Id accId) {\n    Account a = [SELECT Id FROM Account WHERE Id = :accId];\n  }\n}"
            )
        ],
        structure=ApexSourceStructure(
            parsing_status="complete",
            symbols=[
                ApexSymbol(name="AccountService", kind="class", file_path="force-app/main/default/classes/AccountService.cls", line_number=1),
                ApexSymbol(name="updateAccount", kind="method", file_path="force-app/main/default/classes/AccountService.cls", line_number=2)
            ],
            dependencies=[
                ApexDependency(source_symbol="AccountService", target_symbol="Account", dependency_type="soql_from", file_path="force-app/main/default/classes/AccountService.cls", line_number=3)
            ]
        ),
        diagnostic_findings=[
            ApexDiagnosticFinding(
                finding_id="APEX-NULL-001",
                category="null_pointer",
                finding_type="potential_hazard",
                description="Unguarded map access or lookup dereference detected",
                source_file="force-app/main/default/classes/AccountService.cls",
                symbol="AccountService.updateAccount",
                line_number=42,
                evidence="Contact c = contactMap.get(accId); String email = c.Email;",
                confidence=0.85
            )
        ],
        status="success"
    )


@pytest.fixture
def mock_analysis_governor_limit():
    """Generates an ApexCodeAnalysisResult for a SOQL 101 Governor Limit scenario."""
    return ApexCodeAnalysisResult(
        ticket_id="KAN-102",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            confidence=0.95,
            reason="Detected LimitException Too many SOQL queries: 101",
            detected_indicators=["System.LimitException", "Too many SOQL queries: 101"],
            extracted_symbols=["OrderProcessor"],
            extracted_exception="System.LimitException",
            extracted_method="processOrders",
            extracted_line_number=88,
            stack_frames=[
                {
                    "kind": "Class",
                    "symbol": "OrderProcessor",
                    "method": "processOrders",
                    "line": 88,
                    "column": 1,
                    "raw": "Class.OrderProcessor.processOrders: line 88, column 1"
                }
            ]
        ),
        repository_resolved="org/salesforce-repo",
        files_inspected=[
            ApexSourceFile(
                path="force-app/main/default/classes/OrderProcessor.cls",
                source_type="class",
                size_bytes=2400
            )
        ],
        structure=ApexSourceStructure(
            parsing_status="complete",
            symbols=[
                ApexSymbol(name="OrderProcessor", kind="class", file_path="force-app/main/default/classes/OrderProcessor.cls", line_number=1)
            ]
        ),
        diagnostic_findings=[
            ApexDiagnosticFinding(
                finding_id="APEX-GOV-001",
                category="governor_limit",
                finding_type="potential_hazard",
                description="SOQL query inside loop detected in method 'processOrders'",
                source_file="force-app/main/default/classes/OrderProcessor.cls",
                symbol="OrderProcessor.processOrders",
                line_number=88,
                evidence="for (Order o : orders) { OrderItem item = [SELECT Id FROM OrderItem WHERE OrderId = :o.Id]; }",
                confidence=0.90
            )
        ],
        status="success"
    )


# ==============================================================================
# SECTION A: EVIDENCE CORRELATION
# ==============================================================================

def test_evidence_correlation_aligns_stack_trace_and_source(mock_analysis_null_pointer):
    """Verifies that evidence correlator extracts traceable items from ticket, stack trace, and code."""
    ticket_context = {
        "summary": "Case update failing with NullPointerException on Account lookup",
        "description": "User clicks Save and encounters: Class.AccountService.updateAccount: line 42, column 1",
        "error_message": "System.NullPointerException: Attempt to de-reference a null object"
    }

    evidence = apex_evidence_correlator.correlate(mock_analysis_null_pointer, ticket_context)
    assert len(evidence) >= 4

    types = [e.evidence_type for e in evidence]
    assert "ticket_symptom" in types
    assert "exception_message" in types
    assert "stack_trace_frame" in types
    assert "static_analysis_hazard" in types

    # Stack trace frame verified because AccountService.cls was retrieved from GitHub
    stk_item = next(e for e in evidence if e.evidence_type == "stack_trace_frame")
    assert stk_item.verified is True
    assert stk_item.line_number == 42
    assert "AccountService.updateAccount" in stk_item.symbol

    # Hazard item aligns directly with stack frame line 42
    haz_item = next(e for e in evidence if e.evidence_type == "static_analysis_hazard")
    assert haz_item.verified is True
    assert haz_item.confidence == "high"


def test_evidence_correlation_handles_unverified_missing_source():
    """Verifies that stack frames without retrieved source files are not marked verified."""
    unverified_res = ApexCodeAnalysisResult(
        ticket_id="KAN-103",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_exception="System.NullPointerException",
            stack_frames=[
                {"kind": "Class", "symbol": "ExternalMissingService", "method": "doCall", "line": 15}
            ]
        ),
        files_inspected=[],  # Repository did not contain this file
        structure=ApexSourceStructure(),
        diagnostic_findings=[],
        status="partial"
    )

    evidence = apex_evidence_correlator.correlate(unverified_res, {"summary": "Error in ExternalMissingService"})
    stk_item = next(e for e in evidence if e.evidence_type == "stack_trace_frame")
    assert stk_item.verified is False
    assert stk_item.file_path is None


# ==============================================================================
# SECTION B: HYPOTHESIS GENERATION ACROSS 7 CATEGORIES
# ==============================================================================

def test_hypothesis_generation_null_reference(mock_analysis_null_pointer):
    """Verifies that NullPointerException with aligned hazard generates null_reference primary hypothesis."""
    ticket_context = {
        "summary": "Case update failing with NullPointerException",
        "description": "Class.AccountService.updateAccount: line 42, column 1"
    }

    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-101",
            ticket_context=ticket_context,
            analysis_result=mock_analysis_null_pointer
        ))

    assert diag.diagnosis_status == "completed"
    assert diag.primary_hypothesis is not None
    assert diag.primary_hypothesis.category == "null_reference"
    assert diag.primary_hypothesis.confidence == "high"
    assert diag.primary_hypothesis.verified is False  # Never claim runtime verified without live confirmation
    assert len(diag.primary_hypothesis.supporting_evidence_ids) >= 2
    assert len(diag.primary_hypothesis.missing_evidence) >= 1
    assert "AccountService" in diag.affected_components


def test_hypothesis_generation_governor_limits(mock_analysis_governor_limit):
    """Verifies that LimitException 101 generates governor_limits primary hypothesis."""
    ticket_context = {
        "summary": "Batch processing fails: System.LimitException: Too many SOQL queries: 101",
        "description": "Occurs when uploading orders via DataLoader"
    }

    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-102",
            ticket_context=ticket_context,
            analysis_result=mock_analysis_governor_limit
        ))

    assert diag.diagnosis_status == "completed"
    assert diag.primary_hypothesis is not None
    assert diag.primary_hypothesis.category == "governor_limits"
    assert diag.primary_hypothesis.confidence == "high"
    assert "OrderProcessor" in diag.affected_components


def test_hypothesis_generation_dml_validation():
    """Verifies that DmlException generates dml_issues hypothesis."""
    analysis = ApexCodeAnalysisResult(
        ticket_id="KAN-104",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_exception="System.DmlException",
            extracted_symbols=["LeadTriggerHandler"]
        ),
        files_inspected=[ApexSourceFile(path="force-app/main/default/classes/LeadTriggerHandler.cls")],
        structure=ApexSourceStructure(),
        status="success"
    )

    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-104",
            ticket_context={"summary": "System.DmlException: FIELD_CUSTOM_VALIDATION_EXCEPTION on Lead insert"},
            analysis_result=analysis
        ))

    assert diag.primary_hypothesis is not None
    assert diag.primary_hypothesis.category == "dml_issues"


def test_hypothesis_generation_query_no_rows():
    """Verifies that QueryException generates data_and_query hypothesis."""
    analysis = ApexCodeAnalysisResult(
        ticket_id="KAN-105",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_exception="System.QueryException",
            extracted_symbols=["InvoiceService"]
        ),
        files_inspected=[],
        structure=ApexSourceStructure(),
        status="success"
    )

    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-105",
            ticket_context={"summary": "System.QueryException: List has no rows for assignment to SObject"},
            analysis_result=analysis
        ))

    assert diag.primary_hypothesis is not None
    assert diag.primary_hypothesis.category == "data_and_query"


def test_hypothesis_generation_trigger_recursion():
    """Verifies that maximum trigger depth generates trigger_and_automation hypothesis."""
    analysis = ApexCodeAnalysisResult(
        ticket_id="KAN-106",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_symbols=["AccountTrigger"]
        ),
        structure=ApexSourceStructure(
            symbols=[ApexSymbol(name="AccountTrigger", kind="trigger", file_path="force-app/main/default/triggers/AccountTrigger.trigger")]
        ),
        status="success"
    )

    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-106",
            ticket_context={"summary": "Maximum trigger depth exceeded during account contact sync"},
            analysis_result=analysis
        ))

    assert diag.primary_hypothesis is not None
    assert diag.primary_hypothesis.category == "trigger_and_automation"


def test_hypothesis_generation_sharing_security():
    """Verifies that sharing issues generate sharing_and_security hypothesis without guessing live user perms."""
    analysis = ApexCodeAnalysisResult(
        ticket_id="KAN-107",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_symbols=["ContractController"]
        ),
        structure=ApexSourceStructure(
            symbols=[ApexSymbol(name="ContractController", kind="class", file_path="force-app/classes/ContractController.cls", sharing_model="with sharing")]
        ),
        status="success"
    )

    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-107",
            ticket_context={"summary": "Sales reps see insufficient access or sharing violation on ContractController"},
            analysis_result=analysis
        ))

    assert diag.primary_hypothesis is not None
    assert diag.primary_hypothesis.category == "sharing_and_security"
    # Does not claim user permissions without live org context
    assert any("OWD" in m or "Profile" in m for m in diag.primary_hypothesis.missing_evidence)


# ==============================================================================
# SECTION C: CONFIDENCE & MISSING EVIDENCE
# ==============================================================================

def test_confidence_insufficient_evidence():
    """Verifies that vague tickets with zero source correlation produce insufficient_evidence."""
    analysis = ApexCodeAnalysisResult(
        ticket_id="KAN-108",
        relevance=ApexRelevanceDecision(
            should_analyze_apex=True,
            extracted_symbols=[]
        ),
        files_inspected=[],
        structure=ApexSourceStructure(),
        status="partial"
    )

    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-108",
            ticket_context={"summary": "Something went wrong in custom code maybe"},
            analysis_result=analysis
        ))

    assert diag.diagnosis_status == "insufficient_evidence"
    assert diag.primary_hypothesis.confidence == "insufficient_evidence"


# ==============================================================================
# SECTION D: DIAGNOSTIC PLAN & MANUAL REMEDIATION
# ==============================================================================

def test_diagnostic_plan_is_actionable_and_safe(mock_analysis_null_pointer):
    """Verifies that diagnostic plan begins with low-risk inspection and requires developer role."""
    with patch.object(settings, "apex_diagnosis_enabled", True):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-101",
            ticket_context={"summary": "NullPointerException in AccountService"},
            analysis_result=mock_analysis_null_pointer
        ))

    plan = diag.diagnostic_plan
    assert len(plan) >= 3

    # Step 1 must be low risk code/data inspection
    assert plan[0].step == 1
    assert plan[0].risk == "low"
    assert "Review" in plan[0].action

    # Step-by-step resolution has code snippets and verification
    res_steps = diag.recommended_resolution
    assert len(res_steps) >= 1
    assert res_steps[0].code_snippet_sample is not None
    assert "Verification" in res_steps[0].verification_action or len(res_steps[0].verification_action) > 5


# ==============================================================================
# SECTION E: RESOLUTION GUIDANCE & FEATURE FLAGS
# ==============================================================================

def test_feature_flag_disabled_returns_unavailable():
    """Verifies that APEX_DIAGNOSIS_ENABLED=false gracefully disables Phase 2 without blocking."""
    with patch.object(settings, "apex_diagnosis_enabled", False):
        diag = run_coroutine(apex_diagnosis_engine.diagnose_ticket(
            ticket_id="KAN-101",
            ticket_context={"summary": "NullPointerException in AccountService"}
        ))

    assert diag.diagnosis_status == "unavailable"
    assert "disabled" in diag.problem_interpretation


def test_resolution_guidance_service_integrates_apex_diagnosis(mock_analysis_null_pointer):
    """Verifies that ResolutionGuidanceService bundles apex_diagnosis when enabled."""
    from app.services.guidance.resolution_guidance_service import resolution_guidance_service
    from app.services.code_engineering import apex_code_context_service

    with patch.object(settings, "apex_code_intelligence_enabled", True), \
         patch.object(settings, "apex_diagnosis_enabled", True), \
         patch.object(apex_code_context_service, "investigate_ticket", AsyncMock(return_value=mock_analysis_null_pointer)):

        guidance = run_coroutine(resolution_guidance_service.get_guidance(
            ticket_key="KAN-101",
            ticket_data={
                "summary": "Case update failing with NullPointerException on Account lookup",
                "description": "Class.AccountService.updateAccount: line 42, column 1",
                "task_category": "Apex Troubleshooting"
            }
        ))

    assert guidance.apex_diagnosis is not None
    assert guidance.apex_diagnosis.get("diagnosis_status") == "completed"
    assert guidance.apex_diagnosis.get("primary_hypothesis", {}).get("category") == "null_reference"


# ==============================================================================
# SECTION F: READ-ONLY SAFETY BOUNDARY
# ==============================================================================

def test_phase_2_strictly_read_only_code_inspection():
    """Guarantees zero write, mutation, execution, or PR methods exist in Phase 2 services."""
    correlator_file = Path(backend_path) / "app" / "services" / "code_engineering" / "apex_evidence_correlator.py"
    engine_file = Path(backend_path) / "app" / "services" / "code_engineering" / "apex_diagnosis_engine.py"

    correlator_source = correlator_file.read_text(encoding="utf-8")
    engine_source = engine_file.read_text(encoding="utf-8")

    prohibited_calls = [
        "create_branch_ref",
        "commit_file_to_branch",
        "create_pull_request",
        "execute_code",
        "reset_user_password",
        "deactivate_user",
        "assign_permission_set",
        "deploy_changeset"
    ]
    for call in prohibited_calls:
        assert f".{call}(" not in correlator_source, f"Prohibited write call {call} found in correlator!"
        assert f".{call}(" not in engine_source, f"Prohibited write call {call} found in diagnosis engine!"
