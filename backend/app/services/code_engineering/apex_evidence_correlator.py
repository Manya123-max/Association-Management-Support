"""
Salesforce Apex Code Intelligence - Evidence Correlator Service
Phase 2: Correlates ticket context, stack trace frames, retrieved Apex source structure,
static analysis hazards, dependencies, and historical knowledge into a structured,
traceable evidence set.
"""

import re
import logging
from typing import Dict, Any, List, Optional, Tuple

from app.models.apex_intelligence_models import (
    ApexCodeAnalysisResult,
    ApexDiagnosticFinding,
    ApexSymbol,
    ApexDependency,
    ApexSourceFile
)
from app.models.apex_diagnosis_models import ApexEvidenceItem
from app.models.salesforce_runtime_models import SalesforceRuntimeAnalysis

logger = logging.getLogger(__name__)


class ApexEvidenceCorrelator:
    """
    Transforms Phase 1 technical analysis results, ticket context, and Phase 3 runtime
    debug log analysis into a coherent, traceable evidence set for root cause diagnosis.
    """

    def correlate(
        self,
        analysis_result: ApexCodeAnalysisResult,
        ticket_context: Dict[str, Any],
        historical_context: Optional[Dict[str, Any]] = None,
        runtime_analysis: Optional[SalesforceRuntimeAnalysis] = None
    ) -> List[ApexEvidenceItem]:
        """
        Extracts and correlates all traceable evidence across ticket, stack trace, source files,
        static analysis findings, historical tickets, and live Salesforce runtime logs.
        """
        evidence_items: List[ApexEvidenceItem] = []
        counter = 1

        def next_id(prefix: str) -> str:
            nonlocal counter
            item_id = f"EV-{prefix}-{counter:03d}"
            counter += 1
            return item_id

        summary = str(ticket_context.get("summary") or "").strip()
        description = str(ticket_context.get("description") or "").strip()
        error_msg = str(ticket_context.get("error_message") or ticket_context.get("error") or "").strip()
        stack_trace = str(ticket_context.get("stack_trace") or "").strip()

        # ----------------------------------------------------------------------
        # A. Ticket Evidence & Exception Extraction
        # ----------------------------------------------------------------------
        if summary:
            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("TCK"),
                    evidence_type="ticket_symptom",
                    description=f"Ticket Summary: {summary}",
                    source="ticket",
                    confidence="high",
                    verified=True
                )
            )

        extracted_exc = analysis_result.relevance.extracted_exception
        if extracted_exc:
            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("EXC"),
                    evidence_type="exception_message",
                    description=f"Reported Apex Exception: {extracted_exc}",
                    source="ticket",
                    snippet=error_msg or extracted_exc,
                    confidence="high",
                    verified=True
                )
            )
        elif error_msg:
            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("EXC"),
                    evidence_type="exception_message",
                    description=f"Reported Error: {error_msg}",
                    source="ticket",
                    snippet=error_msg,
                    confidence="high",
                    verified=True
                )
            )

        # Detect specific sObject mentioned in ticket
        sobject_matches = re.findall(
            r"\b(Account|Contact|Opportunity|Lead|Case|Task|Event|CustomObject__[cr]|Contract|Order)\b",
            f"{summary} {description}",
            flags=re.IGNORECASE
        )
        if sobject_matches:
            primary_sobject = sobject_matches[0]
            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("SOBJ"),
                    evidence_type="ticket_symptom",
                    description=f"Primary affected Salesforce sObject: {primary_sobject}",
                    source="ticket",
                    symbol=primary_sobject,
                    confidence="medium",
                    verified=False
                )
            )

        # ----------------------------------------------------------------------
        # B. Stack Trace Frame Evidence
        # ----------------------------------------------------------------------
        retrieved_file_map = {f.path.split("/")[-1].replace(".cls", "").replace(".trigger", ""): f for f in analysis_result.files_inspected}

        for frame in analysis_result.relevance.stack_frames:
            symbol_name = frame.get("symbol", "")
            method_name = frame.get("method")
            line_no = frame.get("line")
            frame_kind = frame.get("kind", "Class")
            raw_frame = frame.get("raw", "")

            # Check if this frame's class was actually retrieved from GitHub
            retrieved_file = retrieved_file_map.get(symbol_name)
            is_verified = retrieved_file is not None

            desc = f"Stack frame in {frame_kind} '{symbol_name}'"
            if method_name:
                desc += f" at method '{method_name}()'"
            if line_no:
                desc += f", line {line_no}"

            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("STK"),
                    evidence_type="stack_trace_frame",
                    description=desc,
                    source="stack_trace",
                    file_path=retrieved_file.path if retrieved_file else None,
                    symbol=f"{symbol_name}.{method_name}" if method_name else symbol_name,
                    line_number=line_no,
                    snippet=raw_frame,
                    confidence="high" if is_verified else "medium",
                    verified=is_verified
                )
            )

        # ----------------------------------------------------------------------
        # C. Source Evidence (Retrieved Files & Symbols)
        # ----------------------------------------------------------------------
        for f in analysis_result.files_inspected:
            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("SRC"),
                    evidence_type="source_observation",
                    description=f"Retrieved authorized source file: {f.path} ({f.source_type}, {f.size_bytes} bytes)",
                    source="repository_source",
                    file_path=f.path,
                    symbol=f.path.split("/")[-1],
                    confidence="high",
                    verified=True
                )
            )

        # Symbols & sharing models
        for sym in analysis_result.structure.symbols:
            if sym.sharing_model:
                evidence_items.append(
                    ApexEvidenceItem(
                        evidence_id=next_id("SEC"),
                        evidence_type="source_observation",
                        description=f"Class '{sym.name}' declared with '{sym.sharing_model}'",
                        source="repository_source",
                        file_path=sym.file_path,
                        symbol=sym.name,
                        line_number=sym.line_number,
                        snippet=sym.signature,
                        confidence="high",
                        verified=True
                    )
                )

        # ----------------------------------------------------------------------
        # D. Phase 1 Static Analysis Findings & Hazard Correlation
        # ----------------------------------------------------------------------
        for finding in analysis_result.diagnostic_findings:
            # Correlate hazard with stack frames to assess proximity
            is_near_stack_frame = False
            for frame in analysis_result.relevance.stack_frames:
                frame_symbol = frame.get("symbol", "")
                frame_line = frame.get("line")
                if finding.symbol and frame_symbol in finding.symbol:
                    if frame_line and finding.line_number and abs(frame_line - finding.line_number) <= 15:
                        is_near_stack_frame = True
                        break

            conf = "high" if is_near_stack_frame else ("medium" if finding.confidence >= 0.7 else "low")

            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("HAZ"),
                    evidence_type="static_analysis_hazard",
                    description=f"Static Analysis Hazard ({finding.category}): {finding.description}"
                                + (" [Directly aligns with failing stack frame]" if is_near_stack_frame else ""),
                    source="static_analysis",
                    file_path=finding.source_file,
                    symbol=finding.symbol,
                    line_number=finding.line_number,
                    snippet=finding.evidence,
                    confidence=conf,
                    verified=is_near_stack_frame  # Grounded in stack trace correlation
                )
            )

        # ----------------------------------------------------------------------
        # E. Static Dependencies & Call Graph Links
        # ----------------------------------------------------------------------
        for dep in analysis_result.structure.dependencies:
            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("DEP"),
                    evidence_type="dependency_relationship",
                    description=f"Dependency: '{dep.source_symbol}' {dep.dependency_type} '{dep.target_symbol}'",
                    source="repository_source",
                    file_path=dep.file_path,
                    symbol=f"{dep.source_symbol}->{dep.target_symbol}",
                    line_number=dep.line_number,
                    confidence="medium",
                    verified=True
                )
            )

        # ----------------------------------------------------------------------
        # F. Historical KB and Similar Ticket Evidence
        # ----------------------------------------------------------------------
        if historical_context:
            similar_tickets = historical_context.get("similar_tickets") or []
            for sim in similar_tickets[:3]:
                key = sim.get("key") or sim.get("ticket_id") or "HIST-REF"
                res_summary = sim.get("resolution") or sim.get("summary") or "Resolved"
                evidence_items.append(
                    ApexEvidenceItem(
                        evidence_id=next_id("KB"),
                        evidence_type="historical_ticket",
                        description=f"Similar resolved ticket {key}: {res_summary}",
                        source="historical_kb",
                        symbol=key,
                        snippet=res_summary,
                        confidence="medium",
                        verified=False
                    )
                )

        # ----------------------------------------------------------------------
        # G. Phase 3: Runtime Debug Log Evidence
        # ----------------------------------------------------------------------
        if runtime_analysis and runtime_analysis.status != "empty":
            log_id = runtime_analysis.log_id
            is_mock = getattr(runtime_analysis, "is_mock", False)
            mock_prefix = "[SIMULATED DATA] " if is_mock else ""
            
            # G1. Log Provenance
            meta = runtime_analysis.log_metadata
            provenance_desc = f"{mock_prefix}Analyzed Salesforce ApexLog {log_id}"
            if meta and meta.operation:
                provenance_desc += f" (Operation: {meta.operation}, Duration: {meta.duration_ms or 0}ms, Status: {meta.status or 'N/A'})"
            evidence_items.append(
                ApexEvidenceItem(
                    evidence_id=next_id("RT-LOG"),
                    evidence_type="runtime_observation",
                    description=provenance_desc,
                    source="simulated_runtime_log" if is_mock else "runtime_debug_log",
                    symbol=log_id,
                    confidence="high",
                    verified=(not is_mock)
                )
            )

            # G2. Runtime Exceptions & Source Line Correlation
            for exc in runtime_analysis.exceptions:
                is_source_grounded = False
                matched_file_path = None

                # Check if exception class matches any retrieved GitHub file
                if exc.class_name:
                    retrieved_f = retrieved_file_map.get(exc.class_name)
                    if retrieved_f:
                        is_source_grounded = True
                        matched_file_path = retrieved_f.path

                # Check if line matches an AST symbol
                is_symbol_matched = False
                if exc.line_number and is_source_grounded:
                    for sym in analysis_result.structure.symbols:
                        if sym.name == exc.class_name or sym.name == exc.method_name:
                            is_symbol_matched = True
                            break

                exc_desc = f"{mock_prefix}Observed Runtime Exception: {exc.exception_type} - {exc.message}"
                if exc.class_name:
                    exc_desc += f" at {exc.class_name}"
                    if exc.method_name:
                        exc_desc += f".{exc.method_name}"
                    if exc.line_number:
                        exc_desc += f":line {exc.line_number}"

                evidence_items.append(
                    ApexEvidenceItem(
                        evidence_id=next_id("RT-EXC"),
                        evidence_type="runtime_observation",
                        description=exc_desc,
                        source="simulated_runtime_log" if is_mock else "runtime_debug_log",
                        file_path=matched_file_path,
                        symbol=f"{exc.class_name}.{exc.method_name}" if exc.class_name and exc.method_name else exc.class_name,
                        line_number=exc.line_number,
                        snippet=exc.stack_trace or exc.message,
                        confidence="high",
                        verified=(not is_mock) and (is_source_grounded or is_symbol_matched)
                    )
                )

            # G3. Governor Limit Snapshots
            limits = runtime_analysis.governor_limits
            if limits:
                is_limit_critical = (
                    limits.soql_queries >= limits.soql_queries_limit or
                    limits.dml_statements >= limits.dml_statements_limit or
                    limits.cpu_time_ms >= limits.cpu_time_limit_ms
                )
                evidence_items.append(
                    ApexEvidenceItem(
                        evidence_id=next_id("RT-GOV"),
                        evidence_type="runtime_observation",
                        description=(
                            f"{mock_prefix}Cumulative Governor Telemetry: {limits.soql_queries}/{limits.soql_queries_limit} SOQL, "
                            f"{limits.dml_statements}/{limits.dml_statements_limit} DML, "
                            f"{limits.cpu_time_ms}/{limits.cpu_time_limit_ms}ms CPU, "
                            f"{limits.heap_bytes}/{limits.heap_limit_bytes} bytes Heap"
                            + (" [GOVERNOR LIMIT BREACHED]" if is_limit_critical else " [Within Limits]")
                        ),
                        source="simulated_runtime_log" if is_mock else "runtime_debug_log",
                        confidence="high",
                        verified=(not is_mock) and limits.has_cumulative_metrics and not runtime_analysis.is_truncated
                    )
                )

            # G4. Repetitive SOQL Query In-Loop Patterns
            for soql_obs in runtime_analysis.soql_observations:
                if soql_obs.is_in_loop_suspect or soql_obs.count >= 5:
                    evidence_items.append(
                        ApexEvidenceItem(
                            evidence_id=next_id("RT-SOQL"),
                            evidence_type="runtime_observation",
                            description=(
                                f"{mock_prefix}Observed Repetitive SOQL Query: executed {soql_obs.count} times in single transaction "
                                f"at line(s) {soql_obs.line_numbers or 'N/A'}"
                            ),
                            source="simulated_runtime_log" if is_mock else "runtime_debug_log",
                            line_number=soql_obs.line_numbers[0] if soql_obs.line_numbers else None,
                            snippet=soql_obs.query,
                            confidence="high",
                            verified=(not is_mock)
                        )
                    )

            # G5. External Callout Observations
            for callout in runtime_analysis.callout_observations:
                evidence_items.append(
                    ApexEvidenceItem(
                        evidence_id=next_id("RT-CALLOUT"),
                        evidence_type="runtime_observation",
                        description=f"{mock_prefix}Observed Callout: {callout.method} {callout.endpoint} (Status: {callout.status_code or 'N/A'})",
                        source="simulated_runtime_log" if is_mock else "runtime_debug_log",
                        confidence="high",
                        verified=(not is_mock)
                    )
                )

        return evidence_items


apex_evidence_correlator = ApexEvidenceCorrelator()
