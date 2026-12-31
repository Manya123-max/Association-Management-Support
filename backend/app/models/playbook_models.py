"""
Data models and schemas for Operational Playbooks and Resolution Guidance.
"""
from typing import List, Optional, Literal, Dict, Any
from pydantic import BaseModel, Field


class ToolRequirement(BaseModel):
    name: str
    mode: Literal["read", "write"] = "read"
    risk_tier: int = 1


class SalesforcePermissions(BaseModel):
    integration_user: List[str] = Field(default_factory=list)
    requester_needs: Optional[str] = "None"


class PlaybookDefinition(BaseModel):
    playbook_id: str
    name: str
    task_category: str
    trigger_matches: List[str] = Field(default_factory=list)
    risk_tier: Literal[1, 2, 3] = 1
    default_execution_mode: str = "Autonomous"
    owner: str = "Support Operations Team"
    reviewed_at: str = "2026-10-25"
    version: str = "1.0.0"
    required_tools: List[ToolRequirement] = Field(default_factory=list)
    salesforce_permissions: SalesforcePermissions = Field(default_factory=SalesforcePermissions)
    target_objects: List[str] = Field(default_factory=list)
    approver_roles: List[str] = Field(default_factory=list)
    standard_steps: List[str] = Field(default_factory=list)


class AgentExecutionEstimate(BaseModel):
    median_seconds: float = 20.0
    sample_size: int = 0
    note: str = "Autonomous agent execution duration"


class HumanTurnaroundEstimate(BaseModel):
    median_days: Optional[float] = None
    iqr_25th_percentile_days: Optional[float] = None
    iqr_75th_percentile_days: Optional[float] = None
    sample_size: int = 0
    confidence: str = "LOW"
    metric_type: str = "Elapsed calendar days (including queue wait time)"


class TimingEstimation(BaseModel):
    agent_execution_estimate: AgentExecutionEstimate = Field(default_factory=AgentExecutionEstimate)
    human_turnaround_historical: HumanTurnaroundEstimate = Field(default_factory=HumanTurnaroundEstimate)


class SimilarTicketReference(BaseModel):
    key: str
    summary: str
    resolution: str = ""
    turnaround_days: Optional[float] = None


class ResolutionGuidanceResponse(BaseModel):
    ticket_key: str
    project_key: str
    task_category: str
    governance_tier: str = "Tier 1"
    playbook_matched: bool = False
    playbook: Optional[Dict[str, Any]] = None
    summary: str = ""
    steps: List[str] = Field(default_factory=list)
    tools_required: List[Dict[str, Any]] = Field(default_factory=list)
    permissions_required: Dict[str, Any] = Field(default_factory=dict)
    approver_roles: List[str] = Field(default_factory=list)
    timing_estimation: TimingEstimation = Field(default_factory=TimingEstimation)
    similar_tickets: List[SimilarTicketReference] = Field(default_factory=list)
    confidence_score: float = 0.85
    apex_code_context: Optional[Dict[str, Any]] = None
    apex_diagnosis: Optional[Dict[str, Any]] = None


