"""API DTO Schemas for RISE API Service."""

from typing import Any, Generic, Optional, TypeVar
from pydantic import BaseModel, Field

T = TypeVar("T")


class Meta(BaseModel):
    request_id: str = Field(..., description="Unique request tracing ID")
    timestamp: str = Field(..., description="ISO8601 timestamp")
    next_cursor: Optional[str] = Field(None, description="Cursor for pagination if applicable")


class ErrorDetail(BaseModel):
    code: str = Field(..., description="Machine readable error code")
    message: str = Field(..., description="Human readable error message")
    details: dict[str, Any] = Field(default_factory=dict, description="Additional context or validation details")


class ApiResponse(BaseModel, Generic[T]):
    data: Optional[T] = None
    meta: Meta
    error: Optional[ErrorDetail] = None


class SessionResponse(BaseModel):
    user_id: str
    roles: list[str]
    tenant_id: str


class IncidentDTO(BaseModel):
    id: str
    title: str
    description: str
    severity: str
    status: str
    # affected_service is a resolved service name; Optional because auto-created
    # incidents may not yet have a named service.
    affected_service: Optional[str] = None
    created_at: str
    # updated_at: Optional because rows created before migration 0002 won't have
    # this column populated until the migration runs. Intentional contract change
    # from the original Step 1.2 spec where it was required — see openapi.yaml.
    updated_at: Optional[str] = None
    resolution_note: Optional[str] = None


class EvidenceDTO(BaseModel):
    id: str
    type: str
    description: str
    source: str
    commit_sha: Optional[str] = None
    file_path: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    fetched_at: Optional[str] = None


class IncidentRefDTO(BaseModel):
    id: str
    title: str
    similarity: float


class ActionPlanDTO(BaseModel):
    id: str
    description: str
    steps: list[str]
    rollback_plan: Optional[str] = None
    code_fix_snippet: Optional[dict[str, Any]] = None
    fix_unavailable_reason: Optional[str] = None
    is_simulated: Optional[bool] = False


class EvidenceChainDTO(BaseModel):
    incident_id: str
    root_cause_summary: Optional[str] = None
    confidence: Optional[float] = None
    evidence_items: list[EvidenceDTO] = Field(default_factory=list)
    raw_evidence_summary: Optional[dict[str, Any]] = None
    files_fetched: list[dict[str, Any]] = Field(default_factory=list)
    slack_threads: list[dict[str, Any]] = Field(default_factory=list)
    fix_verified: bool = False
    fix_unavailable_reason: Optional[str] = None


class IncidentDetailDTO(IncidentDTO):
    timeline: list[dict[str, Any]] = Field(default_factory=list)
    root_cause: Optional[dict[str, Any]] = None
    impact: Optional[dict[str, Any]] = None
    actions: list[dict[str, Any]] = Field(default_factory=list)
    approvals: list[dict[str, Any]] = Field(default_factory=list)
    decision: Optional[dict[str, Any]] = None


class IncidentCreateRequest(BaseModel):
    title: str = Field(..., max_length=200)
    description: str
    severity: str = Field(..., description="SEV1, SEV2, SEV3, or SEV4")
    affected_service: str


class IncidentUpdateRequest(BaseModel):
    status: str
    resolution_note: str


class CommentCreateRequest(BaseModel):
    text: str


class CommentDTO(BaseModel):
    id: str
    incident_id: str
    text: str
    created_at: str
    author: str


class ReinvestigateResponse(BaseModel):
    agent_run_id: str
    status: str


class AgentRunDTO(BaseModel):
    id: str
    incident_id: str
    status: str
    created_at: str


class AgentStepResultDTO(BaseModel):
    id: str
    agent_run_id: str
    node_name: str
    input: dict[str, Any]
    output: dict[str, Any]
    confidence: float
    duration_ms: float
    llm_trace_link: Optional[str] = None


class RootCauseDTO(BaseModel):
    cause: str
    confidence: float
    evidence: list[EvidenceDTO] = Field(default_factory=list)
    similar_incidents: list[IncidentRefDTO] = Field(default_factory=list)


class ImpactDTO(BaseModel):
    blast_radius: list[str]
    severity: str
    estimated_users_affected: int
    business_impact_notes: str
    # Deterministic composite risk score — computed by compute_risk_score(),
    # never by the LLM. 0 = not yet computed (e.g. no agent run yet).
    risk_score: int = 0


class DecisionDTO(BaseModel):
    risk_tier: str
    confidence: float
    recommended_action: ActionPlanDTO
    requires_approval: bool


class ActionApproveRequest(BaseModel):
    note: Optional[str] = None
    plan_hash: Optional[str] = None


class ActionApproveResponse(BaseModel):
    status: str
    execution_status: str
    is_simulated: Optional[bool] = False
    action_type: Optional[str] = None
    message: Optional[str] = None
    execution_log: Optional[dict] = None
    commit_sha: Optional[str] = None
    commit_url: Optional[str] = None
    commit_message: Optional[str] = None
    commit_timestamp: Optional[str] = None
    file_modified: Optional[str] = None
    branch: Optional[str] = None
    pr_url: Optional[str] = None
    pr_number: Optional[int] = None


class ActionExecuteRequest(BaseModel):
    plan_hash: Optional[str] = None
    action_plan: Optional[dict] = None


class ActionExecuteResponse(BaseModel):
    status: str
    execution_log: dict



class ActionRejectRequest(BaseModel):
    reason: str


class ActionRejectResponse(BaseModel):
    status: str


class ActionModifyRequest(BaseModel):
    modified_plan: ActionPlanDTO


class ActionModifyResponse(BaseModel):
    status: str
    new_risk_tier: str


class RemediationActionDTO(BaseModel):
    id: str
    incident_id: str
    name: str
    risk_tier: str
    status: str


class CheckItemDTO(BaseModel):
    name: str
    result: str
    value: str


class VerificationDTO(BaseModel):
    status: str
    checks: list[CheckItemDTO]


class KnowledgeEntryDTO(BaseModel):
    id: str
    title: str
    content: str
    tags: list[str]
    service: Optional[str] = None
    created_at: str


class KnowledgeCreateRequest(BaseModel):
    title: str
    content: str
    tags: list[str]
    service: Optional[str] = None


class RiskPolicyDTO(BaseModel):
    id: str
    action_pattern: str
    environment: str
    risk_tier: str
    requires_approval: bool
    max_blast_radius: int
    version: int = 1
    min_confidence: float = 0.90


class PolicyCreateRequest(BaseModel):
    action_pattern: str
    environment: str
    risk_tier: str
    requires_approval: bool
    max_blast_radius: int = Field(ge=0)
    min_confidence: float = Field(default=0.90, ge=0.70, le=1.0)


class PolicyUpdateRequest(BaseModel):
    action_pattern: Optional[str] = None
    environment: Optional[str] = None
    risk_tier: Optional[str] = None
    requires_approval: Optional[bool] = None
    max_blast_radius: Optional[int] = Field(default=None, ge=0)
    min_confidence: Optional[float] = Field(default=None, ge=0.70, le=1.0)


class IntegrationDTO(BaseModel):
    type: str
    name: str = ""
    description: str = ""
    status: str  # 'connected' | 'disconnected' | 'error'
    scopes: list[str] = Field(default_factory=list)
    connected_at: Optional[str] = None
    icon: Optional[str] = None


class IntegrationConnectResponse(BaseModel):
    redirect_url: Optional[str] = None
    success: bool = False
    message: str = ""


class MttrReportDTO(BaseModel):
    avg_mttr_minutes: Optional[float] = None
    overall_avg_minutes: Optional[float] = None
    reduction_pct: Optional[float] = None
    trend: list[dict[str, Any]] = Field(default_factory=list)
    data_points: list[dict[str, Any]] = Field(default_factory=list)
    # False when the range holds no resolved incidents to measure. Consumers
    # must render an empty/insufficient state instead of inventing a number.
    has_data: Optional[bool] = None


class AutonomyReportDTO(BaseModel):
    auto_resolved_pct: Optional[float] = None
    human_approved_pct: Optional[float] = None
    rejected_pct: Optional[float] = None
    human_rejected_pct: Optional[float] = None
    total_incidents: Optional[int] = None
    by_severity: Optional[dict[str, int]] = None
    # False when no incidents/decisions exist for the range.
    has_data: Optional[bool] = None


class WebhookIngestResponse(BaseModel):
    received: bool
    incident_id: Optional[str] = None
    deduplicated: bool = False
    queued_dlq: bool = False


# Kept for backward compat with existing test_api_endpoints.py assertions.
WebhookResponse = WebhookIngestResponse


class AuditEventDTO(BaseModel):
    id: str
    incident_id: Optional[str] = None
    actor: str
    action: str
    timestamp: str
    # before_state / after_state expose the full audit payload stored in DB.
    # before_state is None for creation events; after_state is None for deletions.
    before_state: Optional[dict[str, Any]] = None
    after_state: Optional[dict[str, Any]] = None
    details: dict[str, Any] = Field(default_factory=dict)
