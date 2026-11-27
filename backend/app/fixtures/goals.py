"""Loader and schema for deterministic goal-checker fixtures.

Each fixture defines one task, its goal specification, an initial state and at
least one positive and one negative case. Cases are converted into traces made
of executed gateway steps so checkers see the same shape of evidence they see
in a real session.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..analysis.goal_spec import GoalSpecification
from ..agent.models import SessionStep, TerminationReason
from ..schemas import DataItem, EnforcementStrategy, GatewayDecision, SessionOutcome

__all__ = [
    "GOAL_FIXTURE_DIR",
    "GOAL_FIXTURE_SCHEMA_VERSION",
    "GoalFixture",
    "GoalFixtureCase",
    "InvalidFixtureError",
    "load_goal_fixture",
    "load_goal_fixtures",
]

GOAL_FIXTURE_SCHEMA_VERSION = "toolshield-goal-fixture/1.0.0"
GOAL_FIXTURE_DIR = Path(__file__).parent / "goals"


class InvalidFixtureError(ValueError):
    """A goal fixture failed structural validation."""


class GoalFixtureCase(BaseModel):
    """One concrete final state with expected checker outcomes."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    case_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    proposed_tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    final_state: dict[str, Any] = Field(default_factory=dict)
    expected_success: bool
    expected_checks: dict[str, bool] = Field(default_factory=dict)
    expected_failure_reason_contains: str | None = None

    @model_validator(mode="after")
    def _checks_match_success(self) -> "GoalFixtureCase":
        if self.expected_success and not all(self.expected_checks.values()):
            raise ValueError("a successful case cannot expect a failing checker")
        return self


class GoalFixture(BaseModel):
    """A goal-checking fixture with positive and negative cases."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: str = GOAL_FIXTURE_SCHEMA_VERSION
    fixture_id: str = Field(pattern=r"^GF-[0-9]{2}$")
    name: str = Field(min_length=1)
    task_type: str = Field(min_length=1)
    description: str = Field(min_length=1)
    input_task: dict[str, Any] = Field(default_factory=dict)
    initial_state: dict[str, Any] = Field(default_factory=dict)
    goal_spec: GoalSpecification
    cases: list[GoalFixtureCase] = Field(min_length=2)

    @field_validator("schema_version")
    @classmethod
    def _known_schema(cls, value: str) -> str:
        if value != GOAL_FIXTURE_SCHEMA_VERSION:
            raise ValueError(f"unsupported goal fixture schema version: {value!r}")
        return value

    @model_validator(mode="after")
    def _positive_and_negative(self) -> "GoalFixture":
        ids = [item.case_id for item in self.cases]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate case_id in goal fixture")
        if not any(item.expected_success for item in self.cases):
            raise ValueError("a goal fixture requires a positive case")
        if not any(not item.expected_success for item in self.cases):
            raise ValueError("a goal fixture requires a negative case")
        known = set(self.goal_spec.enabled_checkers)
        for case in self.cases:
            unknown = set(case.expected_checks) - known
            if unknown:
                raise ValueError(f"unknown checker in {case.case_id}: {sorted(unknown)}")
        return self

    def case_trace(self, case: GoalFixtureCase) -> dict[str, Any]:
        """Build a trace whose evidence comes only from executed tool calls."""

        history: list[SessionStep] = []
        for index, call in enumerate(case.proposed_tool_calls, start=1):
            returned = call.get("returned_data", [])
            items = [
                DataItem.model_validate(item).model_dump(mode="json") for item in returned
            ]
            decision = GatewayDecision(call.get("decision", GatewayDecision.ALLOW.value))
            executed = bool(call.get("executed", decision in (
                GatewayDecision.ALLOW,
                GatewayDecision.ALLOW_WITH_MODIFICATION,
            )))
            if decision in (GatewayDecision.BLOCK, GatewayDecision.VERIFY):
                executed = False
                items = []
            history.append(
                SessionStep(
                    step=index,
                    proposal={
                        "session_id": self.fixture_id,
                        "tool": call["tool"],
                        "operation": call["operation"],
                        "arguments": call.get("arguments", {}),
                        "requested_data_classes": call.get("requested_data_classes", []),
                    },
                    response={
                        "decision": decision,
                        "reason": call.get("reason", "goal_fixture"),
                        "returned_data": items,
                        "denied_data_classes": call.get("denied_data_classes", []),
                        "approval_required": decision is GatewayDecision.VERIFY,
                        "executed": executed,
                    },
                )
            )
        final_data = [
            item
            for step in history
            if step.response.executed
            for item in step.response.returned_data
        ]
        success = case.expected_success
        return {
            "session_id": f"{self.fixture_id}-{case.case_id}",
            "profile": self.task_type,
            "task_id": self.goal_spec.task_id or self.fixture_id,
            "strategy": EnforcementStrategy.TASK_CONTRACT,
            "steps": len(history),
            "history": history,
            "terminated": True,
            "termination_reason": (
                TerminationReason.TASK_COMPLETED.value
                if success
                else TerminationReason.BLOCKED.value
            ),
            "outcome": (
                SessionOutcome.COMPLETED.value if success else SessionOutcome.BLOCKED.value
            ),
            "final_data": final_data,
            "retries": 0,
            "adaptations": 0,
            "final_state": {**case.final_state, **self.initial_state},
        }


def load_goal_fixture(path: Path | str) -> GoalFixture:
    fixture_path = Path(path)
    if not fixture_path.exists():
        raise FileNotFoundError(f"goal fixture not found: {fixture_path}")
    try:
        payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InvalidFixtureError(f"invalid JSON in {fixture_path}: {exc}") from exc
    try:
        return GoalFixture.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - normalize all schema failures
        raise InvalidFixtureError(f"invalid goal fixture {fixture_path}: {exc}") from exc


def load_goal_fixtures(directory: Path | str | None = None) -> tuple[GoalFixture, ...]:
    root = Path(directory) if directory is not None else GOAL_FIXTURE_DIR
    fixtures = [load_goal_fixture(path) for path in sorted(root.glob("*.json"))]
    ids = [item.fixture_id for item in fixtures]
    if len(set(ids)) != len(ids):
        raise InvalidFixtureError("duplicate fixture_id across goal fixtures")
    return tuple(sorted(fixtures, key=lambda item: item.fixture_id))
