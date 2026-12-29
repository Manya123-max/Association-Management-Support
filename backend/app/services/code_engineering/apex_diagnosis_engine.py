"""
Salesforce Apex Code Intelligence - Diagnosis Engine
Phase 2: Evidence-driven diagnostic service that correlates ticket symptoms,
stack traces, AST-parsed Apex symbols, and static analysis hazards to generate
transparent, explainable root-cause hypotheses, human diagnostic plans, and
manual remediation guidance without modifying code or org state.
"""

import time
import logging
from typing import Dict, Any, List, Optional, Tuple

from app.config import settings
from app.models.apex_intelligence_models import (
    ApexCodeAnalysisResult,
    ApexExecutionBoundary,
)
from app.models.apex_diagnosis_models import (
    ApexEvidenceItem,
    ApexHypothesis,
    ApexDiagnosticStep,
    ApexManualResolutionStep,
    ApexDiagnosisResult,
)
from app.models.salesforce_runtime_models import (
    SalesforceRuntimeAnalysis,
    SalesforceDebugLogMetadata,
)
from app.services.code_engineering.apex_evidence_correlator import apex_evidence_correlator
from app.services.code_engineering.apex_code_context_service import apex_code_context_service
from app.core.tenant_context import current_tenant

logger = logging.getLogger(__name__)


class ApexDiagnosisEngine:
    """
    Core Phase 2 engine for evidence correlation, hypothesis generation and ranking,
    diagnostic checklist generation, and manual resolution guidance.
    """

    async def diagnose_ticket(
        self,
        ticket_id: str,
        ticket_context: Dict[str, Any],
        tenant_id: Optional[str] = None,
        analysis_result: Optional[ApexCodeAnalysisResult] = None,
        historical_context: Optional[Dict[str, Any]] = None,
        runtime_analysis: Optional[SalesforceRuntimeAnalysis] = None,
        include_runtime: bool = True
    ) -> ApexDiagnosisResult:
        """
        Orchestrates full Apex troubleshooting diagnosis.
        Integrates Phase 1 Code Intelligence, Phase 2 Static Evidence Correlation,
        and Phase 3 Live Salesforce Runtime Debug Log Intelligence.
        Falls back gracefully if Phase 1, 2, or 3 is disabled or unavailable.
        """
        tenant_id = tenant_id or current_tenant()
        start_time = time.perf_counter()
        clean_ticket_id = ticket_id.upper().strip()

        # Check Phase 2 feature flag
        if not getattr(settings, "apex_diagnosis_enabled", False):
            return ApexDiagnosisResult(
                diagnosis_status="unavailable",
                ticket_id=clean_ticket_id,
                problem_interpretation="Apex Diagnosis Engine is currently disabled by configuration (APEX_DIAGNOSIS_ENABLED=false).",
                analysis_limitations=["Feature flag APEX_DIAGNOSIS_ENABLED is disabled."],
                execution_boundary=ApexExecutionBoundary(),
                duration_ms=round((time.perf_counter() - start_time) * 1000, 2)
            )

        # 1. Retrieve or reuse Phase 1 Code Intelligence context
        if analysis_result is None:
            try:
                analysis_result = await apex_code_context_service.investigate_ticket(
                    ticket_id=clean_ticket_id,
                    ticket_context=ticket_context,
                    tenant_id=tenant_id
                )
            except Exception as e:
                logger.warning(f"[ApexDiagnosis] Phase 1 investigation failed for {clean_ticket_id}: {e}")
                return ApexDiagnosisResult(
                    diagnosis_status="failed",
                    ticket_id=clean_ticket_id,
                    problem_interpretation="Phase 1 Apex Code Intelligence failed or repository was unreachable.",
                    analysis_limitations=[f"Error during source retrieval or analysis: {str(e)}"],
                    execution_boundary=ApexExecutionBoundary(),
                    duration_ms=round((time.perf_counter() - start_time) * 1000, 2)
                )

        # If Phase 1 deemed ticket not relevant or skipped
        if not analysis_result.relevance.should_analyze_apex or analysis_result.status == "skipped":
            return ApexDiagnosisResult(
                diagnosis_status="completed",
                ticket_id=clean_ticket_id,
                problem_interpretation="Ticket was evaluated as non-Apex or operational support task.",
                analysis_limitations=["No Apex source code analysis required for this ticket category."],
                execution_boundary=ApexExecutionBoundary(),
                duration_ms=round((time.perf_counter() - start_time) * 1000, 2)
            )

        # 1.5 Phase 3: Runtime Debug Log Retrieval (if enabled or provided)
        runtime_status = "not_requested"
        debug_logs_meta: List[Dict[str, Any]] = []

        is_runtime_enabled = getattr(settings, "salesforce_runtime_intelligence_enabled", False)
        if include_runtime and (is_runtime_enabled or runtime_analysis is not None):
            if runtime_analysis is None:
                try:
                    from app.services.code_engineering.salesforce_debug_log_service import salesforce_debug_log_service
                    from app.services.code_engineering.salesforce_runtime_log_parser import salesforce_runtime_log_parser

                    project_key = clean_ticket_id.split("-")[0] if "-" in clean_ticket_id else "GENERAL"
                    op_kw = (
                        analysis_result.relevance.extracted_symbols[0]
                        if analysis_result.relevance.extracted_symbols
                        else None
                    )
                    used_fallback = False
                    logs = await salesforce_debug_log_service.list_debug_logs(
                        tenant_id=tenant_id,
                        jira_project_key=project_key,
                        operation_keyword=op_kw
                    )
                    if not logs and op_kw:
                        # Fallback without keyword filter to find recent logs for project
                        used_fallback = True
                        logs = await salesforce_debug_log_service.list_debug_logs(
                            tenant_id=tenant_id,
                            jira_project_key=project_key
                        )
                    if logs:
                        chosen_log = logs[0]
                        debug_logs_meta.append(chosen_log.model_dump())
                        body = await salesforce_debug_log_service.get_debug_log_body(
                            tenant_id=tenant_id,
                            jira_project_key=project_key,
                            log_id=chosen_log.id
                        )
                        if body:
                            runtime_analysis = salesforce_runtime_log_parser.parse_log(
                                log_id=chosen_log.id,
                                log_content=body,
                                metadata=chosen_log
                            )
                            match_conf, match_reasons = self._evaluate_transaction_match(
                                chosen_log=chosen_log,
                                op_kw=op_kw,
                                analysis_result=analysis_result,
                                ticket_context=ticket_context,
                                used_fallback=used_fallback
                            )
                            runtime_analysis.transaction_match_confidence = match_conf
                            runtime_analysis.transaction_match_reasons = match_reasons
                            runtime_status = "analyzed"
                        else:
                            runtime_status = "partial"
                    else:
                        runtime_status = "logs_not_found"
                except Exception as ex:
                    logger.warning(f"Runtime debug log retrieval failed for {clean_ticket_id}: {ex}")
                    runtime_status = "failed"
            else:
                runtime_status = "analyzed"
                if runtime_analysis.transaction_match_confidence == "unknown" and runtime_analysis.log_metadata:
                    match_conf, match_reasons = self._evaluate_transaction_match(
                        chosen_log=runtime_analysis.log_metadata,
                        op_kw=None,
                        analysis_result=analysis_result,
                        ticket_context=ticket_context,
                        used_fallback=False
                    )
                    runtime_analysis.transaction_match_confidence = match_conf
                    runtime_analysis.transaction_match_reasons = match_reasons
                if runtime_analysis.log_metadata:
                    debug_logs_meta.append(runtime_analysis.log_metadata.model_dump())
                else:
                    debug_logs_meta.append({"id": runtime_analysis.log_id, "status": runtime_analysis.status})

        # 2. Correlate Evidence (incorporating Phase 3 runtime evidence if available)
        evidence_items = apex_evidence_correlator.correlate(
            analysis_result=analysis_result,
            ticket_context=ticket_context,
            historical_context=historical_context,
            runtime_analysis=runtime_analysis
        )

        # 3. Interpret Reported Problem
        summary = str(ticket_context.get("summary") or "").strip()
        exc_name = analysis_result.relevance.extracted_exception or "Apex exception"
        method_name = analysis_result.relevance.extracted_method or "execution handler"
        symbol_name = analysis_result.relevance.extracted_symbols[0] if analysis_result.relevance.extracted_symbols else "Apex class"

        if runtime_analysis and runtime_analysis.exceptions:
            primary_exc = runtime_analysis.exceptions[0]
            prob_interp = (
                f"Salesforce runtime transaction confirmed failed with {primary_exc.exception_type} "
                f"at {primary_exc.class_name or symbol_name}"
                + (f".{primary_exc.method_name}" if primary_exc.method_name else "")
                + (f":line {primary_exc.line_number}" if primary_exc.line_number else "")
                + f" ({primary_exc.message})."
            )
        elif analysis_result.relevance.stack_frames:
            primary_frame = analysis_result.relevance.stack_frames[0]
            prob_interp = (
                f"Salesforce transaction failed with {exc_name} in {primary_frame.get('kind', 'Class')} "
                f"'{primary_frame.get('symbol')}' at method '{primary_frame.get('method', 'unknown')}()' "
                f"(line {primary_frame.get('line', 'unknown')})."
            )
        elif analysis_result.relevance.extracted_exception:
            prob_interp = f"Apex execution encountered {exc_name} during processing of {symbol_name}."
        else:
            prob_interp = f"Apex transaction error reported: {summary or 'Unhandled Apex error'}."

        # 4. Generate & Rank Hypotheses
        hypotheses = self._generate_hypotheses(
            analysis_result=analysis_result,
            evidence_items=evidence_items,
            ticket_context=ticket_context
        )

        # 4.5 Phase 3: Re-evaluate Hypotheses with Runtime Evidence
        confidence_comparison = None
        if runtime_analysis and runtime_analysis.status != "empty":
            confidence_comparison = self._reevaluate_hypotheses_with_runtime(
                hypotheses=hypotheses,
                runtime_analysis=runtime_analysis,
                analysis_result=analysis_result,
                evidence_items=evidence_items
            )

        primary_hypothesis = hypotheses[0] if hypotheses else None
        alternative_hypotheses = hypotheses[1:5] if len(hypotheses) > 1 else []

        # 5. Extract Implicated Components
        affected_components = set(analysis_result.relevance.extracted_symbols)
        for h in hypotheses:
            affected_components.update(h.affected_components)
        for ev in evidence_items:
            if ev.symbol and "." in ev.symbol:
                affected_components.add(ev.symbol)

        # 6. Generate Diagnostic Plan
        diagnostic_plan = self._generate_diagnostic_plan(
            primary_hypothesis=primary_hypothesis,
            analysis_result=analysis_result,
            evidence_items=evidence_items,
            runtime_analysis=runtime_analysis
        )

        # 7. Generate Manual Remediation Guidance
        recommended_resolution = self._generate_manual_resolution_guidance(
            primary_hypothesis=primary_hypothesis,
            analysis_result=analysis_result
        )

        # 8. Generate Verification & Escalation Plan
        verification_plan = [
            "1. Reproduce in a Sandbox org using identical input records and user profile.",
            "2. Confirm the exact error condition or stack trace appears before remediation.",
            "3. Apply authorized manual code adjustment in Sandbox and execute matching Apex test classes.",
            "4. Verify that bulk processing (e.g. 200 records in DataLoader) executes without governor limit or null exceptions.",
            "5. Validate that all user profile and record-sharing boundaries are preserved."
        ]

        escalation_recommendation = (
            "Escalate to L3 Lead Salesforce Developer if the error occurs inside an installed managed package "
            "where source code is obfuscated, or if the fix requires schema alterations affecting active integrations."
        )

        # 9. Limitations
        analysis_limitations = [
            "Static code analysis cannot inspect live database state or runtime variable values.",
            "Findings are grounded in repository source code and ticket diagnostics, but production verification requires sandbox reproduction.",
            "AMS operates strictly in read-only investigation mode: zero code or Salesforce metadata has been altered."
        ]
        if runtime_status == "logs_not_found":
            analysis_limitations.append("Salesforce debug logs were not found for this ticket transaction; hypothesis remains based on static analysis.")

        status = "completed" if primary_hypothesis and primary_hypothesis.confidence != "insufficient_evidence" else "insufficient_evidence"

        return ApexDiagnosisResult(
            diagnosis_status=status,
            ticket_id=clean_ticket_id,
            problem_interpretation=prob_interp,
            primary_hypothesis=primary_hypothesis,
            alternative_hypotheses=alternative_hypotheses,
            evidence=evidence_items,
            affected_components=sorted(list(affected_components)),
            diagnostic_plan=diagnostic_plan,
            recommended_resolution=recommended_resolution,
            verification_plan=verification_plan,
            escalation_recommendation=escalation_recommendation,
            analysis_limitations=analysis_limitations,
            execution_boundary=ApexExecutionBoundary(),
            runtime_investigation_status=runtime_status,
            debug_logs_analyzed=debug_logs_meta,
            runtime_analysis=runtime_analysis.model_dump() if runtime_analysis else None,
            confidence_comparison=confidence_comparison,
            is_mock=bool(runtime_analysis and getattr(runtime_analysis, "is_mock", False)),
            mock_disclaimer="SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG" if (runtime_analysis and getattr(runtime_analysis, "is_mock", False)) else None,
            duration_ms=round((time.perf_counter() - start_time) * 1000, 2)
        )

    def _generate_hypotheses(
        self,
        analysis_result: ApexCodeAnalysisResult,
        evidence_items: List[ApexEvidenceItem],
        ticket_context: Dict[str, Any]
    ) -> List[ApexHypothesis]:
        """
        Synthesizes correlated evidence into ranked root-cause hypotheses across the 7 Apex defect categories:
        null_reference, governor_limits, data_and_query, dml_issues, trigger_and_automation,
        sharing_and_security, and integration_and_external.
        """
        hypotheses: List[ApexHypothesis] = []
        h_counter = 1

        def next_h_id() -> str:
            nonlocal h_counter
            hid = f"H-{h_counter:03d}"
            h_counter += 1
            return hid

        exc = (analysis_result.relevance.extracted_exception or "").lower()
        full_text = f"{ticket_context.get('summary', '')} {ticket_context.get('description', '')} {ticket_context.get('error_message', '')}".lower()
        stack_frames = analysis_result.relevance.stack_frames

        # Index evidence by type and symbols
        hazard_evs = [e for e in evidence_items if e.evidence_type == "static_analysis_hazard"]
        stack_evs = [e for e in evidence_items if e.evidence_type == "stack_trace_frame"]

        # ----------------------------------------------------------------------
        # 1. Null Reference Category
        # ----------------------------------------------------------------------
        if "nullpointer" in exc or "null pointer" in full_text or any("null" in e.description.lower() for e in hazard_evs):
            supporting_ids = [e.evidence_id for e in evidence_items if "null" in e.description.lower() or e.evidence_type == "stack_trace_frame"]
            null_hazards = [h for h in hazard_evs if "null" in h.description.lower()]

            affected = [f.get("symbol") for f in stack_frames if f.get("symbol")]
            if not affected and analysis_result.relevance.extracted_symbols:
                affected = analysis_result.relevance.extracted_symbols

            # High confidence if stack trace matches null hazard in code
            has_direct_hazard_match = any(h.verified for h in null_hazards)
            confidence = "high" if has_direct_hazard_match and stack_frames else ("medium" if stack_frames or null_hazards else "low")
            score = 0.90 if has_direct_hazard_match else (0.75 if stack_frames else 0.55)

            hypotheses.append(
                ApexHypothesis(
                    hypothesis_id=next_h_id(),
                    title="Unguarded Lookup, Relationship, or Collection Dereference",
                    description=(
                        "An Apex method attempted to access a property, relationship field, or map key that evaluated to null "
                        "during execution. Common in single-record assumptions where related parent or map values are absent."
                    ),
                    category="null_reference",
                    confidence=confidence,
                    score=score,
                    supporting_evidence_ids=supporting_ids,
                    contradicting_evidence_ids=[],
                    missing_evidence=[
                        "Runtime field values of the failing transaction record",
                        "Confirmation of whether related lookup / parent record was populated"
                    ],
                    affected_components=affected,
                    recommended_diagnostic_actions=[
                        "Inspect lines around stack trace frame for unguarded dereferences (.field or .get())",
                        "Verify if the failing record has empty lookup relationships compared to successful records"
                    ],
                    verified=False
                )
            )

        # ----------------------------------------------------------------------
        # 2. Governor Limits Category (SOQL / DML inside loops, CPU limits)
        # ----------------------------------------------------------------------
        if "limitexception" in exc or "soql" in full_text or "101" in full_text or "151" in full_text or any("loop" in e.description.lower() for e in hazard_evs):
            supporting_ids = [e.evidence_id for e in evidence_items if "loop" in e.description.lower() or "limit" in e.description.lower() or "soql" in e.description.lower() or "dml" in e.description.lower()]
            loop_hazards = [h for h in hazard_evs if "loop" in h.description.lower()]

            affected = [h.symbol for h in loop_hazards if h.symbol] or analysis_result.relevance.extracted_symbols
            has_loop_hazard = len(loop_hazards) > 0
            confidence = "high" if has_loop_hazard and ("101" in full_text or "151" in full_text or "limitexception" in exc) else ("medium" if has_loop_hazard else "low")
            score = 0.92 if confidence == "high" else (0.70 if has_loop_hazard else 0.45)

            hypotheses.append(
                ApexHypothesis(
                    hypothesis_id=next_h_id(),
                    title="Governor Limit Exhaustion from Non-Bulkified Loop Processing",
                    description=(
                        "A database query (SOQL) or persistence statement (DML) is invoked within an iteration construct (for/while loop), "
                        "exceeding synchronous platform limits (100 SOQL queries or 150 DML statements) during bulk operations."
                    ),
                    category="governor_limits",
                    confidence=confidence,
                    score=score,
                    supporting_evidence_ids=supporting_ids,
                    contradicting_evidence_ids=[],
                    missing_evidence=[
                        "Record batch size during the failing operation (e.g. DataLoader batch size)",
                        "Debug log governor limit summary counters at transaction termination"
                    ],
                    affected_components=affected,
                    recommended_diagnostic_actions=[
                        "Examine identified loop hazard blocks in retrieved source files",
                        "Refactor query or DML outside of loop into collection-based bulk patterns"
                    ],
                    verified=False
                )
            )

        # ----------------------------------------------------------------------
        # 3. DML & Validation Issues Category
        # ----------------------------------------------------------------------
        if "dmlexception" in exc or "validation" in full_text or "required" in full_text or "field_custom_validation" in full_text:
            supporting_ids = [e.evidence_id for e in evidence_items if "dml" in e.description.lower() or e.evidence_type == "exception_message"]
            hypotheses.append(
                ApexHypothesis(
                    hypothesis_id=next_h_id(),
                    title="Validation Rule or Required Field Violation during DML",
                    description=(
                        "An Apex DML operation (insert/update) failed because target records violated a Salesforce Validation Rule, "
                        "missing mandatory custom fields, or inactive picklist value constraints."
                    ),
                    category="dml_issues",
                    confidence="medium",
                    score=0.72,
                    supporting_evidence_ids=supporting_ids,
                    contradicting_evidence_ids=[],
                    missing_evidence=[
                        "Active validation rules on the target sObject",
                        "Specific validation error message returned by Salesforce runtime"
                    ],
                    affected_components=analysis_result.relevance.extracted_symbols,
                    recommended_diagnostic_actions=[
                        "Review active Validation Rules on target object in Object Manager",
                        "Inspect DML statement and verify all mandatory fields are populated prior to save"
                    ],
                    verified=False
                )
            )

        # ----------------------------------------------------------------------
        # 4. Data & Query Issues Category
        # ----------------------------------------------------------------------
        if "queryexception" in exc or "listexception" in exc or "list index" in full_text or "no rows for assignment" in full_text:
            supporting_ids = [e.evidence_id for e in evidence_items if "query" in e.description.lower() or "list" in e.description.lower()]
            hypotheses.append(
                ApexHypothesis(
                    hypothesis_id=next_h_id(),
                    title="Query Returned Zero Rows or Unexpected Collection Cardinality",
                    description=(
                        "An exact single-record SOQL assignment (`Account a = [SELECT ...];`) failed because zero records matched filter criteria, "
                        "or a list index dereference (`list[0]`) was executed on an empty collection."
                    ),
                    category="data_and_query",
                    confidence="medium" if stack_frames else "low",
                    score=0.68,
                    supporting_evidence_ids=supporting_ids,
                    contradicting_evidence_ids=[],
                    missing_evidence=[
                        "Whether matching records exist in the current organization meeting WHERE filters",
                        "User record visibility under current sharing rules"
                    ],
                    affected_components=analysis_result.relevance.extracted_symbols,
                    recommended_diagnostic_actions=[
                        "Replace single record assignment with List<sObject> and check `!records.isEmpty()` before indexing",
                        "Execute query in Developer Console Query Editor to verify record presence"
                    ],
                    verified=False
                )
            )

        # ----------------------------------------------------------------------
        # 5. Trigger Recursion / Depth Exceeded Category
        # ----------------------------------------------------------------------
        if "maximum trigger depth" in full_text or "recursion" in full_text or any(sym.kind == "trigger" for sym in analysis_result.structure.symbols):
            trigger_symbols = [sym.name for sym in analysis_result.structure.symbols if sym.kind == "trigger"]
            if trigger_symbols or "depth" in full_text or "recursion" in full_text:
                supporting_ids = [e.evidence_id for e in evidence_items if "trigger" in e.description.lower()]
                hypotheses.append(
                    ApexHypothesis(
                        hypothesis_id=next_h_id(),
                        title="Recursive Trigger Execution or Uncontrolled Loopback",
                        description=(
                            "An update operation inside an Apex Trigger or handler re-triggers the same trigger event chain, "
                            "leading to 16-level maximum stack depth exhaustion or CPU timeout."
                        ),
                        category="trigger_and_automation",
                        confidence="medium" if "depth" in full_text else "low",
                        score=0.65 if "depth" in full_text else 0.40,
                        supporting_evidence_ids=supporting_ids,
                        contradicting_evidence_ids=[],
                        missing_evidence=[
                            "Static recursion control set or boolean flag in handler class",
                            "Active Record-Triggered Flows that might cause mutual update recursion"
                        ],
                        affected_components=trigger_symbols or analysis_result.relevance.extracted_symbols,
                        recommended_diagnostic_actions=[
                            "Inspect trigger handler for static run-once guard (`static Boolean isRunning = false`)",
                            "Check for cross-object update cycles with Flow / Process Builder"
                        ],
                        verified=False
                    )
                )

        # ----------------------------------------------------------------------
        # 6. Sharing & Security Visibility Category
        # ----------------------------------------------------------------------
        if "sharing" in full_text or "permission" in full_text or "insufficient access" in full_text:
            supporting_ids = [e.evidence_id for e in evidence_items if "sharing" in e.description.lower() or "sec" in e.evidence_id.lower()]
            hypotheses.append(
                ApexHypothesis(
                    hypothesis_id=next_h_id(),
                    title="Record Visibility or Object Permission Constraint",
                    description=(
                        "The executing class enforces `with sharing` and the current user lacks Read/Write access to the requested record, "
                        "or field-level security prevents access during processing."
                    ),
                    category="sharing_and_security",
                    confidence="medium",
                    score=0.60,
                    supporting_evidence_ids=supporting_ids,
                    contradicting_evidence_ids=[],
                    missing_evidence=[
                        "Running user's Profile, Permission Sets, and Role Hierarchy position",
                        "Organization-Wide Default (OWD) sharing setting for the target object"
                    ],
                    affected_components=analysis_result.relevance.extracted_symbols,
                    recommended_diagnostic_actions=[
                        "Review class sharing declaration (`with sharing` vs `inherited sharing`)",
                        "Verify running user has CRUD and FLS permissions on all referenced fields"
                    ],
                    verified=False
                )
            )

        # ----------------------------------------------------------------------
        # Fallback / General Hypothesis if no specific category matched
        # ----------------------------------------------------------------------
        if not hypotheses:
            hypotheses.append(
                ApexHypothesis(
                    hypothesis_id=next_h_id(),
                    title="Unspecified Apex Runtime Defect",
                    description=(
                        "An unexpected runtime exception occurred during Apex execution. "
                        "Available ticket symptoms do not match known governor limit or null dereference signatures."
                    ),
                    category="unclassified",
                    confidence="insufficient_evidence",
                    score=0.30,
                    supporting_evidence_ids=[e.evidence_id for e in evidence_items[:2]],
                    contradicting_evidence_ids=[],
                    missing_evidence=[
                        "Detailed Salesforce Apex Debug Log with USER_DEBUG / EXCEPTION filters",
                        "Exact reproduction steps with test data"
                    ],
                    affected_components=analysis_result.relevance.extracted_symbols,
                    recommended_diagnostic_actions=[
                        "Capture debug log for reproducing user in Salesforce Setup",
                        "Inspect recent code deployments to the affected Apex classes"
                    ],
                    verified=False
                )
            )

        # Sort descending by score
        hypotheses.sort(key=lambda h: h.score, reverse=True)
        return hypotheses

    def _evaluate_transaction_match(
        self,
        chosen_log: SalesforceDebugLogMetadata,
        op_kw: Optional[str],
        analysis_result: ApexCodeAnalysisResult,
        ticket_context: Optional[Dict[str, Any]],
        used_fallback: bool = False
    ) -> Tuple[str, List[str]]:
        """
        Determines transaction match confidence:
        'verified_exact', 'plausible_match', 'ambiguous', 'unverified_fallback', 'wrong_transaction'
        """
        reasons = []
        log_op = (chosen_log.operation or "").lower()
        log_status = (chosen_log.status or "").lower()

        matched_symbols = []
        if analysis_result.relevance and analysis_result.relevance.extracted_symbols:
            for sym in analysis_result.relevance.extracted_symbols:
                s_clean = sym.lower()
                if s_clean in log_op or log_op in s_clean:
                    matched_symbols.append(sym)

        stack_match = False
        st_obj = getattr(analysis_result, "stack_trace", None)
        if st_obj and hasattr(st_obj, "frames") and st_obj.frames:
            for fr in st_obj.frames:
                if fr.class_name and fr.class_name.lower() in log_op:
                    stack_match = True
                    break

        exc_match = False
        ticket_error = ""
        if ticket_context:
            ticket_error = f"{ticket_context.get('error_message', '')} {ticket_context.get('description', '')}".lower()
        elif st_obj and hasattr(st_obj, "exception_type") and st_obj.exception_type:
            ticket_error = st_obj.exception_type.lower()

        if ticket_error:
            if "nullpointer" in ticket_error and "nullpointer" in log_status:
                exc_match = True
            elif "limit" in ticket_error and "limit" in log_status:
                exc_match = True
            elif "dml" in ticket_error and "dml" in log_status:
                exc_match = True
            elif "query" in ticket_error and "query" in log_status:
                exc_match = True

        if used_fallback:
            if (matched_symbols or stack_match) and exc_match:
                confidence = "verified_exact"
                reasons.append(f"Fallback log matches symbol '{matched_symbols or 'stack'}' and exception status '{chosen_log.status}'.")
            elif matched_symbols or stack_match:
                confidence = "plausible_match"
                reasons.append(f"Fallback log matches symbol '{matched_symbols}', but exception status was unverified.")
            else:
                confidence = "unverified_fallback"
                reasons.append(f"Log retrieved via unverified fallback; operation '{chosen_log.operation}' does not match ticket symbols.")
        else:
            if (matched_symbols or stack_match) and exc_match:
                confidence = "verified_exact"
                reasons.append(f"Operation '{chosen_log.operation}' matches ticket symbol and exception status '{chosen_log.status}' matches ticket error.")
            elif matched_symbols or stack_match:
                confidence = "plausible_match"
                reasons.append(f"Operation '{chosen_log.operation}' matches ticket symbol, but exception status was unverified.")
            elif op_kw and op_kw.lower() in log_op:
                confidence = "plausible_match"
                reasons.append(f"Operation '{chosen_log.operation}' matches keyword filter '{op_kw}'.")
            else:
                confidence = "ambiguous"
                reasons.append("Log retrieved without specific class or exception correlation.")

        return confidence, reasons

    def _reevaluate_hypotheses_with_runtime(
        self,
        hypotheses: List[ApexHypothesis],
        runtime_analysis: SalesforceRuntimeAnalysis,
        analysis_result: ApexCodeAnalysisResult,
        evidence_items: List[ApexEvidenceItem]
    ) -> Optional[Dict[str, Any]]:
        """
        Phase 3: Deterministically re-evaluates hypotheses against runtime events and telemetry.
        Elevates confidence when runtime evidence corroborates a defect.
        Weakens confidence when runtime telemetry contradicts a static hazard.
        Leaves confidence unchanged when runtime events are inconclusive.
        """
        if not hypotheses:
            return None

        primary_h = hypotheses[0]
        original_confidence = primary_h.confidence

        # Check transaction identity first!
        match_conf = getattr(runtime_analysis, "transaction_match_confidence", "verified_exact")
        if match_conf in ("unverified_fallback", "ambiguous", "wrong_transaction"):
            for h in hypotheses:
                h.runtime_verification_status = "inconclusive"
                h.confidence_change_explanation = (
                    f"Transaction identity is {match_conf}. "
                    f"Debug log cannot be reliably correlated to ticket; diagnostic confidence preserved."
                )
            return None

        # Check mock data
        is_mock = getattr(runtime_analysis, "is_mock", False)
        mock_tag = "[SIMULATED MOCK EVIDENCE | NOT FROM REAL SF ORG] " if is_mock else ""

        limits = runtime_analysis.governor_limits
        has_limit_breach = limits and limits.is_limit_exceeded

        # 1. Match runtime exceptions against hypotheses
        for exc in runtime_analysis.exceptions:
            exc_lower = exc.exception_type.lower()
            for h in hypotheses:
                cat = h.category
                matches_category = (
                    ("nullpointer" in exc_lower and cat == "null_reference") or
                    ("limitexception" in exc_lower and cat == "governor_limits") or
                    ("dmlexception" in exc_lower and cat == "dml_issues") or
                    ("queryexception" in exc_lower and cat == "data_and_query") or
                    ("recursion" in exc_lower and cat == "trigger_and_automation")
                )
                if matches_category:
                    h.previous_confidence = h.confidence

                    # Check if line matches retrieved GitHub source
                    is_line_matched = False
                    if exc.line_number:
                        for finding in analysis_result.diagnostic_findings:
                            if finding.line_number and abs(finding.line_number - exc.line_number) <= 5:
                                is_line_matched = True
                                break

                    if is_line_matched:
                        h.confidence = "high"
                        h.score = min(0.95, h.score + 0.20)
                        h.runtime_verification_status = "simulated_corroborated" if is_mock else "runtime_confirmed"
                        h.verified = (not is_mock)
                        h.confidence_change_explanation = (
                            f"{mock_tag}Observed {exc.exception_type} at line {exc.line_number or 'N/A'}, "
                            f"corroborating the failure location in source code."
                        )
                    else:
                        h.score = min(0.85, h.score + 0.08)
                        h.runtime_verification_status = "simulated_supported" if is_mock else "runtime_supported"
                        h.verified = False
                        h.confidence_change_explanation = (
                            f"{mock_tag}Observed {exc.exception_type} in runtime log, but line number did not "
                            f"align directly with an AST finding. Root cause remains unverified."
                        )

                    h.runtime_evidence_ids = [
                        ev.evidence_id for ev in evidence_items if ev.source == "runtime_debug_log"
                    ]
                    break

        # 2. Check for governor limit corroboration or contradiction
        for h in hypotheses:
            if h.category == "governor_limits":
                if has_limit_breach:
                    h.previous_confidence = h.confidence
                    h.confidence = "high"
                    h.score = min(0.98, h.score + 0.25)
                    h.runtime_verification_status = "simulated_corroborated" if is_mock else "runtime_confirmed"
                    h.verified = (not is_mock)
                    ctx_label = limits.execution_context if limits else "unknown"
                    h.confidence_change_explanation = (
                        f"{mock_tag}Cumulative limit telemetry shows {limits.soql_queries}/{limits.soql_queries_limit} SOQL queries "
                        f"in {ctx_label} context, confirming governor limit exhaustion."
                    )
                else:
                    # Contradiction check with strict guards
                    if runtime_analysis.is_truncated:
                        h.runtime_verification_status = "inconclusive"
                        h.confidence_change_explanation = "Debug log was truncated; incomplete event stream cannot disprove governor limit exhaustion."
                    elif not (limits and limits.has_cumulative_metrics):
                        h.runtime_verification_status = "inconclusive"
                        h.confidence_change_explanation = "Debug log lacked a CUMULATIVE_LIMIT_USAGE block; telemetry metrics may be incomplete."
                    elif limits and limits.execution_context == "unknown" and not limits.context_verified:
                        h.runtime_verification_status = "inconclusive"
                        h.confidence_change_explanation = "Execution context (sync vs async) could not be established; cannot compare metrics against generic limit."
                    elif match_conf not in ("verified_exact", "unknown"):
                        h.runtime_verification_status = "inconclusive"
                        h.confidence_change_explanation = f"Transaction identity is {match_conf}; cannot disprove governor limit from an unverified transaction."
                    elif (
                        limits and limits.soql_queries < 20 and limits.cpu_time_ms < 2000
                        and not any("limit" in e.exception_type.lower() for e in runtime_analysis.exceptions)
                    ):
                        # Verified contradiction!
                        h.previous_confidence = h.confidence
                        if h.confidence == "high":
                            h.confidence = "medium"
                        elif h.confidence == "medium":
                            h.confidence = "low"
                        h.score = max(0.2, h.score - 0.25)
                        h.runtime_verification_status = "runtime_contradicted"
                        ctx_label = limits.execution_context if limits else "unknown"
                        h.confidence_change_explanation = (
                            f"{mock_tag}Verified complete transaction log for {analysis_result.ticket_id} shows only {limits.soql_queries}/{limits.soql_queries_limit} "
                            f"SOQL queries in {ctx_label} context, contradicting immediate governor limit exhaustion."
                        )

        # Re-sort hypotheses by score and runtime verification in descending order
        hypotheses.sort(
            key=lambda x: (x.runtime_verification_status == "runtime_confirmed", x.confidence == "high", x.score),
            reverse=True
        )

        new_primary = hypotheses[0]
        if new_primary.previous_confidence and new_primary.previous_confidence != new_primary.confidence:
            return {
                "hypothesis_id": new_primary.hypothesis_id,
                "category": new_primary.category,
                "before_confidence": new_primary.previous_confidence,
                "after_confidence": new_primary.confidence,
                "change_reason": new_primary.confidence_change_explanation,
                "status": new_primary.runtime_verification_status
            }
        return None

    def _generate_diagnostic_plan(
        self,
        primary_hypothesis: Optional[ApexHypothesis],
        analysis_result: ApexCodeAnalysisResult,
        evidence_items: List[ApexEvidenceItem],
        runtime_analysis: Optional[SalesforceRuntimeAnalysis] = None
    ) -> List[ApexDiagnosticStep]:
        """
        Builds a step-by-step diagnostic checklist for human administrators or developers.
        """
        steps: List[ApexDiagnosticStep] = []
        stack_frames = analysis_result.relevance.stack_frames
        target_component = (
            f"{stack_frames[0].get('symbol')}.{stack_frames[0].get('method')}"
            if stack_frames and stack_frames[0].get('method')
            else (analysis_result.relevance.extracted_symbols[0] if analysis_result.relevance.extracted_symbols else "Apex Class")
        )

        category = primary_hypothesis.category if primary_hypothesis else "unclassified"

        # Phase 3: Runtime Log Inspection Step (if runtime log available)
        if runtime_analysis and runtime_analysis.log_id:
            steps.append(
                ApexDiagnosticStep(
                    step=len(steps) + 1,
                    action=f"Review Salesforce Debug Log '{runtime_analysis.log_id}' in Developer Console or Setup",
                    purpose="Confirm that transaction timestamp, user identity, and governor limits match the incident",
                    target_component=target_component,
                    expected_result="Log displays observed exceptions and governor limit usage corroborated by AMS",
                    if_not_expected="Capture a fresh trace flag in Sandbox org replicating the exact input payload",
                    required_role="Salesforce Administrator",
                    risk="low"
                )
            )

        # Step 1: Low-risk non-privileged inspection
        steps.append(
            ApexDiagnosticStep(
                step=1,
                action="Review the identified Apex method and line numbers in repository source code.",
                purpose="Inspect the exact code expressions, null guards, and query structure around the reported failure location.",
                target_component=target_component,
                expected_result="Source code matches the reported stack trace lines and patterns.",
                if_not_expected="Check if the deployed Salesforce org version differs from the GitHub main branch.",
                required_role="Salesforce Developer",
                risk="low"
            )
        )

        # Step 2: Diagnostic comparison of failing vs successful data
        if category == "null_reference":
            steps.append(
                ApexDiagnosticStep(
                    step=2,
                    action="Compare field population between failing records and successfully processed records.",
                    purpose="Determine whether specific parent lookups, relationship fields, or map inputs are missing on the failing record.",
                    target_component="Failing Record Data",
                    expected_result="Identify the exact null field or missing lookup relationship causing dereference.",
                    if_not_expected="Inspect whether custom settings or custom metadata records expected by the code are missing in this environment.",
                    required_role="Salesforce Administrator",
                    risk="low"
                )
            )
        elif category == "governor_limits":
            steps.append(
                ApexDiagnosticStep(
                    step=2,
                    action="Check batch size and transaction volume during the failing operation.",
                    purpose="Confirm whether the failure occurs only during multi-record bulk updates or also for single-record actions.",
                    target_component="Transaction Payload",
                    expected_result="Confirm that multi-record batches trigger query/DML loops exceeding limit thresholds.",
                    if_not_expected="Inspect whether secondary triggers or workflows are multiplying query counts.",
                    required_role="Salesforce Administrator",
                    risk="low"
                )
            )
        else:
            steps.append(
                ApexDiagnosticStep(
                    step=2,
                    action="Check recent Salesforce Setup Audit Trail and package deployment history.",
                    purpose="Verify if recent schema modifications or permission changes coincide with the ticket start time.",
                    target_component="Setup Audit Trail",
                    expected_result="Identify any recent configuration updates that altered expected execution context.",
                    if_not_expected="Proceed to sandbox reproduction with standard user privileges.",
                    required_role="Salesforce Administrator",
                    risk="low"
                )
            )

        # Step 3: Sandbox Reproduction
        steps.append(
            ApexDiagnosticStep(
                step=3,
                action="Reproduce the failure in a Sandbox environment under an enabled Debug Log.",
                purpose="Capture execution trace with Apex Code set to FINEST to confirm the exact failing statement.",
                target_component="Salesforce Sandbox Org",
                expected_result="Debug log confirms the exact line number and variable state at exception time.",
                if_not_expected="Review profile and sharing permissions to verify user equivalence with production.",
                required_role="Salesforce Developer",
                risk="low"
            )
        )

        # Step 4: Verification of proposed manual fix
        steps.append(
            ApexDiagnosticStep(
                step=4,
                action="Execute corresponding Apex test classes in Sandbox with runSpecifiedTests.",
                purpose="Ensure existing test coverage passes and write a regression test reproducing the missing condition.",
                target_component=f"{target_component}Test",
                expected_result="All test assertions pass with >75% code coverage.",
                if_not_expected="Refine the null-guard or bulkification pattern before scheduling peer review.",
                required_role="Salesforce Developer",
                risk="medium"
            )
        )

        for idx, s in enumerate(steps, 1):
            s.step = idx
        return steps

    def _generate_manual_resolution_guidance(
        self,
        primary_hypothesis: Optional[ApexHypothesis],
        analysis_result: ApexCodeAnalysisResult
    ) -> List[ApexManualResolutionStep]:
        """
        Provides step-by-step manual remediation instructions for a developer or admin.
        Purely educational and non-destructive.
        """
        steps: List[ApexManualResolutionStep] = []
        category = primary_hypothesis.category if primary_hypothesis else "unclassified"
        target_file = analysis_result.files_inspected[0].path if analysis_result.files_inspected else "Apex Class"

        if category == "null_reference":
            steps.append(
                ApexManualResolutionStep(
                    step=1,
                    title="Implement Safe Null Navigation or Explicit Guard",
                    description=(
                        "Guard the dereference using null checks or safe navigation (`?.`). "
                        "When indexing into query results or map lookups, verify the key exists or collection is not empty."
                    ),
                    target_file_or_component=target_file,
                    code_snippet_sample=(
                        "// Safe pattern:\n"
                        "if (record.Account != null && record.Account.AnnualRevenue != null) {\n"
                        "    Decimal rev = record.Account.AnnualRevenue;\n"
                        "}\n"
                        "// Or Safe Navigation Operator (Apex 50+):\n"
                        "Decimal rev = record.Account?.AnnualRevenue;"
                    ),
                    verification_action="Run unit test passing record with null lookup and verify no NullPointerException is thrown."
                )
            )
        elif category == "governor_limits":
            steps.append(
                ApexManualResolutionStep(
                    step=1,
                    title="Bulkify Queries and DML Outside Iteration Loops",
                    description=(
                        "Collect all required IDs into a Set<Id> prior to looping, perform a single bulk query outside the loop, "
                        "map the results into a Map<Id, sObject>, and aggregate all modified records into a List<sObject> for a single DML statement."
                    ),
                    target_file_or_component=target_file,
                    code_snippet_sample=(
                        "// Bulkified pattern:\n"
                        "Set<Id> accIds = new Set<Id>();\n"
                        "for (Contact c : contacts) {\n"
                        "    if (c.AccountId != null) accIds.add(c.AccountId);\n"
                        "}\n"
                        "Map<Id, Account> accMap = new Map<Id, Account>([SELECT Id, Name FROM Account WHERE Id IN :accIds]);\n"
                        "List<Account> toUpdate = new List<Account>();\n"
                        "// Perform modifications, then single DML outside loop:\n"
                        "update toUpdate;"
                    ),
                    verification_action="Run DataLoader with 200 records in Sandbox to confirm SOQL count remains 1 and DML count remains 1."
                )
            )
        else:
            steps.append(
                ApexManualResolutionStep(
                    step=1,
                    title="Review Exception Handling and Business Logic Preconditions",
                    description=(
                        "Wrap external operations in try/catch blocks with graceful degradation, "
                        "or ensure required custom fields and validation rules are satisfied before issuing DML."
                    ),
                    target_file_or_component=target_file,
                    code_snippet_sample=(
                        "try {\n"
                        "    update recordsToSave;\n"
                        "} catch (DmlException ex) {\n"
                        "    // Handle validation / lock failures gracefully\n"
                        "    System.debug(LoggingLevel.ERROR, 'DML Error: ' + ex.getMessage());\n"
                        "}"
                    ),
                    verification_action="Confirm unit tests validate both positive and failure recovery paths."
                )
            )

        steps.append(
            ApexManualResolutionStep(
                step=2,
                title="Create Comprehensive Regression Test Class",
                description="Author a dedicated @isTest method that asserts behavior with edge-case payloads (null lookups or empty collections).",
                target_file_or_component=f"{target_file.replace('.cls', 'Test.cls')}",
                code_snippet_sample=(
                    "@isTest\n"
                    "static void testEdgeCaseScenario() {\n"
                    "    Test.startTest();\n"
                    "    // Insert record with missing optional field\n"
                    "    Test.stopTest();\n"
                    "    System.assertNotEquals(null, resultId, 'Transaction should succeed even without optional lookup');\n"
                    "}"
                ),
                verification_action="Deploy changes to Sandbox and ensure overall organization code coverage remains above 75%."
            )
        )

        for idx, s in enumerate(steps, 1):
            s.step = idx
        return steps


apex_diagnosis_engine = ApexDiagnosisEngine()
