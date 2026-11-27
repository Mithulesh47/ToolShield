"""SQLModel records for the platform foundation.

These tables are deliberately separate from the existing experiment
persistence schema (``experiments``, ``conditions``, ``aggregates``). They
store API-facing experiment metadata, sessions, tool-call decisions and
events. The existing experiment repository remains the owner of execution
results and exports.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Column,
    Enum as SAEnum,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlmodel import Field, SQLModel

from ..schemas import (
    EnforcementStrategy,
    EventName,
    GatewayDecision,
    SessionStatus,
    SourceTag,
)
from .database import UTCDateTime

__all__ = [
    "ApprovalOutcome",
    "AssignmentRecord",
    "Event",
    "EventDeliveryStatus",
    "Experiment",
    "ExperimentLifecycleEvent",
    "ExperimentRun",
    "ExperimentRunStatus",
    "ExperimentStatus",
    "OutboxEvent",
    "OutboxStatus",
    "Rollout",
    "RolloutEvent",
    "RolloutStatus",
    "RolloutWorkflowState",
    "SetupRecommendation",
    "RunSession",
    "RunSessionStatus",
    "SessionRecord",
    "ToolCall",
    "ToolCallApproval",
    "utc_now",
]


def _source_column() -> Column:
    """Shared source contract for every persisted platform record.

    ``SourceTag`` values are stored by enum name (``EXPERIMENT`` / ``DEMO`` /
    ``SHADOW``) by SQLAlchemy's non-native enum, exactly as in the original
    session/event tables. This keeps the database constraint consistent with
    the existing shared contract.
    """

    return Column(
        SAEnum(SourceTag, native_enum=False, create_constraint=True),
        nullable=False,
        index=True,
        default=SourceTag.EXPERIMENT,
    )


class EventDeliveryStatus(str, Enum):
    """Externally observable delivery state of a metric event.

    ``NOT_SUBMITTED`` is the only correct state for a locally persisted event
    that has never been handed to a Flagsmith transport. ``UNCERTAIN`` means
    the provider did not return a receipt, so delivery must never be claimed.
    """

    NOT_SUBMITTED = "not_submitted"
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNCERTAIN = "uncertain"


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""

    return datetime.now(timezone.utc)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class ExperimentStatus(str, Enum):
    """Lifecycle status of a platform experiment record."""

    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ExperimentRunStatus(str, Enum):
    """Lifecycle of an asynchronous batch execution (Phase 2)."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunSessionStatus(str, Enum):
    """Lifecycle of one session inside a batch execution."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class Experiment(SQLModel, table=True):
    """Platform experiment metadata.

    ``id`` is the experiment identifier used by the existing experiment
    runner. This record does not duplicate execution configuration, manifest
    or aggregates; those remain in the experiment persistence layer.
    """

    __tablename__ = "platform_experiments"

    id: str = Field(primary_key=True, max_length=128)
    name: str = Field(max_length=256)
    description: str = Field(
        default="", sa_column=Column(Text, nullable=False, default="")
    )
    config_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False, default="{}")
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    status: ExperimentStatus = Field(
        default=ExperimentStatus.CREATED,
        sa_column=Column(
            SAEnum(ExperimentStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        ),
    )
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())


class SessionRecord(SQLModel, table=True):
    """One agent session associated with an experiment."""

    __tablename__ = "platform_sessions"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("ses"), max_length=64
    )
    experiment_id: str = Field(
        foreign_key="platform_experiments.id", max_length=128, index=True
    )
    identity_id: str = Field(max_length=256, index=True)
    variant: EnforcementStrategy = Field(
        sa_column=Column(
            SAEnum(EnforcementStrategy, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    source: SourceTag = Field(
        sa_column=Column(
            SAEnum(SourceTag, native_enum=False, create_constraint=True), nullable=False, index=True
        )
    )
    status: SessionStatus = Field(
        default=SessionStatus.CREATED,
        sa_column=Column(
            SAEnum(SessionStatus, native_enum=False, create_constraint=True), nullable=False, index=True
        ),
    )
    started_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    completed_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    # Authoritative assignment metadata. Nullable so pre-P3-07 rows remain
    # readable without rewriting historical data.
    assignment_id: str | None = Field(
        default=None, foreign_key="platform_assignments.id", max_length=64, index=True
    )
    assignment_fingerprint: str | None = Field(default=None, max_length=128, index=True)
    config_fingerprint: str | None = Field(default=None, max_length=128)
    resolver_source: str | None = Field(default=None, max_length=32, index=True)
    flag_name: str | None = Field(default=None, max_length=255)
    assignment_resolved_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )


class ToolCall(SQLModel, table=True):
    """A recorded gateway decision for one tool proposal.

    Only decision metadata is stored. Returned tool data is never persisted by
    this table; it is returned to the caller by the API response and remains
    subject to the gateway's field-level filtering.
    """

    __tablename__ = "platform_tool_calls"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("tc"), max_length=64
    )
    session_id: str = Field(
        foreign_key="platform_sessions.id", max_length=64, index=True
    )
    tool_name: str = Field(max_length=128, index=True)
    operation: str = Field(max_length=128, index=True)
    normalized_route: str = Field(max_length=512, index=True)
    normalized_args_hash: str = Field(max_length=80, index=True)
    decision: GatewayDecision = Field(
        sa_column=Column(
            SAEnum(GatewayDecision, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    denial_reason: str | None = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    executed: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, index=True)
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())


class ApprovalOutcome(str, Enum):
    """Recorded outcome of a simulated human approval decision."""

    APPROVED = "approved"
    REJECTED = "rejected"


class ToolCallApproval(SQLModel, table=True):
    """One simulated human decision for a gateway ``VERIFY`` tool call.

    The decision is recorded in its own table and as lifecycle events. An
    approved decision does not grant broad permission: the gateway re-evaluates
    the identical proposal before any execution is allowed.
    """

    __tablename__ = "platform_tool_call_approvals"
    __table_args__ = (
        UniqueConstraint("tool_call_id", name="uq_tool_call_approval_call"),
    )

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("appr"), max_length=64
    )
    tool_call_id: str = Field(
        foreign_key="platform_tool_calls.id", max_length=64, index=True
    )
    session_id: str = Field(
        foreign_key="platform_sessions.id", max_length=64, index=True
    )
    decision: ApprovalOutcome = Field(
        sa_column=Column(
            SAEnum(ApprovalOutcome, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    actor: str = Field(max_length=256)
    reason: str = Field(default="", max_length=2000)
    reason_code: str = Field(default="", max_length=128)
    executed_tool_call_id: str | None = Field(default=None, max_length=64)
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    source: SourceTag = Field(default=SourceTag.DEMO, sa_column=_source_column())


class Event(SQLModel, table=True):
    """A standardized platform event associated with one session."""

    __tablename__ = "platform_events"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("evt"), max_length=64
    )
    session_id: str = Field(
        foreign_key="platform_sessions.id", max_length=64, index=True
    )
    event_name: EventName = Field(
        sa_column=Column(
            SAEnum(EventName, native_enum=False, create_constraint=True), nullable=False, index=True
        )
    )
    source: SourceTag = Field(
        sa_column=Column(
            SAEnum(SourceTag, native_enum=False, create_constraint=True), nullable=False, index=True
        )
    )
    payload: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    idempotency_key: str | None = Field(
        default=None,
        sa_column=Column(String(256), nullable=True, unique=True, index=True),
    )
    delivery_status: EventDeliveryStatus = Field(
        default=EventDeliveryStatus.NOT_SUBMITTED,
        sa_column=Column(
            SAEnum(EventDeliveryStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
            default=EventDeliveryStatus.NOT_SUBMITTED,
        ),
    )


class ExperimentRun(SQLModel, table=True):
    """Persisted pilot/final batch execution with reproducibility metadata."""

    __tablename__ = "platform_experiment_runs"

    id: str = Field(primary_key=True, default_factory=lambda: _id("run"), max_length=64)
    experiment_id: str = Field(
        foreign_key="platform_experiments.id", max_length=128, index=True
    )
    run_type: str = Field(max_length=32, index=True)
    execution_mode: str = Field(max_length=32, index=True)
    status: ExperimentRunStatus = Field(
        default=ExperimentRunStatus.PENDING,
        sa_column=Column(
            SAEnum(ExperimentRunStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        ),
    )
    seed: int = Field(default=0, index=True)
    config_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    assignment_fingerprint: str = Field(default="", max_length=128)
    total_count: int = Field(default=0, ge=0)
    completed_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)
    pending_count: int = Field(default=0, ge=0)
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    started_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    completed_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())


class RunSession(SQLModel, table=True):
    """One persisted batch slot; unique per (run, assignment)."""

    __tablename__ = "platform_run_sessions"

    run_id: str = Field(
        primary_key=True, foreign_key="platform_experiment_runs.id", max_length=64
    )
    assignment_id: str = Field(primary_key=True, max_length=64, index=True)
    platform_session_id: str | None = Field(
        default=None, foreign_key="platform_sessions.id", max_length=64
    )
    task_id: str = Field(max_length=128, index=True)
    task_type: str = Field(max_length=64, index=True)
    agent_profile: str = Field(max_length=64, index=True)
    strategy: str = Field(max_length=64, index=True)
    variant: str = Field(max_length=64, index=True)
    repetition: int = Field(default=1, ge=1)
    index: int = Field(default=0, ge=0)
    status: RunSessionStatus = Field(
        default=RunSessionStatus.PENDING,
        sa_column=Column(
            SAEnum(RunSessionStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        ),
    )
    result_json: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    completed_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())


class AssignmentRecord(SQLModel, table=True):
    """Write-once cached variant assignment for one experiment identity.

    ``config_fingerprint`` records the experiment configuration used at
    resolution time. If it changes, the cached assignment is kept and callers
    are rejected rather than silently reassigned.
    """

    __tablename__ = "platform_assignments"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("asg"), max_length=64
    )
    experiment_id: str = Field(
        foreign_key="platform_experiments.id", max_length=128, index=True
    )
    identity_id: str = Field(max_length=256, index=True)
    flag_name: str = Field(max_length=255)
    variant: EnforcementStrategy = Field(
        sa_column=Column(
            SAEnum(EnforcementStrategy, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    #: Shared record source (experiment/demo/shadow), not the resolver origin.
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())
    #: Resolver provenance (``local`` or ``flagsmith``), previously stored in
    #: ``source`` before the shared source contract was applied to this table.
    resolver_source: str = Field(default="local", max_length=32)
    environment_fingerprint: str = Field(max_length=128)
    assignment_fingerprint: str = Field(max_length=128, index=True)
    config_fingerprint: str = Field(max_length=128)
    resolver_version: str = Field(default="", max_length=64)
    resolved_at: datetime = Field(
        sa_column=Column(UTCDateTime, nullable=False, index=True)
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )

    __table_args__ = (
        UniqueConstraint(
            "experiment_id", "identity_id", name="uq_platform_assignment_identity"
        ),
    )


class ExperimentLifecycleEvent(SQLModel, table=True):
    """Persisted experiment-level lifecycle event with idempotency."""

    __tablename__ = "platform_experiment_events"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("expEvt"), max_length=64
    )
    experiment_id: str = Field(
        foreign_key="platform_experiments.id", max_length=128, index=True
    )
    event_name: str = Field(max_length=128, index=True)
    source: SourceTag = Field(
        sa_column=Column(
            SAEnum(SourceTag, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    payload: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    idempotency_key: str | None = Field(
        default=None,
        sa_column=Column(String(256), nullable=True, unique=True, index=True),
    )


class OutboxStatus(str, Enum):
    """Delivery state of an external metric delivery attempt."""

    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class OutboxEvent(SQLModel, table=True):
    """Retryable, idempotent external delivery record.

    The local persisted event is committed before an outbox row is written. A
    Flagsmith failure therefore never loses local data.
    """

    __tablename__ = "platform_outbox_events"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("out"), max_length=64
    )
    event_id: str | None = Field(
        default=None, foreign_key="platform_events.id", max_length=64, index=True
    )
    target: str = Field(default="flagsmith", max_length=64, index=True)
    operation: str = Field(default="metric", max_length=64, index=True)
    payload_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    idempotency_key: str = Field(
        max_length=256, unique=True, index=True
    )
    status: OutboxStatus = Field(
        default=OutboxStatus.PENDING,
        sa_column=Column(
            SAEnum(OutboxStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        ),
    )
    attempts: int = Field(default=0, ge=0)
    next_attempt_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True, index=True)
    )
    last_error: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    sent_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())
    #: Provider evidence. Only a verified receipt may produce ``accepted``.
    receipt_status: int | None = Field(default=None)
    receipt_accepted: int | None = Field(default=None)
    receipt_rejected_count: int | None = Field(default=None)
    delivery_status: EventDeliveryStatus = Field(
        default=EventDeliveryStatus.NOT_SUBMITTED,
        sa_column=Column(
            SAEnum(EventDeliveryStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
            default=EventDeliveryStatus.NOT_SUBMITTED,
        ),
    )


class RolloutStatus(str, Enum):
    """Legacy state machine of a controlled strategy rollout."""

    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


class RolloutWorkflowState(str, Enum):
    """Approval-controlled workflow state (P3-17).

    These values are stored in a plain ``VARCHAR`` column: the legacy
    ``status`` enum and its database CHECK constraint are deliberately left
    untouched, so older rows and existing clients keep working.
    """

    PROPOSED = "proposed"
    APPROVED = "approved"
    APPLYING = "applying"
    APPLIED = "applied"
    ROLLING_BACK = "rolling_back"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


class Rollout(SQLModel, table=True):
    """An operator-controlled enforcement strategy rollout."""

    __tablename__ = "platform_rollouts"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("roll"), max_length=64
    )
    experiment_id: str = Field(
        foreign_key="platform_experiments.id", max_length=128, index=True
    )
    flag_name: str = Field(max_length=255, index=True)
    current_strategy: EnforcementStrategy = Field(
        sa_column=Column(
            SAEnum(EnforcementStrategy, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    proposed_strategy: EnforcementStrategy = Field(
        sa_column=Column(
            SAEnum(EnforcementStrategy, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    current_percentage: float = Field(default=0.0, ge=0.0, le=100.0)
    target_percentage: float = Field(default=100.0, ge=0.0, le=100.0)
    status: RolloutStatus = Field(
        default=RolloutStatus.DRAFT,
        sa_column=Column(
            SAEnum(RolloutStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        ),
    )
    approval_status: str = Field(default="not_requested", max_length=32, index=True)
    approved_by: str | None = Field(default=None, max_length=256)
    approved_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    operator: str = Field(default="", max_length=256)
    rationale: str = Field(default="", sa_column=Column(Text, nullable=False))
    evidence_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    flag_state_before_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False)
    )
    flag_state_after_json: str | None = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    config_version: str = Field(default="v1", max_length=64, index=True)
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    updated_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    started_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    completed_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())

    # -- P3-17 approval-controlled workflow (additive; legacy rows unchanged) --

    #: ``legacy`` for pre-existing records, ``proposal`` for the audited workflow.
    workflow: str = Field(
        default="legacy",
        sa_column=Column(
            String(16), nullable=False, default="legacy",
            server_default="legacy", index=True,
        ),
    )
    workflow_state: str | None = Field(default=None, max_length=32, index=True)
    #: Who proposed / applied / rolled back. ``operator`` remains the legacy field.
    creator: str | None = Field(default=None, max_length=256)
    applied_by: str | None = Field(default=None, max_length=256)
    applied_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    rolled_back_by: str | None = Field(default=None, max_length=256)
    rolled_back_at: datetime | None = Field(
        default=None, sa_column=Column(UTCDateTime, nullable=True)
    )
    #: Normalised, exact flag configuration snapshots and field-level diff.
    proposed_config_json: str = Field(
        default="{}",
        sa_column=Column(Text, nullable=False, default="{}", server_default="{}"),
    )
    config_diff_json: str = Field(
        default="{}",
        sa_column=Column(Text, nullable=False, default="{}", server_default="{}"),
    )
    #: Provider result: never set to ``verified`` without a provider read-back.
    provider_status: str = Field(
        default="not_attempted",
        sa_column=Column(
            String(32), nullable=False, default="not_attempted",
            server_default="not_attempted", index=True,
        ),
    )
    provider_detail: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    #: Atomic claim flag so two workers cannot mutate the same flag concurrently.
    operation_lock: str | None = Field(default=None, max_length=32)


class RolloutEvent(SQLModel, table=True):
    """Append-only audit record for every rollout/rollback action."""

    __tablename__ = "platform_rollout_events"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("revt"), max_length=64
    )
    rollout_id: str = Field(
        foreign_key="platform_rollouts.id", max_length=64, index=True
    )
    action: str = Field(max_length=64, index=True)
    actor: str = Field(default="", max_length=256, index=True)
    reason: str = Field(default="", sa_column=Column(Text, nullable=False))
    from_state: str | None = Field(default=None, max_length=32)
    to_state: str | None = Field(default=None, max_length=32)
    flag_state_before_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False)
    )
    flag_state_after_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False)
    )
    external_verified: bool = Field(default=False)
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())


class SetupRecommendation(SQLModel, table=True):
    """Versioned, non-executing recommendation from the optional setup agent."""

    __tablename__ = "platform_setup_recommendations"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("setup"), max_length=64
    )
    experiment_id: str | None = Field(
        default=None, foreign_key="platform_experiments.id", max_length=128, index=True
    )
    objective: str = Field(sa_column=Column(Text, nullable=False))
    recommendation_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False)
    )
    version: str = Field(default="setup-v1", max_length=32, index=True)
    provider_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    prompt_fingerprint: str = Field(default="", max_length=128)
    approved: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, index=True))
    approved_by: str | None = Field(default=None, max_length=256)
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    source: SourceTag = Field(default=SourceTag.EXPERIMENT, sa_column=_source_column())


# SQLModel 0.0.50 on Python 3.14 resolves ``Relationship`` annotations through
# a generic string (``list['Model']``), which SQLAlchemy rejects. Assigning the
# SQLAlchemy relationships after class creation keeps the mapper working while
# preserving real ORM relationships and cascades.
Experiment.sessions = relationship(  # type: ignore[attr-defined]
    "SessionRecord",
    back_populates="experiment",
    cascade="all, delete-orphan",
)
SessionRecord.experiment = relationship(  # type: ignore[attr-defined]
    "Experiment", back_populates="sessions"
)
SessionRecord.tool_calls = relationship(  # type: ignore[attr-defined]
    "ToolCall", back_populates="session", cascade="all, delete-orphan"
)
SessionRecord.events = relationship(  # type: ignore[attr-defined]
    "Event", back_populates="session", cascade="all, delete-orphan"
)
ToolCall.session = relationship(  # type: ignore[attr-defined]
    "SessionRecord", back_populates="tool_calls"
)
Event.session = relationship(  # type: ignore[attr-defined]
    "SessionRecord", back_populates="events"
)
