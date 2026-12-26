"""
Salesforce Runtime Log Parser
Phase 3: Deterministic parser for Salesforce Apex debug logs.
Extracts structured exceptions, stack traces, SOQL query frequency and N+1 patterns,
DML statements, governor limit telemetry (SOQL, DML, CPU, Heap, Callouts), and execution flows.
Applies rigorous PII and secret redaction. Zero LLM dependency.
"""

import re
import time
import logging
from typing import Dict, Any, List, Optional, Tuple

from app.config import settings
from app.models.salesforce_runtime_models import (
    SalesforceDebugLogMetadata,
    SalesforceRuntimeAnalysis,
    SalesforceRuntimeException,
    SalesforceGovernorLimitSnapshot,
    SalesforceSOQLObservation,
    SalesforceDMLObservation,
    SalesforceCalloutObservation,
    SalesforceRuntimeEvent
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Redaction Patterns
# ---------------------------------------------------------------------------
RE_SECRET_KEY = re.compile(
    r"(?i)\b(password|client_secret|secret|api_key|apikey|key|access_token|refresh_token|private_key|token|auth_token|security_token|code|ssn|cvv)\s*[:=]\s*['\"]?([^'\"\s,;&]+)",
)
RE_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-\._~\+\/]+=*")
RE_SESSION_ID = re.compile(r"\b00D[a-zA-Z0-9]{12,15}![a-zA-Z0-9\._\-]{30,}\b")
RE_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
RE_COOKIE = re.compile(r"(?i)\b(?:Cookie|Set-Cookie):\s*([^\r\n]+)")
RE_URL_PARAM = re.compile(r"(?i)([?&](?:api_key|apikey|key|token|access_token|secret|password|code)=)[^&\s'\"]+")
RE_PHONE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?[2-9]\d{2}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")
RE_CREDIT_CARD = re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b")
RE_AUTH_HEADER = re.compile(r"(?i)\b(Authorization:\s*(?:Bearer|Basic)\s+)[A-Za-z0-9\-\._~\+\/]+=*")


def redact_sensitive_text(text: str) -> str:
    """
    Redacts secrets, bearer tokens, JWTs, Salesforce session IDs, cookies,
    sensitive URL parameters, phone numbers, email addresses, and credit cards
    from log text and extracted code snippets.
    """
    if not text:
        return text

    sanitized = text
    sanitized = RE_AUTH_HEADER.sub(r"\1[REDACTED_AUTH_HEADER]", sanitized)
    sanitized = RE_BEARER.sub("Bearer [REDACTED_TOKEN]", sanitized)
    sanitized = RE_JWT.sub("[REDACTED_JWT_TOKEN]", sanitized)
    sanitized = RE_SESSION_ID.sub("[REDACTED_SESSION_ID]", sanitized)
    sanitized = RE_COOKIE.sub("Cookie: [REDACTED_COOKIE]", sanitized)
    sanitized = RE_URL_PARAM.sub(r"\1[REDACTED_PARAM]", sanitized)
    sanitized = RE_SECRET_KEY.sub(r"\1=[REDACTED_SECRET]", sanitized)
    sanitized = RE_PHONE.sub("[REDACTED_PHONE]", sanitized)
    sanitized = RE_EMAIL.sub("[REDACTED_EMAIL]", sanitized)
    sanitized = RE_CREDIT_CARD.sub("[REDACTED_CARD]", sanitized)
    return sanitized


class SalesforceRuntimeLogParser:
    """
    Deterministic state-machine parser for Salesforce Apex debug logs.
    """

    def parse_log(
        self,
        log_id: str,
        log_content: str,
        metadata: Optional[SalesforceDebugLogMetadata] = None
    ) -> SalesforceRuntimeAnalysis:
        """
        Parses raw text of a Salesforce debug log into structured runtime events,
        exceptions, governor limit snapshots, and execution sequences.
        """
        start_time = time.perf_counter()

        if not log_content or not log_content.strip():
            return SalesforceRuntimeAnalysis(
                log_id=log_id,
                log_metadata=metadata,
                status="empty",
                parsing_limitations=["Log content was empty or contained only whitespace."],
                duration_ms=round((time.perf_counter() - start_time) * 1000, 2)
            )

        events: List[SalesforceRuntimeEvent] = []
        exceptions: List[SalesforceRuntimeException] = []
        soql_queries_map: Dict[str, SalesforceSOQLObservation] = {}
        dml_observations: List[SalesforceDMLObservation] = []
        callout_observations: List[SalesforceCalloutObservation] = []
        execution_flow: List[str] = []
        limitations: List[str] = []

        gov_limits = SalesforceGovernorLimitSnapshot()
        in_limit_block = False
        found_limit_block = False
        is_truncated = False

        # Determine transaction execution context
        req_type = (metadata.request if metadata and metadata.request else "").lower()
        op_name = (metadata.operation if metadata and metadata.operation else "").lower()
        exec_ctx = "unknown"
        ctx_verified = False

        if "batch" in req_type or "batch" in op_name:
            exec_ctx = "asynchronous_batch"
            ctx_verified = True
        elif "queueable" in req_type or "queueable" in op_name:
            exec_ctx = "asynchronous_queueable"
            ctx_verified = True
        elif "future" in req_type or "future" in op_name:
            exec_ctx = "future"
            ctx_verified = True
        elif req_type in ("browser", "api", "visualforce", "application") or "trigger" in op_name:
            exec_ctx = "synchronous"
            ctx_verified = True

        gov_limits.execution_context = exec_ctx
        gov_limits.context_verified = ctx_verified

        if exec_ctx in ("asynchronous_batch", "asynchronous_queueable", "future"):
            gov_limits.soql_queries_limit = 200
            gov_limits.cpu_time_limit_ms = 60000
            gov_limits.heap_limit_bytes = 12000000
        elif exec_ctx == "synchronous":
            gov_limits.soql_queries_limit = 100
            gov_limits.cpu_time_limit_ms = 10000
            gov_limits.heap_limit_bytes = 6000000

        event_counter = 1
        lines = log_content.splitlines()
        max_events = settings.salesforce_runtime_max_events

        # Regex patterns for standard Salesforce debug log lines
        # Format: HH:mm:ss.SSS (nanos)|EVENT_NAME|[line]|extra...
        re_log_line = re.compile(r"^(\d{2}:\d{2}:\d{2}\.\d+)\s*\(([\d]+)\)\|([A-Z_]+)(?:\|(.*))?$")
        re_stack_frame = re.compile(r"^(Class|Trigger)\.([A-Za-z0-9_]+)\.([A-Za-z0-9_<>]+):\s*line\s*(\d+)(?:,\s*column\s*(\d+))?")
        re_stack_trigger_only = re.compile(r"^Trigger\.([A-Za-z0-9_]+):\s*line\s*(\d+)(?:,\s*column\s*(\d+))?")

        current_exception: Optional[SalesforceRuntimeException] = None
        capturing_stack = False

        for idx, line in enumerate(lines):
            if idx >= max_events:
                is_truncated = True
                limitations.append(f"Log exceeded maximum event threshold of {max_events} lines; parsing stopped.")
                break

            line_str = line.strip()
            if not line_str:
                continue

            # ------------------------------------------------------------------
            # 1. Stack Trace Accumulation for current exception
            # ------------------------------------------------------------------
            if capturing_stack:
                match_frame = re_stack_frame.match(line_str)
                match_trigger = re_stack_trigger_only.match(line_str)

                if match_frame:
                    cls_type, cls_name, meth_name, line_num, col_num = match_frame.groups()
                    for e in exceptions:
                        if not e.class_name:
                            e.class_name = cls_name
                            e.method_name = meth_name
                            if not e.line_number:
                                e.line_number = int(line_num)
                            if col_num:
                                e.column_number = int(col_num)
                    if current_exception:
                        stack_prev = current_exception.stack_trace or ""
                        current_exception.stack_trace = f"{stack_prev}\n{line_str}".strip()
                    continue
                elif match_trigger:
                    trig_name, line_num, col_num = match_trigger.groups()
                    for e in exceptions:
                        if not e.class_name:
                            e.class_name = trig_name
                            if not e.line_number:
                                e.line_number = int(line_num)
                    if current_exception:
                        stack_prev = current_exception.stack_trace or ""
                        current_exception.stack_trace = f"{stack_prev}\n{line_str}".strip()
                    continue
                elif not re_log_line.match(line_str):
                    capturing_stack = False

            # ------------------------------------------------------------------
            # 2. Cumulative Governor Limit Usage Block
            # ------------------------------------------------------------------
            if "CUMULATIVE_LIMIT_USAGE" in line_str:
                in_limit_block = True
                found_limit_block = True
                continue
            elif "CUMULATIVE_LIMIT_USAGE_END" in line_str:
                in_limit_block = False
                continue

            if in_limit_block:
                self._parse_limit_line(line_str, gov_limits)
                continue

            # ------------------------------------------------------------------
            # 3. Match Standard Salesforce Debug Event Header
            # ------------------------------------------------------------------
            m = re_log_line.match(line_str)
            if not m:
                continue

            time_str, nanos_str, event_type, payload = m.groups()
            payload = payload or ""
            nanos = int(nanos_str) if nanos_str and nanos_str.isdigit() else 0

            # ------------------------------------------------------------------
            # A. Exceptions & Fatal Errors
            # ------------------------------------------------------------------
            if event_type in ("EXCEPTION_THROWN", "FATAL_ERROR"):
                is_fatal = (event_type == "FATAL_ERROR")
                # If current_exception was just added and this is FATAL_ERROR for the same unhandled error
                if current_exception and is_fatal and not current_exception.class_name:
                    current_exception.is_fatal = True
                    capturing_stack = True
                else:
                    exc = self._parse_exception_event(payload, is_fatal)
                    if exc:
                        current_exception = exc
                        exceptions.append(exc)
                        capturing_stack = True

                        events.append(
                            SalesforceRuntimeEvent(
                                event_id=f"RTE-{event_counter:04d}",
                                event_type=event_type,
                                timestamp_offset_nanos=nanos,
                                line_number=exc.line_number,
                                class_name=exc.class_name,
                                method_name=exc.method_name,
                                details=f"Runtime Exception: {exc.exception_type} - {exc.message}",
                                severity="FATAL" if exc.is_fatal else "ERROR",
                                raw_snippet=redact_sensitive_text(line_str)
                            )
                        )
                        event_counter += 1

            # ------------------------------------------------------------------
            # B. SOQL Execution Begin / End
            # ------------------------------------------------------------------
            elif event_type == "SOQL_EXECUTE_BEGIN":
                soql_obs = self._parse_soql_begin(payload)
                if soql_obs:
                    norm_query = soql_obs.query
                    if norm_query in soql_queries_map:
                        existing = soql_queries_map[norm_query]
                        existing.count += 1
                        if soql_obs.line_numbers:
                            existing.line_numbers.extend(soql_obs.line_numbers)
                        existing.line_numbers = sorted(list(set(existing.line_numbers)))
                        if existing.count >= 5:
                            existing.is_in_loop_suspect = True
                    else:
                        soql_queries_map[norm_query] = soql_obs

                    events.append(
                        SalesforceRuntimeEvent(
                            event_id=f"RTE-{event_counter:04d}",
                            event_type="SOQL_EXECUTE",
                            timestamp_offset_nanos=nanos,
                            line_number=soql_obs.line_numbers[0] if soql_obs.line_numbers else None,
                            details=f"SOQL Query: {norm_query}",
                            severity="INFO",
                            raw_snippet=redact_sensitive_text(line_str)
                        )
                    )
                    event_counter += 1

            elif event_type == "SOQL_EXECUTE_END":
                # Matches: [line]|Rows:N
                m_rows = re.search(r"Rows:(\d+)", payload)
                if m_rows and soql_queries_map:
                    rows_cnt = int(m_rows.group(1))
                    # Assign rows to the last added query
                    last_q = list(soql_queries_map.values())[-1]
                    last_q.rows_returned = rows_cnt

            # ------------------------------------------------------------------
            # C. DML Operations
            # ------------------------------------------------------------------
            elif event_type == "DML_BEGIN":
                dml_obs = self._parse_dml_begin(payload)
                if dml_obs:
                    dml_observations.append(dml_obs)
                    events.append(
                        SalesforceRuntimeEvent(
                            event_id=f"RTE-{event_counter:04d}",
                            event_type="DML_EXECUTE",
                            timestamp_offset_nanos=nanos,
                            line_number=dml_obs.line_number,
                            details=f"DML {dml_obs.operation} on {dml_obs.object_name or 'SObject'} ({dml_obs.rows} rows)",
                            severity="INFO",
                            raw_snippet=redact_sensitive_text(line_str)
                        )
                    )
                    event_counter += 1

            # ------------------------------------------------------------------
            # D. Execution Flow: Code Units & Methods
            # ------------------------------------------------------------------
            elif event_type == "CODE_UNIT_STARTED":
                # e.g. [EXTERNAL]|01q...|AccountTrigger on Account trigger event BEFORE_UPDATE
                unit_desc = payload.split("|")[-1].strip()
                unit_desc = redact_sensitive_text(unit_desc)
                execution_flow.append(f"Started: {unit_desc}")

            elif event_type == "CODE_UNIT_FINISHED":
                unit_desc = payload.split("|")[-1].strip()
                unit_desc = redact_sensitive_text(unit_desc)
                execution_flow.append(f"Finished: {unit_desc}")

            elif event_type == "METHOD_ENTRY":
                # e.g. [2]|01p...|AccountTriggerHandler.handleBeforeUpdate(List<Account>)
                parts = payload.split("|")
                line_no = None
                if len(parts) >= 1 and parts[0].startswith("[") and parts[0].endswith("]"):
                    line_val = parts[0][1:-1]
                    if line_val.isdigit():
                        line_no = int(line_val)
                method_sig = parts[-1].strip() if parts else ""
                if method_sig:
                    method_sig = redact_sensitive_text(method_sig)
                    execution_flow.append(f"Invoked: {method_sig}")

            # ------------------------------------------------------------------
            # E. HTTP Callouts
            # ------------------------------------------------------------------
            elif event_type == "CALLOUT_REQUEST":
                # [line]|endpoint|method
                parts = payload.split("|")
                endpoint = parts[1].strip() if len(parts) > 1 else payload
                method = parts[2].strip() if len(parts) > 2 else "GET"
                callout_obs = SalesforceCalloutObservation(
                    endpoint=redact_sensitive_text(endpoint),
                    method=method
                )
                callout_observations.append(callout_obs)
                events.append(
                    SalesforceRuntimeEvent(
                        event_id=f"RTE-{event_counter:04d}",
                        event_type="CALLOUT",
                        timestamp_offset_nanos=nanos,
                        details=f"Callout {method} to {callout_obs.endpoint}",
                        severity="INFO",
                        raw_snippet=redact_sensitive_text(line_str)
                    )
                )
                event_counter += 1

        # Deduplicate and sort SOQL observations
        soql_list = list(soql_queries_map.values())
        soql_list.sort(key=lambda x: x.count, reverse=True)

        if not found_limit_block:
            gov_limits.has_cumulative_metrics = False
            if is_truncated:
                log_completeness = "truncated_events"
            else:
                log_completeness = "missing_limits"
                limitations.append("Log does not contain a CUMULATIVE_LIMIT_USAGE block; telemetry metrics may be incomplete.")
        else:
            gov_limits.has_cumulative_metrics = True
            log_completeness = "truncated_events" if is_truncated else "complete"

        # Check limit breach vs approaching
        is_breached = (
            (gov_limits.soql_queries >= gov_limits.soql_queries_limit and gov_limits.soql_queries_limit > 0) or
            (gov_limits.dml_statements >= gov_limits.dml_statements_limit and gov_limits.dml_statements_limit > 0) or
            (gov_limits.cpu_time_ms >= gov_limits.cpu_time_limit_ms and gov_limits.cpu_time_limit_ms > 0) or
            (gov_limits.heap_bytes >= gov_limits.heap_limit_bytes and gov_limits.heap_limit_bytes > 0) or
            any("limit" in e.exception_type.lower() for e in exceptions)
        )
        gov_limits.is_limit_exceeded = is_breached

        approaching = []
        if gov_limits.soql_queries_limit > 0 and (gov_limits.soql_queries / gov_limits.soql_queries_limit) >= 0.8 and not is_breached:
            approaching.append(f"SOQL ({gov_limits.soql_queries}/{gov_limits.soql_queries_limit})")
        if gov_limits.dml_statements_limit > 0 and (gov_limits.dml_statements / gov_limits.dml_statements_limit) >= 0.8:
            approaching.append(f"DML ({gov_limits.dml_statements}/{gov_limits.dml_statements_limit})")
        if gov_limits.cpu_time_limit_ms > 0 and (gov_limits.cpu_time_ms / gov_limits.cpu_time_limit_ms) >= 0.8:
            approaching.append(f"CPU ({gov_limits.cpu_time_ms}/{gov_limits.cpu_time_limit_ms}ms)")
        if gov_limits.heap_limit_bytes > 0 and (gov_limits.heap_bytes / gov_limits.heap_limit_bytes) >= 0.8:
            approaching.append(f"Heap ({gov_limits.heap_bytes}/{gov_limits.heap_limit_bytes} bytes)")
        gov_limits.approaching_limits = approaching

        # Mock tagging
        is_mock = False
        mock_disclaimer = None
        if metadata and getattr(metadata, "is_mock", False):
            is_mock = True
            mock_disclaimer = getattr(metadata, "mock_disclaimer", None) or "SIMULATED DATA | NOT FROM A REAL SALESFORCE ORG"

        return SalesforceRuntimeAnalysis(
            log_id=log_id,
            log_metadata=metadata,
            status="truncated" if is_truncated else "completed",
            exceptions=exceptions,
            governor_limits=gov_limits,
            soql_observations=soql_list,
            dml_observations=dml_observations,
            callout_observations=callout_observations,
            execution_flow=execution_flow[:50],  # Keep top 50 key flow milestones
            events=events[:100],                 # Keep top 100 structured event records
            total_events_parsed=len(lines),
            is_truncated=is_truncated,
            log_completeness=log_completeness,
            execution_context=exec_ctx,
            is_mock=is_mock,
            mock_disclaimer=mock_disclaimer,
            parsing_limitations=limitations,
            duration_ms=round((time.perf_counter() - start_time) * 1000, 2)
        )

    # -----------------------------------------------------------------------
    # Helper Parsing Methods
    # -----------------------------------------------------------------------

    def _parse_exception_event(self, payload: str, is_fatal: bool) -> Optional[SalesforceRuntimeException]:
        """
        Parses EXCEPTION_THROWN or FATAL_ERROR payload:
        e.g. "[28]|System.NullPointerException: Attempt to de-reference a null object"
        """
        parts = payload.split("|")
        line_num = None
        msg_part = payload

        if len(parts) >= 2 and parts[0].startswith("[") and parts[0].endswith("]"):
            raw_line = parts[0][1:-1]
            if raw_line.isdigit():
                line_num = int(raw_line)
            msg_part = "|".join(parts[1:])

        # Format: ExceptionClassName: Error message text
        colon_idx = msg_part.find(":")
        if colon_idx != -1:
            exc_type = msg_part[:colon_idx].strip()
            exc_msg = msg_part[colon_idx + 1:].strip()
        else:
            exc_type = "System.Exception"
            exc_msg = msg_part.strip()

        return SalesforceRuntimeException(
            exception_type=exc_type,
            message=redact_sensitive_text(exc_msg),
            line_number=line_num,
            is_fatal=is_fatal
        )

    def _parse_soql_begin(self, payload: str) -> Optional[SalesforceSOQLObservation]:
        """
        Parses SOQL_EXECUTE_BEGIN payload:
        e.g. "[14]|Aggregations:0|SELECT Id, Name FROM Account WHERE ..."
        """
        parts = payload.split("|")
        line_num = None
        query = payload

        for part in parts:
            if part.startswith("[") and part.endswith("]"):
                raw_num = part[1:-1]
                if raw_num.isdigit():
                    line_num = int(raw_num)
            elif "SELECT " in part.upper():
                query = part.strip()

        # Sanitize query and redact literals
        clean_query = redact_sensitive_text(query)
        # Normalize whitespace
        clean_query = " ".join(clean_query.split())

        return SalesforceSOQLObservation(
            query=clean_query,
            count=1,
            line_numbers=[line_num] if line_num else []
        )

    def _parse_dml_begin(self, payload: str) -> Optional[SalesforceDMLObservation]:
        """
        Parses DML_BEGIN payload:
        e.g. "[45]|Op:Insert|Type:Contact|Rows:1"
        """
        parts = payload.split("|")
        line_num = None
        op = "DML"
        obj_name = None
        rows = 1

        for part in parts:
            if part.startswith("[") and part.endswith("]"):
                raw_num = part[1:-1]
                if raw_num.isdigit():
                    line_num = int(raw_num)
            elif part.startswith("Op:"):
                op = part[3:].strip()
            elif part.startswith("Type:"):
                obj_name = part[5:].strip()
            elif part.startswith("Rows:"):
                raw_rows = part[5:].strip()
                if raw_rows.isdigit():
                    rows = int(raw_rows)

        return SalesforceDMLObservation(
            operation=op,
            object_name=obj_name,
            rows=rows,
            line_number=line_num
        )

    def _parse_limit_line(self, line: str, limits: SalesforceGovernorLimitSnapshot):
        """
        Extracts values from CUMULATIVE_LIMIT_USAGE rows.
        e.g.:
          "Number of SOQL queries: 101 out of 100"
          "Number of query rows: 101 out of 50000"
          "Number of DML statements: 2 out of 150"
          "Maximum CPU time: 420 out of 10000 ms"
          "Maximum heap size: 105200 out of 6000000 bytes"
          "Number of callouts: 1 out of 100"
        """
        # SOQL queries
        m = re.search(r"Number of SOQL queries:\s*(\d+)\s*out of\s*(\d+)", line, re.I)
        if m:
            limits.soql_queries = int(m.group(1))
            limits.soql_queries_limit = int(m.group(2))
            return

        # SOQL rows
        m = re.search(r"Number of query rows:\s*(\d+)\s*out of\s*(\d+)", line, re.I)
        if m:
            limits.soql_query_rows = int(m.group(1))
            limits.soql_query_rows_limit = int(m.group(2))
            return

        # DML statements
        m = re.search(r"Number of DML statements:\s*(\d+)\s*out of\s*(\d+)", line, re.I)
        if m:
            limits.dml_statements = int(m.group(1))
            limits.dml_statements_limit = int(m.group(2))
            return

        # DML rows
        m = re.search(r"Number of DML rows:\s*(\d+)\s*out of\s*(\d+)", line, re.I)
        if m:
            limits.dml_rows = int(m.group(1))
            limits.dml_rows_limit = int(m.group(2))
            return

        # CPU time
        m = re.search(r"Maximum CPU time:\s*(\d+)\s*out of\s*(\d+)", line, re.I)
        if m:
            limits.cpu_time_ms = int(m.group(1))
            limits.cpu_time_limit_ms = int(m.group(2))
            return

        # Heap size
        m = re.search(r"Maximum heap size:\s*(\d+)\s*out of\s*(\d+)", line, re.I)
        if m:
            limits.heap_bytes = int(m.group(1))
            limits.heap_limit_bytes = int(m.group(2))
            return

        # Callouts
        m = re.search(r"Number of callouts:\s*(\d+)\s*out of\s*(\d+)", line, re.I)
        if m:
            limits.callouts = int(m.group(1))
            limits.callouts_limit = int(m.group(2))
            return


salesforce_runtime_log_parser = SalesforceRuntimeLogParser()
