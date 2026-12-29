"""
Effort Benchmark 2.0 Models & Provenance Schemas
Defines strongly typed data structures for:
- Measurement data provenance (ACTUAL_TELEMETRY, HUMAN_REPORTED, HISTORICAL_DATASET, ESTIMATED, SIMULATED, UNKNOWN)
- Execution outcome categories (AUTONOMOUS_SUCCESS, ASSISTED_SUCCESS, ATTEMPTED_FAILED, NOT_SUPPORTED, APPROVAL_REQUIRED, NOT_EVALUATED)
- AI Capability Assessment categories (C1: FULLY_AUTOMATABLE, C2: AI_ASSISTED, C3: HUMAN_DEPENDENT, C4: UNKNOWN)
- Configurable capability scoring weights
- Automation opportunity prioritization
"""

from enum import Enum
from typing import Dict, List, Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field

from app.core.tenant_context import current_tenant


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MeasurementSource(str, Enum):
    ACTUAL_TELEMETRY = "ACTUAL_TELEMETRY"
    HUMAN_REPORTED = "HUMAN_REPORTED"
    HISTORICAL_DATASET = "HISTORICAL_DATASET"
    ESTIMATED = "ESTIMATED"
    SIMULATED = "SIMULATED"
    UNKNOWN = "UNKNOWN"


class OutcomeCategory(str, Enum):
    AUTONOMOUS_SUCCESS = "AUTONOMOUS_SUCCESS"
    ASSISTED_SUCCESS = "ASSISTED_SUCCESS"
    ATTEMPTED_FAILED = "ATTEMPTED_FAILED"
    NOT_SUPPORTED = "NOT_SUPPORTED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    NOT_EVALUATED = "NOT_EVALUATED"


class CapabilityCategory(str, Enum):
    FULLY_AUTOMATABLE = "FULLY_AUTOMATABLE"  # C1
    AI_ASSISTED = "AI_ASSISTED"              # C2
    HUMAN_DEPENDENT = "HUMAN_DEPENDENT"      # C3
    UNKNOWN = "UNKNOWN"                      # C4


class OpportunityPriority(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NOT_YET_ASSESSABLE = "NOT_YET_ASSESSABLE"


class CapabilityAssessmentWeights(BaseModel):
    """Centralized, configurable weights for the 100-point Capability Assessment Engine."""
    intent_recognition: int = Field(default=15, ge=0, le=100)
    specialist_agent_availability: int = Field(default=15, ge=0, le=100)
    tool_api_availability: int = Field(default=20, ge=0, le=100)
    sop_playbook_coverage: int = Field(default=15, ge=0, le=100)
    execution_capability: int = Field(default=20, ge=0, le=100)
    verification_capability: int = Field(default=15, ge=0, le=100)

    @property
    def total_weight(self) -> int:
        return (
            self.intent_recognition
            + self.specialist_agent_availability
            + self.tool_api_availability
            + self.sop_playbook_coverage
            + self.execution_capability
            + self.verification_capability
        )


DEFAULT_CAPABILITY_WEIGHTS = CapabilityAssessmentWeights()


class CapabilityFactorScore(BaseModel):
    factor: str
    weight: int
    awarded: float
    passed: bool
    reason: str


class CapabilityAssessment(BaseModel):
    ticket_id: str
    capability_category: CapabilityCategory
    capability_score: float = Field(ge=0.0, le=100.0)
    confidence: float = Field(ge=0.0, le=1.0)
    assessment_explanation: str
    recognized_intent: str
    cluster_id: int
    cluster_name: str
    subtype: str
    governance_tier: str
    specialist_agent: Optional[str] = None
    available_tools: List[str] = Field(default_factory=list)
    available_playbook: Optional[str] = None
    missing_capabilities: List[str] = Field(default_factory=list)
    required_human_involvement: str = ""
    security_restrictions: List[str] = Field(default_factory=list)
    execution_prerequisites: List[str] = Field(default_factory=list)
    factor_breakdown: List[CapabilityFactorScore] = Field(default_factory=list)
    assessment_timestamp: str = Field(default_factory=utc_now_iso)
    evaluator_version: str = "2.0.0"


class BenchmarkExecution(BaseModel):
    ticket_id: str
    agent_run_id: Optional[str] = None
    outcome_category: OutcomeCategory = OutcomeCategory.NOT_EVALUATED
    execution_time_seconds: Optional[float] = None
    active_agent_time_seconds: Optional[float] = None
    tool_time_seconds: Optional[float] = None
    llm_time_seconds: Optional[float] = None
    human_intervention_minutes: Optional[float] = None
    baseline_human_minutes: Optional[float] = None
    baseline_data_type: str = "unavailable"  # "human_active_effort" | "human_resolution_duration" | "unavailable"
    residual_human_minutes: Optional[float] = None
    effort_displaced_minutes: Optional[float] = None  # Can be negative if AI increased work
    effort_reduction_pct: Optional[float] = None
    verified_status: bool = False
    measurement_source: MeasurementSource = MeasurementSource.UNKNOWN
    measurement_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    token_cost_usd: Optional[float] = None
    steps_count: Optional[int] = None
    specialist_agent: Optional[str] = None
    evidence_summary: str = "No verified agent execution evidence."


class AutomationOpportunity(BaseModel):
    opportunity_id: str
    cluster_name: str
    subtype: str
    specialist_agent: str
    capability_gap: str
    opportunity_category: str
    historical_ticket_volume: int
    assisted_ticket_volume: int = 0
    unsupported_ticket_volume: int = 0
    human_effort_baseline_hours: Optional[float] = None
    potential_saving_hours: Optional[float] = None
    potential_saving_label: str = "Insufficient data to estimate"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    implementation_complexity: str = "MEDIUM"  # LOW | MEDIUM | HIGH
    risk: str = "MEDIUM"                       # LOW | MEDIUM | HIGH
    priority: OpportunityPriority = OpportunityPriority.NOT_YET_ASSESSABLE
    priority_explanation: str = ""
    recommended_capability_improvement: str = ""
    is_projected_estimate: bool = True
    provenance: MeasurementSource = MeasurementSource.ESTIMATED


# =====================================================================
# Predictive Benchmark Engine Schemas (Effort Benchmark 2.0 Extension)
# =====================================================================

class PredictionTarget(str, Enum):
    HUMAN_ACTIVE_EFFORT = "predicted_human_active_effort_minutes"
    AGENT_EXECUTION_TIME = "predicted_agent_execution_minutes"


class PredictionStatus(str, Enum):
    PREDICTED = "PREDICTED"
    ACTUAL_AVAILABLE = "ACTUAL_AVAILABLE"
    ESTIMATION_ONLY = "ESTIMATION_ONLY"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    NOT_SUPPORTED = "NOT_SUPPORTED"
    INVALID_TARGET = "INVALID_TARGET"
    PREDICTION_FAILED = "PREDICTION_FAILED"


class AgentExecutionPredictability(str, Enum):
    EXECUTION_SUPPORTED = "EXECUTION_SUPPORTED"
    EXECUTION_PREDICTABLE_LOW_EVIDENCE = "EXECUTION_PREDICTABLE_LOW_EVIDENCE"
    APPROVAL_GATED = "APPROVAL_GATED"
    HUMAN_DEPENDENT = "HUMAN_DEPENDENT"
    NOT_PREDICTABLE = "NOT_PREDICTABLE"


class PredictionConfidenceLevel(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INSUFFICIENT = "INSUFFICIENT"


class TicketFeatureSnapshot(BaseModel):
    ticket_id: str
    cluster_id: int
    cluster_name: str
    subtype: str
    specialist_agent: str
    governance_tier: str
    priority: str
    complexity_level: str = "MEDIUM"  # LOW | MEDIUM | HIGH
    security_risk: str = "LOW"        # LOW | MEDIUM | HIGH
    # Scope features
    users_affected: int = 1
    records_affected: int = 1
    salesforce_objects_count: int = 1
    systems_involved_count: int = 1
    environments_count: int = 1
    # Task characteristics
    operations: List[str] = Field(default_factory=list)
    # Operational complexity flags
    requires_diagnosis: bool = False
    requires_logs: bool = False
    requires_code_investigation: bool = False
    requires_integration_investigation: bool = False
    requires_data_reconciliation: bool = False
    requires_multi_step: bool = False
    requires_approval: bool = False
    requires_external_dependencies: bool = False
    requires_rollback_planning: bool = False
    # Knowledge & SOP coverage
    playbook_available: bool = False
    golden_kb_match_count: int = 0
    # Text / quality metrics
    text_word_count: int = 0
    feature_completeness: float = Field(default=0.0, ge=0.0, le=1.0)
    data_quality_flags: List[str] = Field(default_factory=list)


class SimilarTicketEvidenceItem(BaseModel):
    ticket_id: str
    title: str
    similarity_score: float
    target_value_minutes: Optional[float] = None
    provenance: str = MeasurementSource.UNKNOWN.value
    cluster_name: Optional[str] = None
    subtype: Optional[str] = None


class PredictionEvidenceRecord(BaseModel):
    prediction_id: str
    ticket_id: str
    dataset_id: Optional[str] = None
    tenant_id: str = Field(default_factory=current_tenant)
    prediction_target: PredictionTarget
    predicted_value: Optional[float] = None
    unit: str = "minutes"
    p50_value: Optional[float] = None
    p90_value: Optional[float] = None
    lower_interval: Optional[float] = None
    upper_interval: Optional[float] = None
    interval_method: str = "unavailable_insufficient_validation_data"
    prediction_status: PredictionStatus = PredictionStatus.INSUFFICIENT_DATA
    agent_predictability: Optional[AgentExecutionPredictability] = None
    confidence: PredictionConfidenceLevel = PredictionConfidenceLevel.INSUFFICIENT
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    prediction_method: str = "none"
    model_name: str = "none"
    model_version: str = "2.0.0"
    model_training_date: Optional[str] = None
    training_sample_count: int = 0
    relevant_sample_count: int = 0
    similar_ticket_count: int = 0
    similar_ticket_references: List[SimilarTicketEvidenceItem] = Field(default_factory=list)
    similarity_evidence_score: Optional[float] = None
    feature_completeness: float = Field(default=0.0, ge=0.0, le=1.0)
    data_quality_flags: List[str] = Field(default_factory=list)
    validation_mae_minutes: Optional[float] = None
    subcomponents_minutes: Dict[str, Optional[float]] = Field(default_factory=dict)
    prediction_explanation: str = ""
    limitations: List[str] = Field(default_factory=list)
    source_provenance: MeasurementSource = MeasurementSource.ESTIMATED
    timestamp: str = Field(default_factory=utc_now_iso)


class PredictionModelMetrics(BaseModel):
    train_sample_count: int = 0
    validation_sample_count: int = 0
    test_sample_count: int = 0
    mae: Optional[float] = None
    median_ae: Optional[float] = None
    rmse: Optional[float] = None
    wape: Optional[float] = None
    r2: Optional[float] = None
    interval_coverage_pct: Optional[float] = None
    baseline_mae: Optional[float] = None
    beats_baseline: bool = False


class PredictionModelMetadata(BaseModel):
    model_id: str
    target: PredictionTarget
    model_type: str
    version: str
    training_timestamp: str = Field(default_factory=utc_now_iso)
    training_data_range: Optional[str] = None
    training_sample_count: int = 0
    feature_schema: List[str] = Field(default_factory=list)
    validation_metrics: PredictionModelMetrics = Field(default_factory=PredictionModelMetrics)
    model_status: str = "INSUFFICIENT_DATA"  # ACTIVE | FALLBACK_ONLY | INSUFFICIENT_DATA
    deployment_status: str = "NOT_DEPLOYED"   # DEPLOYED | BASELINE_ACTIVE | NOT_DEPLOYED
    notes: str = ""


class PredictionActualOutcome(BaseModel):
    outcome_id: str
    prediction_id: str
    ticket_id: str
    dataset_id: Optional[str] = None
    tenant_id: str = Field(default_factory=current_tenant)
    prediction_target: PredictionTarget
    predicted_value: Optional[float] = None
    actual_value: float
    outcome_provenance: MeasurementSource
    signed_error: Optional[float] = None     # predicted - actual
    absolute_error: Optional[float] = None   # |predicted - actual|
    percentage_error: Optional[float] = None
    within_interval: Optional[bool] = None
    model_version: str = "2.0.0"
    prediction_method: str = "unknown"
    cohort: str = "Unclassified"
    outcome_timestamp: str = Field(default_factory=utc_now_iso)
    evaluation_status: str = "EVALUATED"

