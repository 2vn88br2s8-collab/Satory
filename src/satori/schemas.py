"""Pydantic schemas for user-directed modules.

Used by scenarios, planning, research, monitoring and AI chat routers to
provide request validation and OpenAPI documentation.
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


class ScenarioBase(BaseModel):
    question: str = Field(..., min_length=1, description="User question to explore")
    scope: dict[str, Any] = Field(default_factory=dict, description="Scope constraints")
    horizon_start: date | None = Field(default=None)
    horizon_end: date | None = Field(default=None)
    baseline_as_of: datetime | None = Field(default=None)
    model_methodology_version: str = Field(default="heuristic-v1")


class ScenarioCreate(ScenarioBase):
    pass


class ScenarioResponse(ScenarioBase):
    model_config = ConfigDict(from_attributes=True)

    scenario_id: UUID
    workspace_id: UUID
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    requested_by: UUID
    requested_by_name: str | None = None


class ScenarioAssumptionCreate(BaseModel):
    parameter_key: str = Field(..., min_length=1)
    parameter_value: str
    assumption_type: str = Field(default="user_judgment")
    source_claim_id: UUID | None = None
    description: str | None = None


class ScenarioAssumptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scenario_run_id: UUID
    parameter_key: str
    parameter_value: str
    assumption_type: str
    source_claim_id: UUID | None = None
    user_supplied: bool
    description: str | None = None


class ScenarioOutputCreate(BaseModel):
    scenario_key: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    narrative: str = Field(..., min_length=1)
    probability: float | None = Field(default=None, ge=0.0, le=1.0)
    probability_method: str | None = None
    uncertainty: dict[str, Any] = Field(default_factory=dict)
    risk_summary: str | None = None


class ScenarioOutputResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scenario_run_id: UUID
    scenario_key: str
    title: str
    narrative: str
    probability: float | None = None
    probability_method: str | None = None
    uncertainty: dict[str, Any]
    risk_summary: str | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


class PlanningRunBase(BaseModel):
    title: str = Field(..., min_length=1)
    objective: str = Field(..., min_length=1)
    scope: dict[str, Any] = Field(default_factory=dict)
    time_horizon: dict[str, Any] = Field(default_factory=dict)
    constraints: list[str] = Field(default_factory=list)


class PlanningRunCreate(PlanningRunBase):
    pass


class PlanningRunResponse(PlanningRunBase):
    model_config = ConfigDict(from_attributes=True)

    planning_id: UUID
    workspace_id: UUID
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    requested_by: UUID
    requested_by_name: str | None = None


class PlanningOptionCreate(BaseModel):
    option_key: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    description: str | None = None
    expected_outcome: str | None = None
    assumptions: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)


class PlanningOptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    planning_run_id: UUID
    option_key: str
    title: str
    description: str | None = None
    expected_outcome: str | None = None
    assumptions: dict[str, Any]
    evidence_refs: list[str]
    created_at: datetime


class PlanningEvaluationCreate(BaseModel):
    criterion: str = Field(..., min_length=1)
    score: float = Field(..., ge=0.0, le=1.0)
    rationale: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class PlanningEvaluationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    option_id: UUID
    criterion: str
    score: float
    rationale: str | None = None
    evidence: dict[str, Any]
    created_at: datetime


# ---------------------------------------------------------------------------
# Research
# ---------------------------------------------------------------------------


class ResearchRunBase(BaseModel):
    title: str = Field(..., min_length=1)
    objective: str = Field(..., min_length=1)
    scope: dict[str, Any] = Field(default_factory=dict)


class ResearchRunCreate(ResearchRunBase):
    pass


class ResearchRunResponse(ResearchRunBase):
    model_config = ConfigDict(from_attributes=True)

    research_id: UUID
    workspace_id: UUID
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    created_by: UUID
    created_by_name: str | None = None


class ResearchStepCreate(BaseModel):
    step_key: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    description: str | None = None


class ResearchStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    research_run_id: UUID
    step_key: str
    title: str
    description: str | None = None
    status: str
    result_summary: str | None = None
    created_at: datetime


class ResearchEvidenceCreate(BaseModel):
    evidence_key: str = Field(..., min_length=1)
    source_url: str = Field(..., min_length=1)
    source_claim_id: UUID | None = None
    content_hash: str = Field(..., min_length=1, description="Hash for integrity verification")
    retrieval_method: str | None = None
    summary: str | None = None
    fetched_at: datetime | None = None


class ResearchEvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    research_run_id: UUID
    evidence_key: str
    source_url: str
    source_claim_id: UUID | None = None
    content_hash: str
    retrieval_method: str | None = None
    summary: str | None = None
    fetched_at: datetime | None = None
    created_at: datetime


class ResearchReportCreate(BaseModel):
    report_key: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    summary: str | None = None


class ResearchReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    research_run_id: UUID
    report_key: str
    title: str
    summary: str | None = None
    created_at: datetime


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------


class MonitoringRuleCreate(BaseModel):
    name: str = Field(..., min_length=1)
    description: str | None = None
    query_kind: str = Field(..., min_length=1)
    query_spec: dict[str, Any]
    schedule_cron: str | None = None


class MonitoringRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rule_id: UUID
    workspace_id: UUID
    name: str
    description: str | None = None
    query_kind: str
    query_spec: dict[str, Any]
    schedule_cron: str | None = None
    enabled: bool
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    created_at: datetime
    created_by: UUID
    created_by_name: str | None = None


class AlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    alert_id: UUID
    rule_id: UUID
    rule_name: str
    severity: str
    status: str
    detected_at: datetime
    resolved_at: datetime | None = None
    resolved_by: UUID | None = None
    summary: str | None = None
    evidence_refs: list[str] | None = None


class AlertResolve(BaseModel):
    resolution_note: str | None = None


# ---------------------------------------------------------------------------
# AI Chat
# ---------------------------------------------------------------------------


class AIChatMessage(BaseModel):
    role: str = Field(..., min_length=1)
    content: str = Field(..., min_length=1)


class AIChatRequest(BaseModel):
    provider_id: str = Field(..., min_length=1)
    messages: list[AIChatMessage] = Field(..., min_length=1)


class AIChatResponse(BaseModel):
    role: str = "assistant"
    content: str
    provider_id: str
    model: str | None = None
    usage: dict[str, Any] | None = None
