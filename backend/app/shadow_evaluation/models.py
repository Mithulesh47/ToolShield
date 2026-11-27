"""SQLModel records for the dedicated shadow-evaluation store.

These tables intentionally do **not** use the ``platform_*`` prefix and have no
foreign keys to experiments, sessions, events, assignments or the outbox. A
shadow evaluation is an isolated decision record, not a piece of experiment
data that happens to carry a ``shadow`` source tag.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import uuid4

from sqlalchemy import Boolean, Column, Enum as SAEnum, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from ..platform.database import UTCDateTime
from ..platform.models import utc_now
from ..schemas import EnforcementStrategy, GatewayDecision, SourceTag

__all__ = [
    "ShadowDecisionStatus",
    "ShadowEvaluation",
    "ShadowEvaluationStatus",
    "ShadowPolicyDecision",
]


class ShadowEvaluationStatus(str, Enum):
    """Whether every policy produced a trustworthy decision."""

    EVALUATED = "evaluated"
    PARTIAL = "partial"
    FAILED = "failed"


class ShadowDecisionStatus(str, Enum):
    """Outcome of evaluating one policy in a shadow evaluation."""

    EVALUATED = "evaluated"
    ERROR = "error"


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def _source_column() -> Column:
    """Shadow rows are labelled ``shadow`` by construction and constraint."""

    return Column(
        SAEnum(SourceTag, native_enum=False, create_constraint=True),
        nullable=False,
        index=True,
        default=SourceTag.SHADOW,
    )


class ShadowEvaluation(SQLModel, table=True):
    """One proposed call evaluated against every policy without execution."""

    __tablename__ = "shadow_evaluations"

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("sha"), max_length=64
    )
    source: SourceTag = Field(default=SourceTag.SHADOW, sa_column=_source_column())
    status: ShadowEvaluationStatus = Field(
        default=ShadowEvaluationStatus.FAILED,
        sa_column=Column(
            SAEnum(ShadowEvaluationStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        ),
    )
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    session_id: str = Field(max_length=64, index=True)
    tool: str = Field(max_length=128, index=True)
    operation: str = Field(max_length=128, index=True)
    # Only redacted proposal metadata is persisted; argument values are never
    # copied into the shadow store.
    redacted_proposal_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False)
    )
    security_context_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False)
    )
    task_contract_json: str = Field(
        default="{}", sa_column=Column(Text, nullable=False)
    )
    baseline_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))


class ShadowPolicyDecision(SQLModel, table=True):
    """One policy's decision for a shadow evaluation.

    ``decision`` is nullable so a failed evaluator is recorded explicitly as an
    error instead of being replaced with a fabricated ALLOW or BLOCK.
    """

    __tablename__ = "shadow_evaluation_decisions"
    __table_args__ = (
        UniqueConstraint(
            "evaluation_id", "strategy", name="uq_shadow_decision_policy"
        ),
    )

    id: str = Field(
        primary_key=True, default_factory=lambda: _id("shd"), max_length=64
    )
    evaluation_id: str = Field(
        foreign_key="shadow_evaluations.id", max_length=64, index=True
    )
    strategy: EnforcementStrategy = Field(
        sa_column=Column(
            SAEnum(EnforcementStrategy, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        )
    )
    status: ShadowDecisionStatus = Field(
        default=ShadowDecisionStatus.ERROR,
        sa_column=Column(
            SAEnum(ShadowDecisionStatus, native_enum=False, create_constraint=True),
            nullable=False,
            index=True,
        ),
    )
    decision: GatewayDecision | None = Field(
        default=None,
        sa_column=Column(
            SAEnum(GatewayDecision, native_enum=False, create_constraint=True),
            nullable=True,
            index=True,
        ),
    )
    reason: str = Field(sa_column=Column(Text, nullable=False))
    denied_data_classes_json: str = Field(
        default="[]", sa_column=Column(Text, nullable=False)
    )
    approval_required: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False)
    )
    executed: bool = Field(default=False, sa_column=Column(Boolean, nullable=False))
    detail_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(
        default_factory=utc_now,
        sa_column=Column(UTCDateTime, nullable=False, index=True),
    )
    source: SourceTag = Field(default=SourceTag.SHADOW, sa_column=_source_column())
