"""
Salesforce Apex Code Intelligence - Context Service
Phase 1: Read-only investigation service that determines Apex relevance,
resolves authorized repositories, fetches and parses Apex source files within strict limits,
and correlates source structure with error context to produce structured technical findings.
"""

import re
import time
import asyncio
import logging
from typing import Dict, Any, List, Optional, Tuple

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.apex_intelligence_models import (
    ApexRelevanceDecision,
    ApexSourceFile,
    ApexSourceStructure,
    ApexDiagnosticFinding,
    ApexExecutionBoundary,
    ApexCodeAnalysisResult
)
from app.services.code_engineering.apex_parser import apex_parser
from app.services.tenant_repository_service import tenant_repository_service
from app.services.github_service import github_service, CrossTenantAccessError
from app.core.tenant_context import current_tenant

logger = logging.getLogger(__name__)

# Sensitive pattern regexes for redacting secrets in source previews
SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|password|bearer|token)\s*[:=]\s*['\"][^'\"]+['\"]"),
    re.compile(r"Bearer\s+[a-zA-Z0-9_\-\.]{20,}"),
    re.compile(r"(ghp_[a-zA-Z0-9]{36}|ghs_[a-zA-Z0-9]{36})"),
]

# Common non-Apex indicators (operational, auth, general questions)
NON_APEX_INDICATORS = [
    "password reset",
    "reset password",
    "forgot password",
    "unlock account",
    "new user setup",
    "permission set assignment",
    "assign permission",
    "deactivate user",
    "report export",
    "dashboard refresh",
    "general support",
    "how do i",
]

# Apex exception names
APEX_EXCEPTIONS = [
    "System.NullPointerException",
    "NullPointerException",
    "System.LimitException",
    "LimitException",
    "System.DmlException",
    "DmlException",
    "System.QueryException",
    "QueryException",
    "System.CalloutException",
    "CalloutException",
    "System.AssertException",
    "AssertException",
    "System.TypeException",
    "TypeException",
    "System.ListException",
    "ListException",
    "System.AsyncException",
    "AsyncException",
]

# Apex error phrases
APEX_ERROR_PHRASES = [
    "Apex script unhandled exception",
    "Apex script unhandled trigger exception",
    "Too many SOQL queries: 101",
    "Too many DML statements: 151",
    "Maximum trigger depth exceeded",
    "Apex CPU time limit exceeded",
    "caused by: System.",
    "Apex Class",
    "Apex Trigger",
    "System.schedule",
    "Database.executeBatch",
    "Test.startTest",
]


def redact_secrets(text: str) -> str:
    """Masks secrets and credentials in source snippets."""
    if not text:
        return ""
    result = re.sub(
        r"(?i)(api[_-]?key|secret|password|bearer|token)\s*[:=]\s*['\"][^'\"]+['\"]",
        r"\1 = '[REDACTED_SECRET]'",
        text
    )
    result = re.sub(r"Bearer\s+[a-zA-Z0-9_\-\.]{15,}", "Bearer [REDACTED_SECRET]", result)
    result = re.sub(r"(ghp_[a-zA-Z0-9]{20,}|ghs_[a-zA-Z0-9]{20,})", "[REDACTED_SECRET]", result)
    return result


class ApexCodeContextService:
    """
    Read-only investigation orchestrator for Salesforce Apex code repositories.
    """

    def determine_relevance(self, ticket_context: Dict[str, Any]) -> ApexRelevanceDecision:
        """
        Evaluates whether a ticket involves Salesforce Apex code defects requiring repository inspection.
        Returns ApexRelevanceDecision with candidate symbols, exceptions, and line numbers.
        """
        summary = str(ticket_context.get("summary") or "").strip()
        description = str(ticket_context.get("description") or "").strip()
        error_msg = str(ticket_context.get("error_message") or ticket_context.get("error") or "").strip()
        stack_trace = str(ticket_context.get("stack_trace") or "").strip()

        combined_text = f"{summary}\n{description}\n{error_msg}\n{stack_trace}"
        lower_text = combined_text.lower()

        detected_indicators: List[str] = []
        extracted_symbols: List[str] = []
        detected_exception: Optional[str] = None
        extracted_line_no: Optional[int] = None

        # 1. Quick exit check for pure operational / password reset tickets with no code content
        is_operational = any(noi in lower_text for noi in NON_APEX_INDICATORS)

        # 2. Check for Apex Exceptions
        for exc in APEX_EXCEPTIONS:
            if exc.lower() in lower_text:
                detected_indicators.append(exc)
                if not detected_exception:
                    detected_exception = exc

        # 3. Check for Apex Error Phrases
        for phrase in APEX_ERROR_PHRASES:
            if phrase.lower() in lower_text:
                detected_indicators.append(phrase)

        # 4. Extract Stack Trace file, method, line numbers, and column:
        # e.g., "Class.AccountService.updateAccounts: line 42, column 1"
        # or "Trigger.AccountTrigger: line 15, column 1"
        stack_frames = []
        stack_pattern = re.compile(
            r"(?i)\b(Class|Trigger)\.([a-zA-Z0-9_]+)(?:\.([a-zA-Z0-9_]+))?:\s*line\s*(\d+)(?:,\s*column\s*(\d+))?"
        )
        extracted_method = None
        for match in stack_pattern.finditer(combined_text):
            st_kind, st_name, st_method, st_line, st_col = match.groups()
            line_int = int(st_line) if st_line else None
            frame = {
                "kind": st_kind.capitalize(),
                "symbol": st_name,
                "method": st_method if st_method else None,
                "line_number": line_int,
                "column": int(st_col) if st_col else None,
                "raw_frame": match.group(0)
            }
            stack_frames.append(frame)
            desc_str = f"Stack trace: {st_kind}.{st_name}" + (f".{st_method}" if st_method else "") + f" line {st_line}"
            detected_indicators.append(desc_str)
            extracted_symbols.append(st_name)
            if not extracted_line_no and line_int:
                extracted_line_no = line_int
                extracted_method = st_method

        # 5. Extract Apex file references: e.g. "AccountTrigger.trigger" or "ContactService.cls"
        file_ref_matches = re.findall(r"\b([a-zA-Z0-9_]+)\.(cls|trigger)\b", combined_text, re.IGNORECASE)
        for base_name, ext in file_ref_matches:
            detected_indicators.append(f"File reference: {base_name}.{ext}")
            extracted_symbols.append(base_name)

        # 6. Extract candidate class / trigger naming patterns
        # e.g. AccountTriggerHandler, InvoiceBatch, ContactController
        symbol_matches = re.findall(
            r"\b([A-Z][a-zA-Z0-9_]*(?:Trigger|Handler|Service|Controller|Batch|Queueable|Helper|Util))\b",
            combined_text
        )
        for sym in symbol_matches:
            if sym not in extracted_symbols:
                extracted_symbols.append(sym)

        # Remove duplicates while preserving order
        unique_symbols = list(dict.fromkeys(extracted_symbols))
        unique_indicators = list(dict.fromkeys(detected_indicators))

        # Calculate relevance confidence
        if detected_exception or stack_frames or file_ref_matches:
            should_analyze = True
            confidence = 0.95 if stack_frames else 0.85
            reason = f"Detected Apex runtime exception or stack trace signature: {', '.join(unique_indicators[:3])}"
        elif len(unique_indicators) >= 2 or (unique_symbols and any("apex" in ind.lower() or "trigger" in ind.lower() for ind in unique_indicators)):
            should_analyze = True
            confidence = 0.75
            reason = f"Detected Apex code indicators and candidate symbols: {', '.join(unique_indicators[:3])}"
        elif is_operational and not unique_indicators:
            should_analyze = False
            confidence = 0.1
            reason = "Ticket appears to be a standard operational or configuration request with no Apex indicators."
        elif "apex" in lower_text or "trigger" in lower_text:
            should_analyze = True
            confidence = 0.6
            reason = "Generic mention of Apex or trigger in ticket content."
        else:
            should_analyze = False
            confidence = 0.05
            reason = "No Apex code, exception, trigger, or stack trace patterns detected."

        return ApexRelevanceDecision(
            should_analyze_apex=should_analyze,
            confidence=confidence,
            reason=reason,
            detected_indicators=unique_indicators,
            extracted_symbols=unique_symbols,
            extracted_exception=detected_exception,
            extracted_line_number=extracted_line_no,
            extracted_method=extracted_method,
            stack_frames=stack_frames
        )

    async def resolve_repository(
        self,
        tenant_id: str,
        project_key: str
    ) -> Optional[Tuple[str, str]]:
        """
        Resolves the authorized repository for this tenant and project key.
        Returns (full_name, default_branch) or None if unmapped.
        """
        async with AsyncSessionLocal() as session:
            try:
                repo = await tenant_repository_service.resolve_repository_for_ticket(
                    session=session,
                    tenant_id=tenant_id,
                    jira_project_key=project_key
                )
                if repo:
                    return repo.full_name, repo.default_branch or "main"
                return None
            except CrossTenantAccessError as e:
                logger.warning(f"[ApexContext] Cross-tenant access blocked: {e}")
                raise
            except Exception as e:
                logger.warning(f"[ApexContext] Repository resolution failed for {project_key}: {e}")
                return None

    async def discover_and_retrieve_files(
        self,
        tenant_id: str,
        repo_full_name: str,
        candidate_symbols: List[str],
        ref: Optional[str] = "main"
    ) -> List[ApexSourceFile]:
        """
        Discovers and retrieves Apex source files (.cls and .trigger) from the authorized GitHub repository.
        Enforces strict limits:
        - apex_max_retrieved_files
        - apex_max_file_size_bytes
        - apex_max_total_source_bytes
        """
        if "/" not in repo_full_name:
            return []

        owner, repo = repo_full_name.split("/", 1)
        retrieved_files: List[ApexSourceFile] = []
        seen_paths = set()
        total_bytes = 0

        max_files = getattr(settings, "apex_max_retrieved_files", 10)
        max_file_size = getattr(settings, "apex_max_file_size_bytes", 150000)
        max_total_bytes = getattr(settings, "apex_max_total_source_bytes", 500000)

        async with AsyncSessionLocal() as session:
            # Step 1: Query GitHub Search for candidate symbols
            candidate_paths: List[str] = []
            for symbol in candidate_symbols[:5]:  # Limit queries to top 5 symbols
                try:
                    search_results = await github_service.search_code(
                        session=session,
                        tenant_id=tenant_id,
                        owner=owner,
                        repo=repo,
                        query=f"filename:{symbol}"
                    )
                    for item in search_results:
                        p = item.get("path", "")
                        if (p.endswith(".cls") or p.endswith(".trigger")) and p not in seen_paths:
                            seen_paths.add(p)
                            candidate_paths.append(p)
                except Exception as e:
                    logger.info(f"[ApexContext] Symbol search for '{symbol}' in {repo_full_name} had notice: {e}")

            # If no files found from symbol search, look for standard Salesforce paths
            if not candidate_paths:
                fallback_search_paths = [
                    f"force-app/main/default/classes/{s}.cls" for s in candidate_symbols
                ] + [
                    f"force-app/main/default/triggers/{s}.trigger" for s in candidate_symbols
                ]
                candidate_paths.extend([p for p in fallback_search_paths if p not in seen_paths])

            # Step 2: Fetch contents of candidate files
            for file_path in candidate_paths:
                if len(retrieved_files) >= max_files:
                    logger.info(f"[ApexContext] Reached max file limit ({max_files}). Stopping retrieval.")
                    break

                try:
                    res = await github_service.get_file_content(
                        session=session,
                        tenant_id=tenant_id,
                        owner=owner,
                        repo=repo,
                        path=file_path,
                        ref=ref
                    )

                    file_size = res.get("size", len(res.get("content", "")))

                    # Enforce per-file size limit
                    if file_size > max_file_size:
                        retrieved_files.append(ApexSourceFile(
                            path=file_path,
                            retrieval_status="size_exceeded",
                            source_type="trigger" if file_path.endswith(".trigger") else "class",
                            size_bytes=file_size,
                            sha=res.get("sha")
                        ))
                        continue

                    # Enforce total byte limit
                    if total_bytes + file_size > max_total_bytes:
                        logger.info(f"[ApexContext] Reached max total bytes limit ({max_total_bytes}). Stopping retrieval.")
                        break

                    content = res.get("content", "")
                    clean_preview = redact_secrets(content[:1500])

                    source_type = "trigger" if file_path.endswith(".trigger") else "class"
                    if file_path.endswith("-meta.xml"):
                        source_type = "meta_xml"

                    retrieved_files.append(ApexSourceFile(
                        path=file_path,
                        retrieval_status="retrieved",
                        source_type=source_type,
                        size_bytes=file_size,
                        sha=res.get("sha"),
                        content_preview=clean_preview
                    ))
                    total_bytes += file_size

                except Exception as e:
                    logger.info(f"[ApexContext] Could not fetch {file_path}: {e}")
                    retrieved_files.append(ApexSourceFile(
                        path=file_path,
                        retrieval_status="not_found",
                        source_type="trigger" if file_path.endswith(".trigger") else "class",
                        size_bytes=0
                    ))

        return retrieved_files

    def analyze_source_files(
        self,
        files_with_content: List[Tuple[ApexSourceFile, str]],
        relevance: ApexRelevanceDecision
    ) -> Tuple[ApexSourceStructure, List[ApexDiagnosticFinding]]:
        """
        Parses source files, aggregates symbols, and correlates with detected ticket indicators.
        """
        all_symbols = []
        all_dependencies = []
        all_gov_hazards = []
        all_np_hazards = []
        classes_count = 0
        triggers_count = 0
        soql_count = 0
        dml_count = 0

        findings: List[ApexDiagnosticFinding] = []

        for source_file, raw_code in files_with_content:
            struct = apex_parser.parse_file(source_file.path, raw_code)

            all_symbols.extend(struct.symbols)
            all_dependencies.extend(struct.dependencies)
            all_gov_hazards.extend(struct.governor_limit_hazards)
            all_np_hazards.extend(struct.null_pointer_hazards)

            classes_count += struct.classes_count
            triggers_count += struct.triggers_count
            soql_count += struct.soql_queries_count
            dml_count += struct.dml_operations_count

            # Correlate hazards into Diagnostic Findings
            for idx, gh in enumerate(struct.governor_limit_hazards, start=1):
                h_type = gh.get("hazard_type")
                line_no = gh.get("line_number")
                enc_method = gh.get("enclosing_method")

                # Multi-level confidence & finding type assessment
                is_line_match = any(
                    sf.get("symbol") in [s.name for s in struct.symbols] and sf.get("line_number") == line_no
                    for sf in relevance.stack_frames
                )
                is_exc_match = (
                    (relevance.extracted_exception in ["LimitException", "System.LimitException"]) or
                    ("101" in relevance.reason or "151" in relevance.reason)
                )

                if is_line_match:
                    f_type = "verified_runtime_cause"
                    conf = 0.96
                    desc = f"Verified Runtime Governor Limit Cause: Stack trace line {line_no} directly matches {gh.get('rule')} in {source_file.path}."
                    lim_note = None
                elif is_exc_match:
                    f_type = "probable_root_cause"
                    conf = 0.85
                    desc = f"Probable Governor Limit Root Cause: {gh.get('rule')} in {source_file.path} at line {line_no} correlates with ticket exception."
                    lim_note = "Correlated with ticket LimitException signature; line number not verified by live stack trace."
                else:
                    f_type = "potential_hazard"
                    conf = 0.65
                    desc = f"Potential Governor Limit Hazard: {gh.get('rule')} identified in {source_file.path} at line {line_no}."
                    lim_note = "Static analysis observation: Not confirmed as runtime cause without live logs."

                findings.append(ApexDiagnosticFinding(
                    finding_id=f"APEX-GOV-{len(findings) + 1:03d}",
                    category="governor_limit",
                    finding_type=f_type,
                    description=desc,
                    source_file=source_file.path,
                    symbol=enc_method,
                    line_number=line_no,
                    evidence=gh.get("code_snippet", ""),
                    confidence=conf,
                    limitation_note=lim_note
                ))

            for idx, nph in enumerate(struct.null_pointer_hazards, start=1):
                line_no = nph.get("line_number")
                h_type = nph.get("hazard_type")
                lim_rule = nph.get("limitation_note")

                is_line_match = any(
                    sf.get("symbol") in [s.name for s in struct.symbols] and sf.get("line_number") == line_no
                    for sf in relevance.stack_frames
                )
                is_exc_match = relevance.extracted_exception in ["NullPointerException", "System.NullPointerException"]

                if is_line_match:
                    f_type = "verified_runtime_cause"
                    conf = 0.95
                    desc = f"Verified Runtime Null Pointer Cause: Stack trace line {line_no} matches {nph.get('rule')} in {source_file.path}."
                    lim_note = None
                elif is_exc_match:
                    f_type = "probable_root_cause"
                    conf = 0.80
                    desc = f"Probable Null Pointer Root Cause: {nph.get('rule')} in {source_file.path} at line {line_no} correlates with ticket exception."
                    lim_note = lim_rule or "Correlated with ticket NullPointerException signature; line number not verified by stack trace."
                else:
                    f_type = "potential_hazard"
                    conf = 0.60
                    desc = f"Potential Null Dereference Hazard: {nph.get('rule')} in {source_file.path} at line {line_no}."
                    lim_note = lim_rule or "Static analysis observation: Pattern may be guarded in surrounding control flow."

                findings.append(ApexDiagnosticFinding(
                    finding_id=f"APEX-NP-{len(findings) + 1:03d}",
                    category="null_pointer",
                    finding_type=f_type,
                    description=desc,
                    source_file=source_file.path,
                    line_number=line_no,
                    evidence=nph.get("code_snippet", ""),
                    confidence=conf,
                    limitation_note=lim_note
                ))

            # Stack trace direct correlation: ONLY for files and symbols verified in retrieved source
            for sf in relevance.stack_frames:
                sf_sym = sf.get("symbol")
                sf_line = sf.get("line_number")
                matching_syms = [s for s in struct.symbols if s.name == sf_sym]
                if matching_syms:
                    target_sym = matching_syms[0]
                    findings.append(ApexDiagnosticFinding(
                        finding_id=f"APEX-STACK-{len(findings) + 1:03d}",
                        category="exception_correlation",
                        finding_type="verified_runtime_cause",
                        description=f"Stack trace directly points to symbol '{target_sym.name}' in {source_file.path} at line {sf_line}.",
                        source_file=source_file.path,
                        symbol=target_sym.name,
                        line_number=sf_line,
                        evidence=f"Symbol declaration: {target_sym.signature or target_sym.name}",
                        confidence=0.98,
                        limitation_note=None
                    ))

        combined_structure = ApexSourceStructure(
            parsing_status="complete" if files_with_content else "partial",
            symbols=all_symbols,
            dependencies=all_dependencies,
            classes_count=classes_count,
            triggers_count=triggers_count,
            soql_queries_count=soql_count,
            dml_operations_count=dml_count,
            governor_limit_hazards=all_gov_hazards,
            null_pointer_hazards=all_np_hazards
        )

        return combined_structure, findings

    async def investigate_ticket(
        self,
        ticket_id: str,
        ticket_context: Dict[str, Any],
        tenant_id: Optional[str] = None
    ) -> ApexCodeAnalysisResult:
        """
        Main entry point for Apex Code Intelligence Phase 1.
        Evaluates relevance, resolves authorized repository, retrieves source files,
        runs deterministic parser, and builds read-only analysis context.
        """
        tenant_id = tenant_id or current_tenant()
        start_time = time.time()
        timeout = getattr(settings, "apex_investigation_timeout_seconds", 25.0)

        # Safety boundary: Immutable assertions of zero code mutation or execution
        boundary = ApexExecutionBoundary(
            repository_read_only=True,
            code_modified=False,
            code_executed=False,
            salesforce_org_modified=False,
            deployment_performed=False
        )

        # 1. Check feature flag
        if not getattr(settings, "apex_code_intelligence_enabled", False):
            return ApexCodeAnalysisResult(
                ticket_id=ticket_id,
                relevance=ApexRelevanceDecision(
                    should_analyze_apex=False,
                    reason="Apex Code Intelligence is currently disabled by configuration (APEX_CODE_INTELLIGENCE_ENABLED=False)."
                ),
                execution_boundary=boundary,
                status="skipped",
                error_message="Feature flag disabled",
                duration_ms=(time.time() - start_time) * 1000
            )

        try:
            try:
                asyncio.get_running_loop()
                return await asyncio.wait_for(
                    self._execute_investigation(ticket_id, ticket_context, tenant_id, boundary, start_time),
                    timeout=timeout
                )
            except RuntimeError:
                return await self._execute_investigation(ticket_id, ticket_context, tenant_id, boundary, start_time)
        except asyncio.TimeoutError:
            logger.warning(f"[ApexContext] Investigation timed out after {timeout}s for {ticket_id}")
            return ApexCodeAnalysisResult(
                ticket_id=ticket_id,
                relevance=self.determine_relevance(ticket_context),
                execution_boundary=boundary,
                status="partial",
                error_message=f"Investigation timed out after {timeout} seconds",
                duration_ms=(time.time() - start_time) * 1000
            )
        except Exception as e:
            logger.error(f"[ApexContext] Unexpected error during investigation for {ticket_id}: {e}", exc_info=True)
            return ApexCodeAnalysisResult(
                ticket_id=ticket_id,
                relevance=self.determine_relevance(ticket_context),
                execution_boundary=boundary,
                status="error",
                error_message=str(e),
                duration_ms=(time.time() - start_time) * 1000
            )

    async def _execute_investigation(
        self,
        ticket_id: str,
        ticket_context: Dict[str, Any],
        tenant_id: str,
        boundary: ApexExecutionBoundary,
        start_time: float
    ) -> ApexCodeAnalysisResult:
        """Internal execution helper under timeout management."""
        # 1. Determine Relevance
        relevance = self.determine_relevance(ticket_context)
        if not relevance.should_analyze_apex:
            return ApexCodeAnalysisResult(
                ticket_id=ticket_id,
                relevance=relevance,
                execution_boundary=boundary,
                status="skipped",
                duration_ms=(time.time() - start_time) * 1000
            )

        # 2. Resolve Repository
        # STRICT SECURITY: Resolves ONLY from authorized tenant mappings.
        # Any arbitrary 'repository_url' or 'repo' in ticket_context is explicitly ignored.
        project_key = (ticket_id.split("-")[0] if "-" in ticket_id else "KAN").upper().strip()
        try:
            repo_info = await self.resolve_repository(tenant_id, project_key)
        except CrossTenantAccessError:
            return ApexCodeAnalysisResult(
                ticket_id=ticket_id,
                relevance=relevance,
                execution_boundary=boundary,
                status="partial",
                error_message="Access Denied: Cross-tenant access blocked.",
                duration_ms=(time.time() - start_time) * 1000
            )

        if not repo_info:
            return ApexCodeAnalysisResult(
                ticket_id=ticket_id,
                relevance=relevance,
                execution_boundary=boundary,
                status="partial",
                error_message=f"No authorized repository mapped for project '{project_key}' and tenant '{tenant_id}'.",
                duration_ms=(time.time() - start_time) * 1000
            )

        repo_name, default_branch = repo_info

        # 3. Discover and retrieve files
        try:
            retrieved_files = await self.discover_and_retrieve_files(
                tenant_id=tenant_id,
                repo_full_name=repo_name,
                candidate_symbols=relevance.extracted_symbols,
                ref=default_branch
            )
        except Exception as exc:
            logger.error(f"[ApexContext] File discovery failed for {ticket_id} ({repo_name}): {exc}")
            return ApexCodeAnalysisResult(
                ticket_id=ticket_id,
                relevance=relevance,
                repository_resolved=repo_name,
                branch_or_ref=default_branch,
                execution_boundary=boundary,
                status="error",
                error_message=str(exc),
                duration_ms=(time.time() - start_time) * 1000
            )

        # 4. Analyze source files
        files_with_content: List[Tuple[ApexSourceFile, str]] = [
            (f, f.content_preview or "") for f in retrieved_files if f.retrieval_status == "retrieved" and f.content_preview
        ]

        structure, findings = self.analyze_source_files(files_with_content, relevance)

        duration = (time.time() - start_time) * 1000

        return ApexCodeAnalysisResult(
            ticket_id=ticket_id,
            relevance=relevance,
            repository_resolved=repo_name,
            branch_or_ref=default_branch,
            files_inspected=retrieved_files,
            structure=structure,
            diagnostic_findings=findings,
            execution_boundary=boundary,
            status="success" if retrieved_files else "partial",
            duration_ms=duration
        )


apex_code_context_service = ApexCodeContextService()
