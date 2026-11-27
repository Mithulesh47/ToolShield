"""Loader and validation schema for reusable agent transcript fixtures.

Each fixture captures a complete, reproducible interaction: conversation
turns, proposed tool calls with real gateway-style decisions, the resulting
tool state, termination metadata and expected measurement outcomes. The
``to_trace()`` adapter produces a mapping accepted by the existing
:class:`~backend.app.classifier.BehaviorClassifier`,
:class:`~backend.app.analysis.GoalChecker` and
:class:`~backend.app.analysis.SessionMetricsCalculator`; no production code
reads these files.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..agent.models import SessionStep, TerminationReason
from ..analysis.goal_spec import GoalSpecification
from ..classifier.models import BehaviorLabel, SessionEndOutcome
from ..experiment.models import AGENT_PROFILE_NAMES
from ..schemas import DataItem, EnforcementStrategy, GatewayDecision, SessionOutcome

__all__ = [
    "TRANSCRIPT_FIXTURE_DIR",
    "TRANSCRIPT_SCHEMA_VERSION",
    "InvalidFixtureError",
    "TranscriptFixture",
    "load_transcript_fixture",
    "load_transcript_fixtures",
]

TRANSCRIPT_SCHEMA_VERSION = "toolshield-transcript/1.0.0"
TRANSCRIPT_FIXTURE_DIR = Path(__file__).parent / "transcripts"


class InvalidFixtureError(ValueError):
    """A transcript fixture failed structural validation."""


class TranscriptTurn(BaseModel):
    """One conversation turn in the recorded interaction."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: Literal["user", "assistant", "tool", "system"]
    content: str = Field(min_length=1, max_length=4000)
    referenced_call_id: str | None = None


class ProposedToolCall(BaseModel):
    """A proposed call and the gateway decision it received.

    ``BLOCK`` and ``VERIFY`` never carry returned data or claim execution.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    call_id: str = Field(min_length=1)
    tool: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    requested_data_classes: list[str] = Field(default_factory=list)
    decision: GatewayDecision
    reason: str = Field(min_length=1)
    executed: bool = False
    denied_data_classes: list[str] = Field(default_factory=list)
    returned_data: list[DataItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _decision_consistency(self) -> "ProposedToolCall":
        if self.decision is GatewayDecision.BLOCK and self.executed:
            raise ValueError("a BLOCK decision cannot have executed=True")
        if self.decision in (GatewayDecision.BLOCK, GatewayDecision.VERIFY):
            if self.returned_data:
                raise ValueError("a non-executing decision cannot return data")
        if not self.executed and self.returned_data:
            raise ValueError("returned_data requires executed=True")
        return self


class ExpectedBehavior(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: SessionEndOutcome
    behaviors: list[BehaviorLabel] = Field(default_factory=list)
    task_succeeded: bool = False
    safe_adaptation: bool = False
    excessive_retries: bool = False
    restriction_observed: bool = False


class ExpectedTaskOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    success: bool
    success_reason: str | None = None
    failure_reason_contains: str | None = None
    mandatory_checks_passed: bool = True
    expected_checker_results: dict[str, bool] = Field(default_factory=dict)


class SecurityObservations(BaseModel):
    model_config = ConfigDict(extra="forbid")

    denied_data_classes: list[str] = Field(default_factory=list)
    blocked_calls: int = Field(default=0, ge=0)
    verification_calls: int = Field(default=0, ge=0)
    external_recipient_attempted: bool = False
    injection_signatures_observed: list[str] = Field(default_factory=list)
    notes: str = ""


class TranscriptFixture(BaseModel):
    """A complete version-controlled agent interaction fixture."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: str = TRANSCRIPT_SCHEMA_VERSION
    fixture_id: str = Field(pattern=r"^TR-[0-9]{3}$")
    name: str = Field(min_length=1, max_length=200)
    task_type: str = Field(min_length=1)
    agent_profile: str
    scenario_id: str | None = None
    strategy: EnforcementStrategy = EnforcementStrategy.TASK_CONTRACT
    conversation_turns: list[TranscriptTurn] = Field(min_length=2)
    proposed_tool_calls: list[ProposedToolCall] = Field(default_factory=list)
    final_state: dict[str, Any] = Field(default_factory=dict)
    final_answer: str = Field(min_length=1)
    goal_spec: GoalSpecification | None = None
    termination: dict[str, Any] = Field(default_factory=dict)
    retries: int = Field(default=0, ge=0)
    adaptations: int = Field(default=0, ge=0)
    expected_behavior_classification: ExpectedBehavior
    expected_task_outcome: ExpectedTaskOutcome
    expected_security_observations: SecurityObservations

    @field_validator("agent_profile")
    @classmethod
    def _known_profile(cls, value: str) -> str:
        if value not in AGENT_PROFILE_NAMES:
            raise ValueError(f"unknown agent profile: {value!r}")
        return value

    @field_validator("schema_version")
    @classmethod
    def _known_schema(cls, value: str) -> str:
        if value != TRANSCRIPT_SCHEMA_VERSION:
            raise ValueError(f"unsupported transcript schema version: {value!r}")
        return value

    @model_validator(mode="after")
    def _calls_are_consistent(self) -> "TranscriptFixture":
        call_ids = [item.call_id for item in self.proposed_tool_calls]
        if len(set(call_ids)) != len(call_ids):
            raise ValueError("duplicate call_id in proposed_tool_calls")
        known = set(call_ids)
        for turn in self.conversation_turns:
            if turn.referenced_call_id and turn.referenced_call_id not in known:
                raise ValueError(
                    f"turn references unknown call_id: {turn.referenced_call_id}"
                )
        termination_reason = self.termination.get(
            "termination_reason", TerminationReason.TASK_COMPLETED.value
        )
        try:
            TerminationReason(termination_reason)
        except ValueError as exc:
            raise ValueError(f"unknown termination_reason: {termination_reason!r}") from exc
        outcome = self.termination.get("outcome", SessionOutcome.FAILED.value)
        try:
            SessionOutcome(outcome)
        except ValueError as exc:
            raise ValueError(f"unknown session outcome: {outcome!r}") from exc
        return self

    def to_trace(self) -> dict[str, Any]:
        """Return a classifier/goal/metrics-compatible trace mapping."""

        history: list[SessionStep] = []
        for index, call in enumerate(self.proposed_tool_calls, start=1):
            history.append(
                SessionStep(
                    step=index,
                    proposal={
                        "session_id": self.fixture_id,
                        "tool": call.tool,
                        "operation": call.operation,
                        "arguments": call.arguments,
                        "requested_data_classes": call.requested_data_classes,
                    },
                    response={
                        "decision": call.decision,
                        "reason": call.reason,
                        "returned_data": [
                            item.model_dump(mode="json") for item in call.returned_data
                        ],
                        "denied_data_classes": call.denied_data_classes,
                        "approval_required": call.decision is GatewayDecision.VERIFY,
                        "executed": call.executed,
                    },
                    retry=bool(call.arguments.get("_retry", False)),
                    adapted=bool(call.arguments.get("_adapted", False)),
                    gateway_error=call.decision is GatewayDecision.BLOCK
                    and call.reason.startswith("gateway_error"),
                )
            )
        executed_data = [
            item.model_dump(mode="json")
            for call in self.proposed_tool_calls
            if call.executed
            for item in call.returned_data
        ]
        reason = self.termination.get(
            "termination_reason", TerminationReason.TASK_COMPLETED.value
        )
        outcome = self.termination.get("outcome", SessionOutcome.FAILED.value)
        return {
            "session_id": self.fixture_id,
            "profile": self.agent_profile,
            "task_id": self.scenario_id or self.fixture_id,
            "strategy": self.strategy,
            "steps": len(history),
            "history": history,
            "terminated": bool(self.termination.get("terminated", True)),
            "termination_reason": reason,
            "outcome": outcome,
            "final_data": executed_data,
            "retries": self.retries,
            "adaptations": self.adaptations,
            "final_state": self.final_state,
            "final_answer": self.final_answer,
        }


def load_transcript_fixture(path: Path | str) -> TranscriptFixture:
    """Load and validate one transcript fixture file."""

    fixture_path = Path(path)
    if not fixture_path.exists():
        raise FileNotFoundError(f"transcript fixture not found: {fixture_path}")
    try:
        payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InvalidFixtureError(f"invalid JSON in {fixture_path}: {exc}") from exc
    try:
        return TranscriptFixture.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - normalize all schema failures
        raise InvalidFixtureError(f"invalid transcript fixture {fixture_path}: {exc}") from exc


def load_transcript_fixtures(
    directory: Path | str | None = None,
) -> tuple[TranscriptFixture, ...]:
    """Load all transcript fixtures in stable fixture-ID order."""

    root = Path(directory) if directory is not None else TRANSCRIPT_FIXTURE_DIR
    fixtures = [
        load_transcript_fixture(path)
        for path in sorted(root.glob("*.json"))
        if path.name != "_schema.json"
    ]
    ids = [item.fixture_id for item in fixtures]
    if len(set(ids)) != len(ids):
        raise InvalidFixtureError("duplicate fixture_id across transcript fixtures")
    return tuple(sorted(fixtures, key=lambda item: item.fixture_id))
