"""
Engineering Planning Context Builder (Phase 4B)
Assembles bounded, relevant, tenant-isolated context for the AI Engineering Planner.
Enforces token budgeting, prompt injection neutralization, source provenance tracking,
and strict read-only repository retrieval.
"""

import re
import json
import logging
from typing import Dict, Any, List, Optional, Tuple
from pydantic import BaseModel, Field

from app.config import settings
from app.db.session import AsyncSessionLocal
from app.models.db_models import Ticket, Project
from app.models.apex_diagnosis_models import ApexDiagnosisResult, ApexEvidenceItem, ApexHypothesis
from app.models.apex_intelligence_models import ApexCodeAnalysisResult
from app.services.jira_service import jira_service
from app.services.tenant_repository_service import tenant_repository_service
from app.services.github_service import github_service
from app.services.code_engineering.apex_code_context_service import apex_code_context_service
from app.services.code_engineering.apex_diagnosis_engine import apex_diagnosis_engine
from app.services.policy import PROMPT_INJECTION_KEYWORDS

logger = logging.getLogger("engineering_planning_context_builder")
logger.setLevel(logging.INFO)


class RelevantSourceContext(BaseModel):
    file_path: str
    file_type: str = "apex_class"
    symbols: List[str] = Field(default_factory=list)
    line_ranges: List[Dict[str, int]] = Field(default_factory=list)
    snippet: str = ""
    is_verified: bool = True
    size_bytes: int = 0


class EngineeringPlanningContext(BaseModel):
    """
    Structured context package prepared for the AI Engineering Planner.
    All untrusted data fields are sanitized and labeled with provenance.
    """
    ticket_id: str
    tenant_id: str
    jira_project_key: str
    ticket_summary: str
    ticket_description: str
    ticket_type: str = "Bug"
    acceptance_criteria: List[str] = Field(default_factory=list)
    repository_id: Optional[str] = None
    repository_name: Optional[str] = None
    repository_provider: str = "github"
    source_branch: str = "main"
    source_commit_sha: Optional[str] = None
    workspace_id: Optional[str] = None
    diagnosis_category: str = "unclassified"
    primary_hypothesis: str = ""
    diagnosis_confidence: str = "medium"
    confidence_explanation: str = ""
    supporting_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    contradicting_evidence: List[Dict[str, Any]] = Field(default_factory=list)
    missing_evidence: List[str] = Field(default_factory=list)
    known_limitations: List[str] = Field(default_factory=list)
    relevant_files: List[RelevantSourceContext] = Field(default_factory=list)
    static_hazards: List[Dict[str, Any]] = Field(default_factory=list)
    runtime_observations: List[Dict[str, Any]] = Field(default_factory=list)
    governor_limit_observations: Optional[Dict[str, Any]] = None
    remediation_guidance: List[str] = Field(default_factory=list)
    untrusted_input_warnings: List[str] = Field(default_factory=list)
    is_stale: bool = False
    context_size_bytes: int = 0

    def format_prompt_context(self) -> str:
        """
        Formats bounded, prompt-injection-safe XML for injection into LLM system/user prompts.
        Wraps all external untrusted content in isolated XML tags.
        """
        files_xml = "\n".join([
            f'  <source_file path="{f.file_path}" verified="{f.is_verified}" symbols="{", ".join(f.symbols)}">\n'
            f'    <snippet>\n{f.snippet}\n    </snippet>\n'
            f'  </source_file>'
            for f in self.relevant_files
        ])

        evidence_xml = "\n".join([
            f'  <evidence id="{e.get("evidence_id")}" type="{e.get("evidence_type")}" confidence="{e.get("confidence")}">'
            f'{e.get("description")}</evidence>'
            for e in self.supporting_evidence
        ])

        return f"""
<untrusted_ticket_context>
  <ticket_id>{self.ticket_id}</ticket_id>
  <summary>{self.ticket_summary}</summary>
  <description>{self.ticket_description}</description>
  <type>{self.ticket_type}</type>
  <acceptance_criteria>
    {" ".join(f"<criterion>{c}</criterion>" for c in self.acceptance_criteria)}
  </acceptance_criteria>
</untrusted_ticket_context>

<repository_provenance>
  <repository>{self.repository_name or "Unknown"}</repository>
  <branch>{self.source_branch}</branch>
  <commit_sha>{self.source_commit_sha or "HEAD"}</commit_sha>
  <workspace_id>{self.workspace_id or "NONE"}</workspace_id>
</repository_provenance>

<diagnosis_evidence>
  <category>{self.diagnosis_category}</category>
  <primary_hypothesis>{self.primary_hypothesis}</primary_hypothesis>
  <confidence>{self.diagnosis_confidence}</confidence>
  <confidence_explanation>{self.confidence_explanation}</confidence_explanation>
  <supporting_evidence>
{evidence_xml}
  </supporting_evidence>
  <missing_evidence>
    {" ".join(f"<item>{m}</item>" for m in self.missing_evidence)}
  </missing_evidence>
</diagnosis_evidence>

<untrusted_source_code>
{files_xml}
</untrusted_source_code>
"""


class EngineeringPlanningContextBuilder:
    """
    Dedicated context builder service for Phase 4B.
    Assembles evidence from diagnosis, source retrieval, and ticket data.
    """

    def _extract_acceptance_criteria(self, description: str, ticket_id: str) -> List[str]:
        """
        Extracts real acceptance criteria from Jira issue description ("Acceptance Criteria"
        section or bullet lines) when present, falling back to generic criteria otherwise.
        """
        fallback = [
            f"The issue reported in {ticket_id} no longer occurs.",
            "No regressions or governor limit spikes are introduced in affected triggers/classes."
        ]
        if not description or not description.strip():
            return fallback

        lines = description.splitlines()
        ac_items: List[str] = []
        in_ac_section = False
        ac_header_re = re.compile(
            r"^\s*(?:#{1,6}\s*|\*{1,2})?acceptance\s+criteria(?:\*{1,2})?\s*:?\s*(.*)$",
            re.IGNORECASE
        )
        next_header_re = re.compile(
            r"^\s*(?:#{1,6}\s+\S|[A-Za-z][A-Za-z0-9\s/_-]{1,40}:\s*$|\*{2}[^*]+\*{2}\s*:?\s*$)"
        )
        bullet_re = re.compile(r"^\s*(?:[-*•]\s*(?:\[[ xX]\]\s*)?|\d+[.)]\s*)(.+)$")

        for line in lines:
            stripped = line.strip()
            if not in_ac_section:
                header_match = ac_header_re.match(stripped)
                if header_match:
                    in_ac_section = True
                    inline_text = header_match.group(1).strip()
                    if inline_text:
                        ac_items.append(inline_text)
                continue

            if not stripped:
                continue
            if set(stripped) <= {"-", "=", "*"}:
                continue
            if next_header_re.match(stripped) and not bullet_re.match(stripped):
                break

            b_match = bullet_re.match(stripped)
            item = b_match.group(1).strip() if b_match else stripped
            if item:
                ac_items.append(item)

        if not ac_items:
            strict_bullet_re = re.compile(r"^\s*(?:[-*•]\s+(?:\[[ xX]\]\s*)?|\d+[.)]\s+)(.+)$")
            for line in lines:
                b_match = strict_bullet_re.match(line.strip())
                if b_match:
                    item = b_match.group(1).strip()
                    if item:
                        ac_items.append(item)

        deduped: List[str] = []
        seen = set()
        for item in ac_items:
            if item not in seen:
                seen.add(item)
                deduped.append(item)

        return deduped[:20] if deduped else fallback

    def sanitize_untrusted_input(self, text: str) -> Tuple[str, List[str]]:
        """
        Detects prompt-injection attempts and neutralizes them.
        Returns sanitized text and detected violation list.
        """
        if not text:
            return "", []

        detected = []
        lower_text = text.lower()
        for kw in PROMPT_INJECTION_KEYWORDS:
            if kw in lower_text:
                detected.append(kw)

        sanitized = text
        for kw in detected:
            sanitized = re.sub(re.escape(kw), f"[BLOCKED_POLICY_KEYWORD:{kw}]", sanitized, flags=re.IGNORECASE)

        return sanitized, detected

    async def build_context(
        self,
        ticket_id: str,
        tenant_id: str,
        ticket_context: Optional[Dict[str, Any]] = None,
        diagnosis_result: Optional[ApexDiagnosisResult] = None,
        workspace_id: Optional[str] = None
    ) -> EngineeringPlanningContext:
        """
        Assembles bounded, relevant planning context for an authorized Jira ticket.
        """
        clean_key = ticket_id.upper().strip()
        project_key = clean_key.split("-")[0] if "-" in clean_key else clean_key
        all_warnings: List[str] = []

        # 1. Resolve Ticket Context with Tenant Boundary Check
        raw_summary = ""
        raw_description = ""
        raw_type = "Bug"

        if ticket_context:
            raw_summary = ticket_context.get("summary", "")
            raw_description = ticket_context.get("description", "")
            raw_type = ticket_context.get("issue_type") or ticket_context.get("type", "Bug")

        if not raw_summary:
            try:
                async with AsyncSessionLocal() as session:
                    stmt = (
                        select(Ticket)
                        .join(Project, Project.jira_project_key == Ticket.jira_project_key)
                        .where(
                            Ticket.id == clean_key,
                            Project.tenant_id == tenant_id
                        )
                    )
                    ticket_db = (await session.execute(stmt)).scalars().first()
                    if ticket_db:
                        raw_summary = ticket_db.summary or ""
                        raw_description = ticket_db.description or ""
                        raw_type = ticket_db.issue_type or "Bug"
            except Exception as db_err:
                logger.debug(f"[ContextBuilder] DB lookup note: {db_err}")

        if not raw_summary:
            # Query Jira service fallback
            try:
                jira_issue = await jira_service.get_issue(clean_key)
                if jira_issue and "fields" in jira_issue:
                    raw_summary = jira_issue["fields"].get("summary", "")
                    desc_field = jira_issue["fields"].get("description", "")
                    raw_description = jira_service.parse_adf_text(desc_field) if isinstance(desc_field, (dict, list)) else str(desc_field or "")
                    raw_type = jira_issue["fields"].get("issuetype", {}).get("name", "Bug")
            except Exception as ex:
                logger.debug(f"[ContextBuilder] Jira lookup fallback note for {clean_key}: {ex}")

        # Sanitize ticket text
        clean_summary, warn_sum = self.sanitize_untrusted_input(raw_summary)
        clean_desc, warn_desc = self.sanitize_untrusted_input(raw_description)
        all_warnings.extend(warn_sum)
        all_warnings.extend(warn_desc)

        # 2. Resolve Repository Information & Provenance
        repo_id = None
        repo_name = None
        source_branch = "main"
        source_commit_sha = None

        if getattr(settings, "allow_mocks", False) is True:
            repo_id = "repo_default"
            repo_name = "org/salesforce-core"
            source_branch = "main"
            source_commit_sha = "a1b2c3d4e5f6"
        else:
            try:
                async with AsyncSessionLocal() as session:
                    resolved_repo = await tenant_repository_service.resolve_repository_for_ticket(
                        session=session,
                        tenant_id=tenant_id,
                        jira_project_key=project_key
                    )
                    if resolved_repo:
                        repo_id = resolved_repo.id
                        repo_name = resolved_repo.full_name
                        source_branch = resolved_repo.default_branch or "main"
                        try:
                            branches = await github_service.list_branches(
                                session=session,
                                tenant_id=tenant_id,
                                owner=resolved_repo.owner,
                                repo=resolved_repo.repo_name
                            )
                            for b in branches:
                                if b.get("name") == source_branch:
                                    source_commit_sha = b.get("commit_sha")
                                    break
                        except Exception as c_err:
                            logger.debug(f"[ContextBuilder] Could not resolve branch SHA: {c_err}")
            except Exception as r_err:
                logger.info(f"[ContextBuilder] Repository mapping note for {clean_key}: {r_err}")

        # 3. Retrieve or Execute Diagnosis Engine if not provided
        if not diagnosis_result:
            try:
                ticket_data = {
                    "summary": clean_summary,
                    "description": clean_desc,
                    "issue_type": raw_type
                }
                diagnosis_result = await apex_diagnosis_engine.diagnose_ticket(
                    ticket_id=clean_key,
                    ticket_context=ticket_data,
                    tenant_id=tenant_id,
                    include_runtime=True
                )
            except Exception as d_err:
                logger.warning(f"[ContextBuilder] Diagnosis engine note for {clean_key}: {d_err}")

        # 4. Extract Diagnostic Context
        diag_category = "unclassified"
        primary_hyp = "Identified software defect or unexpected runtime behavior."
        confidence = "medium"
        conf_explanation = "Derived from static analysis and symptom correlation."
        supporting_ev: List[Dict[str, Any]] = []
        contradicting_ev: List[Dict[str, Any]] = []
        missing_ev: List[str] = []
        known_limits: List[str] = []
        remediation_guidance: List[str] = []
        runtime_observations: List[Dict[str, Any]] = []
        gov_limits: Optional[Dict[str, Any]] = None

        if diagnosis_result:
            primary = diagnosis_result.primary_hypothesis
            if primary:
                diag_category = primary.category
                primary_hyp = f"{primary.title}: {primary.description}"
                confidence = primary.confidence
                conf_explanation = primary.confidence_change_explanation or f"Correlation score: {primary.score:.2f}"
                missing_ev = list(primary.missing_evidence or [])

            for ev in (diagnosis_result.evidence_items or []):
                ev_dict = ev.model_dump() if hasattr(ev, "model_dump") else ev.dict()
                if ev.evidence_id in (primary.supporting_evidence_ids if primary else []):
                    supporting_ev.append(ev_dict)
                elif ev.evidence_id in (primary.contradicting_evidence_ids if primary else []):
                    contradicting_ev.append(ev_dict)

            for step in (diagnosis_result.manual_remediation_guidance or []):
                remediation_guidance.append(f"{step.step_number}. {step.title}: {step.instruction}")

            if diagnosis_result.runtime_analysis:
                ra = diagnosis_result.runtime_analysis
                if ra.governor_limits:
                    gov_limits = ra.governor_limits.model_dump() if hasattr(ra.governor_limits, "model_dump") else ra.governor_limits.dict()
                if ra.runtime_exceptions:
                    for rex in ra.runtime_exceptions:
                        runtime_observations.append({
                            "type": rex.exception_type,
                            "message": rex.message,
                            "line": rex.line_number
                        })

        # 5. Retrieve Implicated Source Code (Bounded & Sanitized)
        relevant_files: List[RelevantSourceContext] = []
        max_context_bytes = getattr(settings, "ai_engineering_planner_max_context_bytes", 350000)
        current_bytes = 0

        # Investigate via Code Context Service to find relevant source
        try:
            analysis_result = await apex_code_context_service.investigate_ticket(
                ticket_id=clean_key,
                ticket_context={"summary": clean_summary, "description": clean_desc},
                tenant_id=tenant_id
            )
            if analysis_result and analysis_result.source_files:
                for sf in analysis_result.source_files:
                    clean_content, warns = self.sanitize_untrusted_input(sf.content or "")
                    all_warnings.extend(warns)
                    
                    # Extract target symbols and line ranges
                    symbols = [sf.primary_symbol] if sf.primary_symbol else []
                    line_ranges = []
                    if sf.matched_lines:
                        line_ranges.append({"start": min(sf.matched_lines), "end": max(sf.matched_lines)})

                    snippet = clean_content[:4000] # Bounded snippet
                    item_bytes = len(snippet.encode("utf-8"))
                    
                    if current_bytes + item_bytes <= max_context_bytes:
                        relevant_files.append(RelevantSourceContext(
                            file_path=sf.file_path,
                            file_type=sf.file_type or "apex_class",
                            symbols=symbols,
                            line_ranges=line_ranges,
                            snippet=snippet,
                            is_verified=True,
                            size_bytes=item_bytes
                        ))
                        current_bytes += item_bytes
        except Exception as sc_err:
            logger.debug(f"[ContextBuilder] Code investigation retrieval note: {sc_err}")

        # Compute total context bytes
        total_bytes = current_bytes + len(clean_desc.encode("utf-8")) + len(clean_summary.encode("utf-8"))

        return EngineeringPlanningContext(
            ticket_id=clean_key,
            tenant_id=tenant_id,
            jira_project_key=project_key,
            ticket_summary=clean_summary,
            ticket_description=clean_desc,
            ticket_type=raw_type,
            acceptance_criteria=self._extract_acceptance_criteria(clean_desc, clean_key),
            repository_id=repo_id,
            repository_name=repo_name,
            source_branch=source_branch,
            source_commit_sha=source_commit_sha,
            workspace_id=workspace_id,
            diagnosis_category=diag_category,
            primary_hypothesis=primary_hyp,
            diagnosis_confidence=confidence,
            confidence_explanation=conf_explanation,
            supporting_evidence=supporting_ev,
            contradicting_evidence=contradicting_ev,
            missing_evidence=missing_ev,
            known_limitations=known_limits,
            relevant_files=relevant_files,
            static_hazards=[],
            runtime_observations=runtime_observations,
            governor_limit_observations=gov_limits,
            remediation_guidance=remediation_guidance,
            untrusted_input_warnings=list(set(all_warnings)),
            is_stale=False,
            context_size_bytes=total_bytes
        )


engineering_planning_context_builder = EngineeringPlanningContextBuilder()
