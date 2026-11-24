"""
Salesforce Runtime Intelligence Models
Phase 3: Typed Pydantic models for read-only Salesforce debug logs, runtime events,
governor limit telemetry, runtime exceptions, and correlation containers.
"""

from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field


class SalesforceDebugLogMetadata(BaseModel):
    """
    Metadata describing an individual Salesforce ApexLog entity.
    Retrieved via read-only Tooling API or SOQL query.
    """
    id: str = Field(description="Salesforce ApexLog 18-character ID")
    application: Optional[str] = Field(default=None, description="Initiating application e.g. Browser, API")
    duration_ms: Optional[int] = Field(default=None, description="Execution duration in milliseconds")
    location: Optional[str] = Field(default=None, description="Location/package scope, e.g. System, Monitoring")
    log_length: Optional[int] = Field(default=None, description="Log size in bytes")
    log_user_name: Optional[str] = Field(default=None, description="Salesforce User display name")
    operation: Optional[str] = Field(default=None, description="Initiating Apex class, trigger, or webservice")
    request: Optional[str] = Field(default=None, description="Request type, e.g. API, Visualforce, Queueable")
    start_time: Optional[str] = Field(default=None, description="ISO-8601 UTC timestamp of transaction start")
    status: Optional[str] = Field(default=None, description="Status string, e.g. Success, Internal Error")
    is_mock: bool = Field(default=False, description="True if synthetic mock data")
    mock_disclaimer: Optional[str] = Field(default=None, description="Disclaimer when is_mock is True")


class SalesforceRuntimeException(BaseModel):
    """
    Runtime exception captured deterministically from an EXCEPTION_THROWN or FATAL_ERROR event.
    """
    exception_type: str = Field(description="Apex exception class, e.g. System.NullPointerException, System.LimitException")
    message: str = Field(description="Exception error message text (redacted of secrets/PII)")
    class_name: Optional[str] = Field(default=None, description="Apex class where exception was raised")
    method_name: Optional[str] = Field(default=None, description="Apex method where exception was raised")
    line_number: Optional[int] = Field(default=None, description="1-based source line number reported in debug log")
    column_number: Optional[int] = Field(default=None, description="Source column number if available")
    stack_trace: Optional[str] = Field(default=None, description="Extracted stack trace frames")
    is_fatal: bool = Field(default=False, description="True if marked FATAL_ERROR in log")


class SalesforceGovernorLimitSnapshot(BaseModel):
    """
    Cumulative governor limit usage captured from the CUMULATIVE_LIMIT_USAGE block at transaction end.
    """
    soql_queries: int = Field(default=0, description="Number of SOQL queries issued")
    soql_queries_limit: int = Field(default=100, description="SOQL queries limit (100 synchronous / 200 async)")
    soql_query_rows: int = Field(default=0, description="Number of query rows retrieved")
    soql_query_rows_limit: int = Field(default=50000, description="SOQL query rows limit (50,000)")
    dml_statements: int = Field(default=0, description="Number of DML statements executed")
    dml_statements_limit: int = Field(default=150, description="DML statements limit (150)")
    dml_rows: int = Field(default=0, description="Number of DML records affected")
    dml_rows_limit: int = Field(default=10000, description="DML rows limit (10,000)")
    cpu_time_ms: int = Field(default=0, description="Maximum CPU time consumed in milliseconds")
    cpu_time_limit_ms: int = Field(default=10000, description="Maximum CPU time limit (10,000 ms synchronous / 60,000 ms async)")
    heap_bytes: int = Field(default=0, description="Maximum heap size consumed in bytes")
    heap_limit_bytes: int = Field(default=6000000, description="Maximum heap limit (6,000,000 bytes synchronous / 12,000,000 bytes async)")
    callouts: int = Field(default=0, description="Number of HTTP/Webservice callouts made")
    callouts_limit: int = Field(default=100, description="Callouts limit (100)")
    execution_context: str = Field(default="synchronous", description="Execution context: synchronous, asynchronous_batch, asynchronous_queueable, future, or unknown")
    context_verified: bool = Field(default=True, description="True if context was confidently determined from log headers or metadata")
    is_limit_exceeded: bool = Field(default=False, description="True if a governor limit was actually exhausted or exceeded")
    approaching_limits: List[str] = Field(default_factory=list, description="Names of limits that reached >= 80% threshold without breaching")
    has_cumulative_metrics: bool = Field(default=True, description="True if parsed from a real CUMULATIVE_LIMIT_USAGE block")


class SalesforceSOQLObservation(BaseModel):
    """
    Aggregated or notable SOQL execution observation extracted from runtime log.
    """
    query: str = Field(description="Normalized SOQL query string (parameters redacted)")
    count: int = Field(default=1, description="Number of times this exact query pattern was executed")
    line_numbers: List[int] = Field(default_factory=list, description="Source line numbers where query executed")
    rows_returned: Optional[int] = Field(default=None, description="Number of records returned by last execution")
    is_in_loop_suspect: bool = Field(default=False, description="True if query pattern executed repeatedly in transaction")


class SalesforceDMLObservation(BaseModel):
    """
    Observed DML statement executed during the transaction.
    """
    operation: str = Field(description="Insert, Update, Delete, Upsert, Undelete")
    object_name: Optional[str] = Field(default=None, description="SObject API name if resolved")
    rows: int = Field(default=1, description="Number of rows modified")
    line_number: Optional[int] = Field(default=None, description="Source line number if present")


class SalesforceCalloutObservation(BaseModel):
    """
    External HTTP or SOAP webservice callout observation.
    """
    endpoint: str = Field(description="Safe domain/endpoint URI (query parameters and tokens redacted)")
    method: Optional[str] = Field(default="GET", description="HTTP method e.g. GET, POST")
    status_code: Optional[int] = Field(default=None, description="HTTP status code")
    duration_ms: Optional[int] = Field(default=None, description="Duration in milliseconds")
    exception_message: Optional[str] = Field(default=None, description="Callout exception if callout failed")


class SalesforceRuntimeEvent(BaseModel):
    """
    Normalized runtime event item extracted from debug log sequence.
    """
    event_id: str = Field(description="Deterministic sequence identifier e.g. RTE-001")
    event_type: str = Field(description="EXCEPTION_THROWN, SOQL_EXECUTE, DML_EXECUTE, METHOD_ENTRY, LIMIT_USAGE, CALLOUT")
    timestamp_offset_nanos: Optional[int] = Field(default=None, description="Nanosecond timestamp offset within log")
    line_number: Optional[int] = Field(default=None, description="Reported line number")
    class_name: Optional[str] = Field(default=None, description="Implicated Apex class or trigger")
    method_name: Optional[str] = Field(default=None, description="Implicated method")
    details: str = Field(description="Sanitized description of runtime action")
    severity: str = Field(default="INFO", description="DEBUG, INFO, WARN, ERROR, FATAL")
    verified: bool = Field(default=False, description="True if line matches retrieved GitHub source AST")
    raw_snippet: Optional[str] = Field(default=None, description="Redacted raw log line snippet")


class SalesforceRuntimeAnalysis(BaseModel):
    """
    Complete structured output of the deterministic Salesforce Runtime Log Parser.
    """
    log_id: str = Field(description="Salesforce ApexLog ID")
    log_metadata: Optional[SalesforceDebugLogMetadata] = Field(default=None, description="ApexLog header metadata")
    status: str = Field(default="completed", description="completed, partial, truncated, failed, empty")
    exceptions: List[SalesforceRuntimeException] = Field(default_factory=list, description="Parsed runtime exceptions")
    governor_limits: Optional[SalesforceGovernorLimitSnapshot] = Field(
        default=None,
        description="Transaction cumulative governor limit usage"
    )
    soql_observations: List[SalesforceSOQLObservation] = Field(
        default_factory=list,
        description="SOQL query patterns observed and repetition metrics"
    )
    dml_observations: List[SalesforceDMLObservation] = Field(
        default_factory=list,
        description="DML operations observed"
    )
    callout_observations: List[SalesforceCalloutObservation] = Field(
        default_factory=list,
        description="Callout events"
    )
    execution_flow: List[str] = Field(
        default_factory=list,
        description="Key execution milestones (Triggers entered, Methods called, Flow runs)"
    )
    events: List[SalesforceRuntimeEvent] = Field(
        default_factory=list,
        description="Detailed chronological runtime event sequence"
    )
    total_events_parsed: int = Field(default=0, description="Total log rows evaluated")
    is_truncated: bool = Field(default=False, description="True if log exceeded byte size or event limits")
    log_completeness: str = Field(default="complete", description="complete, truncated_size, truncated_events, missing_limits")
    execution_context: str = Field(default="unknown", description="Transaction execution context (synchronous, asynchronous_batch, asynchronous_queueable, future, unknown)")
    transaction_match_confidence: str = Field(default="unknown", description="Confidence that log belongs to the ticket: verified_exact, plausible_match, ambiguous, unverified_fallback, wrong_transaction")
    transaction_match_reasons: List[str] = Field(default_factory=list, description="Detailed reasons supporting or qualifying transaction identity")
    is_mock: bool = Field(default=False, description="True if synthetic mock data")
    mock_disclaimer: Optional[str] = Field(default=None, description="Disclaimer when is_mock is True")
    parsing_limitations: List[str] = Field(default_factory=list, description="Limitations or warnings encountered")
    duration_ms: float = Field(default=0.0, description="Parser execution duration in milliseconds")


class SalesforceOrgConnectionContext(BaseModel):
    """
    Tenant-authorized Salesforce org connection context.
    Ensures zero cross-tenant access and strictly verified org association.
    """
    tenant_id: str = Field(description="AMS Tenant ID")
    jira_project_key: str = Field(description="Associated Jira project key")
    salesforce_org_id: Optional[str] = Field(default=None, description="Target Salesforce Org ID (e.g. 00D...)")
    instance_url: Optional[str] = Field(default=None, description="Authorized Salesforce instance base URL")
    is_connected: bool = Field(default=False, description="True if authenticated connection is active")
    is_sandbox: bool = True
    auth_mode: str = Field(default="oauth_client_credentials", description="Authentication flow used")
