"""
Salesforce Apex Code Intelligence Foundation - Models
Phase 1: Read-only static analysis and technical diagnostic models.
"""

from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field


class ApexRelevanceDecision(BaseModel):
    """
    Evaluates whether an incoming ticket requires repository-level Apex analysis.
    Distinguishes Salesforce Apex code defects/exceptions from standard operational tasks.
    """
    should_analyze_apex: bool = Field(
        default=False,
        description="Whether this ticket involves Salesforce Apex code defects requiring repository inspection"
    )
    confidence: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Confidence score of relevance decision"
    )
    reason: str = Field(
        default="",
        description="Human-readable reason for the relevance determination"
    )
    detected_indicators: List[str] = Field(
        default_factory=list,
        description="Detected keywords, error patterns, or stack trace signatures"
    )
    extracted_symbols: List[str] = Field(
        default_factory=list,
        description="Candidate Apex class or trigger names extracted from ticket text or stack trace"
    )
    extracted_exception: Optional[str] = Field(
        default=None,
        description="Apex exception class detected (e.g., NullPointerException, LimitException, DmlException)"
    )
    extracted_line_number: Optional[int] = Field(
        default=None,
        description="Line number extracted from stack trace if available"
    )
    extracted_method: Optional[str] = Field(
        default=None,
        description="Method name extracted from stack trace if available"
    )
    stack_frames: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Structured stack frames extracted from stack trace"
    )


class ApexSourceFile(BaseModel):
    """Represents a discovered and retrieved Apex source file from an authorized repository."""
    path: str = Field(description="Relative repository file path, e.g., force-app/main/default/classes/AccountService.cls")
    retrieval_status: str = Field(default="retrieved", description="retrieved, truncated, size_exceeded, not_found, or error")
    source_type: str = Field(default="class", description="class, trigger, meta_xml, or anonymous")
    size_bytes: int = Field(default=0, description="Size of the file in bytes")
    sha: Optional[str] = Field(default=None, description="Git blob SHA if available")
    content_preview: Optional[str] = Field(default=None, description="Sanitized preview or partial content of the file")


class ApexSymbol(BaseModel):
    """Represents an Apex symbol (class, trigger, method, property, enum, or interface)."""
    name: str = Field(description="Symbol name")
    kind: str = Field(description="class, trigger, method, property, enum, interface")
    file_path: str = Field(description="File path where symbol is declared")
    line_number: Optional[int] = Field(default=None, description="1-based line number of declaration")
    signature: Optional[str] = Field(default=None, description="Signature or declaration line")
    annotations: List[str] = Field(default_factory=list, description="e.g. ['@isTest', '@AuraEnabled', '@InvocableMethod']")
    target_sobject: Optional[str] = Field(default=None, description="Target sObject for triggers (e.g. 'Account')")
    sharing_model: Optional[str] = Field(default=None, description="'with sharing', 'without sharing', 'inherited sharing'")


class ApexDependency(BaseModel):
    """Represents a static dependency or call relationship between Apex symbols or sObjects."""
    source_symbol: str = Field(description="Originating symbol or class name")
    target_symbol: str = Field(description="Referenced symbol, class, or sObject name")
    dependency_type: str = Field(description="instantiates, calls_method, extends, implements, dml_target, soql_from")
    file_path: str = Field(description="File path where dependency occurs")
    line_number: Optional[int] = Field(default=None, description="Line number of reference")


class ApexDiagnosticFinding(BaseModel):
    """Represents a static code defect, governor limit hazard, or stack trace correlation finding."""
    finding_id: str = Field(description="Unique identifier for finding, e.g., APEX-GOV-001")
    category: str = Field(description="governor_limit, null_pointer, trigger_recursion, exception_correlation, data_leak")
    finding_type: str = Field(
        default="potential_hazard",
        description="source_observation, potential_hazard, probable_root_cause, verified_runtime_cause"
    )
    description: str = Field(description="Plain English description of the diagnostic finding")
    source_file: Optional[str] = Field(default=None, description="Source file associated with finding")
    symbol: Optional[str] = Field(default=None, description="Class or method name associated with finding")
    line_number: Optional[int] = Field(default=None, description="Line number where issue was detected")
    evidence: str = Field(default="", description="Code snippet or context demonstrating the finding")
    confidence: float = Field(default=0.7, ge=0.0, le=1.0, description="Confidence of finding")
    limitation_note: Optional[str] = Field(default=None, description="Static analysis limitation or caveat")


class ApexSourceStructure(BaseModel):
    """Structured AST-derived representation of analyzed Apex files."""
    parsing_status: str = Field(default="complete", description="complete, partial, or failed")
    symbols: List[ApexSymbol] = Field(default_factory=list)
    dependencies: List[ApexDependency] = Field(default_factory=list)
    classes_count: int = Field(default=0)
    triggers_count: int = Field(default=0)
    soql_queries_count: int = Field(default=0)
    dml_operations_count: int = Field(default=0)
    governor_limit_hazards: List[Dict[str, Any]] = Field(default_factory=list)
    null_pointer_hazards: List[Dict[str, Any]] = Field(default_factory=list)


class ApexExecutionBoundary(BaseModel):
    """
    Immutable assertion of the strict read-only execution boundary for Phase 1.
    Confirms zero destructive actions or external modifications occurred.
    """
    repository_read_only: bool = Field(
        default=True,
        description="Strictly True: All GitHub operations are read-only fetches and searches."
    )
    code_modified: bool = Field(
        default=False,
        description="Strictly False: Zero source code was modified or rewritten."
    )
    code_executed: bool = Field(
        default=False,
        description="Strictly False: Zero arbitrary code was executed or compiled in external sandbox."
    )
    salesforce_org_modified: bool = Field(
        default=False,
        description="Strictly False: Zero configuration or data was altered in the Salesforce org."
    )
    deployment_performed: bool = Field(
        default=False,
        description="Strictly False: Zero metadata deployment or changesets were triggered."
    )


class ApexCodeAnalysisResult(BaseModel):
    """
    Comprehensive result payload produced by the Salesforce Apex Code Intelligence service.
    Designed to feed into Resolution Guidance and AI Reasoner workflows.
    """
    ticket_id: str = Field(description="Jira ticket key or ID")
    relevance: ApexRelevanceDecision = Field(description="Relevance assessment and indicator breakdown")
    repository_resolved: Optional[str] = Field(default=None, description="Full repository name (e.g. org/repo)")
    branch_or_ref: Optional[str] = Field(default="main", description="Git branch or ref analyzed")
    files_inspected: List[ApexSourceFile] = Field(default_factory=list, description="Files retrieved and analyzed")
    structure: ApexSourceStructure = Field(default_factory=ApexSourceStructure, description="Parsed AST structure")
    diagnostic_findings: List[ApexDiagnosticFinding] = Field(default_factory=list, description="Diagnostic findings")
    execution_boundary: ApexExecutionBoundary = Field(default_factory=ApexExecutionBoundary, description="Execution safety boundary")
    status: str = Field(default="success", description="success, skipped, partial, or error")
    error_message: Optional[str] = Field(default=None, description="Error message if analysis failed or degraded")
    duration_ms: float = Field(default=0.0, description="Processing duration in milliseconds")


# Phase 2 Diagnosis Models re-export
from app.models.apex_diagnosis_models import (
    ApexEvidenceItem,
    ApexHypothesis,
    ApexDiagnosticStep,
    ApexManualResolutionStep,
    ApexDiagnosisResult,
)

