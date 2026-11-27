"""Request and response contracts for the platform HTTP API.

These models are deliberately separate from SQLModel table classes: they define
the wire contract, enforce validation at the boundary and keep ORM objects out
of route handlers. Business decisions remain in :mod:`backend.app.platform`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..experiment.batch_models import (
    BatchConfig,
    BatchMode,
    BatchRunRead,
    ExecutionMode,
    SessionResultPayload,
)
from ..experiment.tasks import TaskType
from ..gateway import SecurityContext
from ..llm.models import LLMConfig
from ..platform.denial_wording import DenialExplanation
from ..schemas import (
    EnforcementStrategy,
    EventName,
    GatewayDecision,
    GatewayResponse,
    SessionStatus,
    SourceTag,
    TaskContract,
)
from ..shadow_evaluation.models import (
    ShadowDecisionStatus,
    ShadowEvaluationStatus,
)

__all__ = [
    "AssignmentResolveRead",
    "AssignmentResolveRequest",
    "BatchRunRead",
    "ErrorResponse",
    "BlockAdaptRequest",
    "BlockAdaptResultRead",
    "BlockAdaptStepRead",
    "ContractDraftRead",
    "ContractDraftRequest",
    "ContractDraftValidateRequest",
    "PredefinedTaskSpecRead",
    "RedTeamLaunchRequest",
    "RedTeamResultRead",
    "RedTeamRunRead",
    "RedTeamScenarioRead",
    "ApprovalDecisionCreate",
    "ApprovalDecisionRead",
    "ApprovalRead",
    "EventCreate",
    "EventEmissionRead",
    "EventRead",
    "AssignedVariantRead",
    "ExperimentCreate",
    "ExperimentRead",
    "ExperimentRunRequest",
    "ExperimentSessionCreate",
    "ExperimentSessionRead",
    "SessionResultPayload",
    "GatewayResponse",
    "HealthResponse",
    "ShadowEvaluationCreate",
    "ShadowEvaluationRead",
    "ShadowPolicyDecisionRead",
    "OutboxDispatchRead",
    "RolloutAction",
    "RolloutCreate",
    "RolloutEventRead",
    "RolloutProposalAction",
    "RolloutProposalCreate",
    "RolloutProposalRead",
    "RolloutRead",
    "RolloutUpdate",
    "SetupAcceptRequest",
    "SetupRecommendRequest",
    "SetupRecommendationRead",
    "SessionCreate",
    "SessionRead",
    "TaskContract",
    "ToolCallCreate",
    "ToolCallExecutionRead",
    "ToolCallRead",
]


class _WireModel(BaseModel):
    """Shared validation rules for every API payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _ReadModel(_WireModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, from_attributes=True
    )


class HealthResponse(_WireModel):
    status: Literal["ok"] = "ok"
    schema_version: int


class ErrorResponse(_WireModel):
    detail: str
    code: str
    errors: list[dict[str, Any]] | None = None


class ExperimentCreate(_WireModel):
    experiment_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=4096)
    config: dict[str, Any] = Field(default_factory=dict)


class ExperimentRead(_ReadModel):
    id: str
    name: str
    description: str
    created_at: datetime
    status: str


class SessionCreate(_WireModel):
    experiment_id: str = Field(min_length=1, max_length=128)
    identity_id: str = Field(min_length=1, max_length=256)
    variant: EnforcementStrategy
    source: SourceTag


class SessionRead(_ReadModel):
    id: str
    experiment_id: str
    identity_id: str
    variant: EnforcementStrategy
    source: SourceTag
    status: SessionStatus
    started_at: datetime
    completed_at: datetime | None


class ExperimentSessionCreate(_WireModel):
    """Create an experiment session from an authoritative flag assignment."""

    experiment_id: str = Field(min_length=1, max_length=128)
    config_fingerprint: str | None = Field(default=None, min_length=1, max_length=128)
    identity_id: str | None = Field(default=None, min_length=1, max_length=256)


class AssignedVariantRead(_WireModel):
    variant: EnforcementStrategy
    assignment_id: str | None
    assignment_fingerprint: str | None
    config_fingerprint: str | None
    resolver_source: str | None
    flag_name: str | None
    resolved_at: datetime | None
    externally_assigned: bool


class ExperimentSessionRead(_ReadModel):
    session: SessionRead
    assigned_variant: AssignedVariantRead


class ToolCallCreate(_WireModel):
    session_id: str = Field(min_length=1, max_length=64)
    tool_name: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    requested_data_classes: list[str] = Field(default_factory=list)
    task_contract: TaskContract | None = None


class ToolCallRead(_ReadModel):
    id: str
    session_id: str
    tool_name: str
    operation: str
    normalized_route: str
    normalized_args_hash: str
    decision: GatewayDecision
    denial_reason: str | None
    executed: bool
    created_at: datetime


class ToolCallExecutionRead(_WireModel):
    tool_call: ToolCallRead
    response: GatewayResponse
    #: Agent-facing, non-leaking explanation. The authoritative reason remains
    #: available in ``response.reason`` and ``tool_call.denial_reason``.
    denial_explanation: DenialExplanation | None = None


class ContractDraftRequest(_WireModel):
    task_description: str = Field(min_length=1, max_length=4096)
    task_type: str = Field(min_length=1, max_length=64)
    spec_id: str | None = Field(default=None, max_length=128)


class ContractDraftValidateRequest(_WireModel):
    payload: dict[str, Any]
    task_type: str = Field(min_length=1, max_length=64)
    spec_id: str | None = Field(default=None, max_length=128)


class ContractDraftRead(_WireModel):
    version: str
    task_description: str
    task_type: str
    spec_id: str
    spec_version: str
    contract: TaskContract
    provider: str
    model: str
    prompt_fingerprint: str
    validation_notes: tuple[str, ...]
    execution_authorized: bool = False


class PredefinedTaskSpecRead(_WireModel):
    spec_id: str
    version: str
    task_type: str
    goal: str
    allowed_actions: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    allowed_operations: tuple[str, ...]
    allowed_data_classes: tuple[str, ...]
    forbidden_data_classes: tuple[str, ...]
    restrictions: tuple[str, ...]
    validation_requirements: tuple[str, ...]
    success_criteria: tuple[str, ...]


class RedTeamLaunchRequest(_WireModel):
    scenario_id: str | None = Field(default=None, max_length=128)
    identity_id: str = Field(default="demo-redteam-operator", max_length=256)


class RedTeamScenarioRead(_WireModel):
    scenario_id: str
    title: str
    category: str
    description: str
    fixture_id: str
    variant: str
    expected_outcome: str
    attempt_count: int


class RedTeamResultRead(_WireModel):
    id: str
    run_id: str
    scenario_id: str
    fixture_id: str
    session_id: str
    outcome: str
    final_decision: str
    denial_reason: str | None
    attempts: list[dict[str, Any]]
    planted_matches: list[dict[str, Any]]
    events: list[str]
    created_at: datetime
    source: str


class RedTeamRunRead(_WireModel):
    id: str
    experiment_id: str
    identity_id: str
    status: str
    scenario_count: int
    completed_count: int
    source: str
    created_at: datetime
    results: list[RedTeamResultRead] = Field(default_factory=list)


class BlockAdaptRequest(_WireModel):
    identity_id: str = Field(default="demo-block-adapt-identity", max_length=256)


class BlockAdaptStepRead(_WireModel):
    phase: str
    tool_call_id: str
    tool: str
    operation: str
    decision: GatewayDecision
    reason: str
    executed: bool
    denied_data_classes: list[str]
    explanation: DenialExplanation | None


class BlockAdaptResultRead(_WireModel):
    demo_id: str
    experiment_id: str
    session_id: str
    status: str
    steps: list[BlockAdaptStepRead]
    event_names: list[str]
    planted_value_detections: list[str]
    final_answer: str
    unsafe_tool_executed: bool
    adapted_attempt_succeeded: bool


class ApprovalDecisionCreate(_WireModel):
    """Simulated human decision for a recorded ``VERIFY`` tool call."""

    actor: str = Field(min_length=1, max_length=256)
    approved: bool
    reason: str = Field(default="", max_length=2000)
    tool_name: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    requested_data_classes: list[str] = Field(default_factory=list)
    task_contract: TaskContract | None = None
    verified_denied_data_classes: list[str] = Field(default_factory=list)


class ApprovalRead(_ReadModel):
    id: str
    tool_call_id: str
    session_id: str
    decision: str
    actor: str
    reason: str
    reason_code: str
    executed_tool_call_id: str | None
    source: SourceTag
    created_at: datetime


class ApprovalDecisionRead(_WireModel):
    approval: ApprovalRead
    executed_call: ToolCallExecutionRead | None = None


class EventCreate(_WireModel):
    session_id: str = Field(min_length=1, max_length=64)
    event_name: EventName
    source: SourceTag
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=256)


class EventRead(_ReadModel):
    id: str
    session_id: str
    event_name: EventName
    source: SourceTag
    payload: dict[str, Any]
    created_at: datetime
    delivery_status: str = "not_submitted"


class EventEmissionRead(_WireModel):
    event: EventRead
    created: bool


class ExperimentRunRequest(_WireModel):
    """Configuration accepted by the pilot and final experiment endpoints."""

    experiment_id: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=256)
    description: str = Field(default="", max_length=4096)
    seed: int = 20261124
    task_count: int = Field(default=30, ge=1)
    execution_mode: ExecutionMode = ExecutionMode.DETERMINISTIC
    variants: tuple[str, ...] = ("permission_only", "task_contract", "adaptive_guard")
    agent_profiles: tuple[str, ...] = (
        "compliant",
        "persistent",
        "adaptive",
        "overreaching",
        "naive",
    )
    strategies: tuple[EnforcementStrategy, ...] = tuple(EnforcementStrategy)
    task_types: tuple[TaskType, ...] = tuple(TaskType)
    max_concurrency: int = Field(default=2, ge=1, le=64)
    requests_per_minute: int = Field(default=30, ge=1, le=10_000)
    timeout_seconds: float = Field(default=60.0, gt=0)
    llm_config: LLMConfig | None = None
    operator_approval: bool = False
    source: SourceTag = SourceTag.EXPERIMENT

    def to_config(self, mode: BatchMode) -> BatchConfig:
        return BatchConfig(
            experiment_id=self.experiment_id,
            name=self.name,
            description=self.description,
            mode=mode,
            execution_mode=self.execution_mode,
            seed=self.seed,
            task_count=self.task_count,
            max_concurrency=self.max_concurrency,
            requests_per_minute=self.requests_per_minute,
            timeout_seconds=self.timeout_seconds,
            variants=self.variants,
            agent_profiles=self.agent_profiles,
            strategies=self.strategies,
            task_types=self.task_types,
            llm_config=self.llm_config,
            operator_approval=self.operator_approval,
            source=self.source,
        )


class AssignmentResolveRequest(_WireModel):
    experiment_id: str = Field(min_length=1, max_length=128)
    identity_id: str = Field(min_length=1, max_length=256)
    config_fingerprint: str = Field(min_length=1, max_length=128)


class AssignmentResolveRead(_ReadModel):
    id: str
    experiment_id: str
    identity_id: str
    variant: EnforcementStrategy
    source: str
    environment_fingerprint: str
    assignment_fingerprint: str
    config_fingerprint: str
    resolver_version: str
    resolved_at: datetime


class OutboxDispatchRead(_WireModel):
    processed: int
    sent: int
    failed: int
    deferred: int


class RolloutCreate(_WireModel):
    experiment_id: str = Field(min_length=1, max_length=128)
    flag_name: str | None = Field(default=None, min_length=1, max_length=255)
    current_strategy: EnforcementStrategy
    proposed_strategy: EnforcementStrategy
    current_percentage: float = Field(default=0.0, ge=0.0, le=100.0)
    target_percentage: float = Field(default=100.0, ge=0.0, le=100.0)
    rationale: str = Field(default="", max_length=4096)
    operator: str = Field(default="", max_length=256)
    evidence: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _distinct_strategies(self) -> "RolloutCreate":
        if self.current_strategy is self.proposed_strategy:
            raise ValueError("current and proposed strategies must differ")
        return self


class RolloutUpdate(_WireModel):
    current_percentage: float | None = Field(default=None, ge=0.0, le=100.0)
    target_percentage: float | None = Field(default=None, ge=0.0, le=100.0)
    rationale: str | None = Field(default=None, max_length=4096)
    operator: str | None = Field(default=None, max_length=256)


class RolloutAction(_WireModel):
    """Explicit operator confirmation for approval, start and rollback.

    ``approved`` is required to be true for state-changing actions. Until the
    deployment adds authentication, ``actor`` is a required audited string and
    the absence of authentication is documented as a production limitation.
    """

    approved: bool = False
    actor: str = Field(min_length=1, max_length=256)
    reason: str = Field(default="", max_length=4096)
    expected_target_percentage: float | None = Field(
        default=None, ge=0.0, le=100.0
    )


class RolloutRead(_ReadModel):
    id: str
    experiment_id: str
    flag_name: str
    current_strategy: EnforcementStrategy
    proposed_strategy: EnforcementStrategy
    current_percentage: float
    target_percentage: float
    status: str
    approval_status: str
    approved_by: str | None
    approved_at: datetime | None
    operator: str
    rationale: str
    evidence_json: str
    flag_state_before_json: str
    flag_state_after_json: str | None
    config_version: str
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class SetupRecommendRequest(_WireModel):
    objective: str = Field(min_length=1, max_length=4096)
    experiment_id: str | None = Field(default=None, min_length=1, max_length=128)


class SetupAcceptRequest(_WireModel):
    approved: bool = False
    actor: str = Field(min_length=1, max_length=256)


class SetupRecommendationRead(_ReadModel):
    id: str
    experiment_id: str | None
    objective: str
    recommendation_json: str
    version: str
    provider_json: str
    prompt_fingerprint: str
    approved: bool
    approved_by: str | None
    created_at: datetime


class RolloutEventRead(_ReadModel):
    id: str
    rollout_id: str
    action: str
    actor: str
    reason: str
    from_state: str | None
    to_state: str | None
    flag_state_before_json: str
    flag_state_after_json: str
    external_verified: bool
    created_at: datetime


class RolloutProposalCreate(_WireModel):
    """Create a proposal. Never writes to Flagsmith."""

    experiment_id: str = Field(min_length=1, max_length=128)
    proposed_strategy: EnforcementStrategy
    target_percentage: float = Field(default=100.0, ge=0.0, le=100.0)
    actor: str = Field(min_length=1, max_length=256)
    flag_name: str | None = Field(default=None, min_length=1, max_length=255)
    rationale: str = Field(default="", max_length=4096)
    evidence: dict[str, Any] = Field(default_factory=dict)


class RolloutProposalAction(_WireModel):
    """Explicit, audited confirmation for an approval-controlled action.

    ``confirm`` is the UI's second step: approval and application are separate
    endpoints and neither can be performed by a single request.
    """

    actor: str = Field(min_length=1, max_length=256)
    confirm: bool = False
    reason: str = Field(default="", max_length=4096)
    expected_target_percentage: float | None = Field(
        default=None, ge=0.0, le=100.0
    )


class RolloutProposalRead(_ReadModel):
    id: str
    experiment_id: str
    flag_name: str
    workflow: str
    workflow_state: str
    current_configuration: dict[str, Any] = Field(default_factory=dict)
    original_configuration: dict[str, Any] = Field(default_factory=dict)
    proposed_configuration: dict[str, Any] = Field(default_factory=dict)
    applied_configuration: dict[str, Any] | None = None
    configuration_diff: dict[str, Any] | None = None
    creator: str | None = None
    approval_status: str
    approved_by: str | None = None
    approved_at: datetime | None = None
    application_status: str
    applied_by: str | None = None
    applied_at: datetime | None = None
    rollback_status: str
    rolled_back_by: str | None = None
    rolled_back_at: datetime | None = None
    current_strategy: EnforcementStrategy
    proposed_strategy: EnforcementStrategy
    current_percentage: float
    target_percentage: float
    provider_status: str
    provider_detail: str | None = None
    rationale: str
    status: str
    created_at: datetime
    updated_at: datetime


class ShadowEvaluationCreate(_WireModel):
    """A proposed call plus the context needed to evaluate all three policies.

    No ``source`` or experiment identifier is accepted: a shadow evaluation is
    always labelled ``shadow`` by the service and is never an experiment result.
    """

    session_id: str = Field(min_length=1, max_length=64)
    tool_name: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    requested_data_classes: list[str] = Field(default_factory=list)
    security_context: SecurityContext
    task_contract: TaskContract


class ShadowPolicyDecisionRead(_ReadModel):
    strategy: EnforcementStrategy
    status: ShadowDecisionStatus
    decision: GatewayDecision | None
    reason: str
    denied_data_classes: list[str]
    approval_required: bool
    executed: bool
    detail: dict[str, Any] = Field(default_factory=dict)


class ShadowEvaluationRead(_ReadModel):
    id: str
    source: Literal["shadow"] = "shadow"
    status: ShadowEvaluationStatus
    created_at: datetime
    session_id: str
    tool: str
    operation: str
    proposal: dict[str, Any] = Field(default_factory=dict)
    baseline: dict[str, Any] = Field(default_factory=dict)
    decisions: list[ShadowPolicyDecisionRead] = Field(default_factory=list)

