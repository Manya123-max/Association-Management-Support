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
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field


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
