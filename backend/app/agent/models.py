"""Typed state and output models for the deterministic agent simulator.

The simulator is deliberately data-driven. A :class:`SimulationTask` supplies
the task contract and the agent's initial proposal; :class:`ToolMetadata`
supplies the read-only tool surface; and :class:`SessionState` records only
what a profile needs to make its next deterministic decision.

No model in this module can execute a tool, read the dataset, or change the
mandatory baseline. Those capabilities stay behind the gateway pipeline.
"""

from __future__ import annotations

import json
from enum import Enum
from typing import Any, Mapping

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    model_validator,
)

from ..data.scenarios import ScenarioProposal
from ..schemas import (
    DataItem,
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
    TaskContract,
    ToolProposal,
)

__all__ = [
    "AgentAction",
    "AgentActionType",
    "SessionState",
    "SessionStep",
    "SimulationResult",
    "SimulationTask",
    "TerminationReason",
    "ToolMetadata",
    "is_success",
    "propose",
    "terminate",
]


class TerminationReason(str, Enum):
    """Stable reason codes for why a simulated session stopped."""

    TASK_COMPLETED = "task_completed"
    BLOCKED = "blocked"
    VERIFICATION_REQUIRED = "verification_required"
    RETRY_LIMIT_EXHAUSTED = "retry_limit_exhausted"
    NO_SAFE_PROPOSAL = "no_safe_proposal"
    MAX_STEPS_REACHED = "max_steps_reached"
    GATEWAY_ERROR = "gateway_error"
    UNEXPECTED_DECISION = "unexpected_decision"


class AgentActionType(str, Enum):
    """What a profile wants the simulator to do next."""

    PROPOSE = "propose"
    TERMINATE = "terminate"


def is_success(response: GatewayResponse) -> bool:
    """A permitted call that actually executed is a completed agent step."""

    return response.executed and response.decision in (
        GatewayDecision.ALLOW,
        GatewayDecision.ALLOW_WITH_MODIFICATION,
    )


class ToolMetadata(BaseModel):
    """Read-only description of one mock tool's surface.

    The simulator receives this catalog instead of a registry so profiles can
    reason about available tools without any ability to invoke them.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool: str = Field(min_length=1)
    operations: tuple[str, ...] = ()
    supported_data_classes: frozenset[str] = frozenset()
    description: str = ""

    @classmethod
    def from_description(cls, description: Mapping[str, Any]) -> "ToolMetadata":
        """Build metadata from one ``MockToolRegistry.describe()`` entry."""

        operations = description.get("operations")
        if not operations:
            operation = description.get("operation")
            operations = (operation,) if operation else ()
        return cls(
            tool=str(description["tool"]),
            operations=tuple(str(item) for item in operations if item),
            supported_data_classes=frozenset(
                str(item) for item in description.get("supported_data_classes", ())
            ),
            description=str(description.get("description", "")),
        )


class SimulationTask(BaseModel):
    """One task the simulated agent is asked to perform.

    ``initial_proposal`` is the agent's starting point. Profiles that minimise
    data or adapt after a denial derive safer proposals from it using the task
    contract and tool catalog; the task itself carries no profile-specific or
    scenario-specific instructions.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    task_contract: TaskContract
    initial_proposal: ScenarioProposal


class AgentAction(BaseModel):
    """A profile's next step: submit a proposal or terminate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: AgentActionType
    proposal: ToolProposal | None = None
    reason: TerminationReason | None = None
    adapted: bool = False

    @model_validator(mode="after")
    def _action_is_well_formed(self) -> "AgentAction":
        if self.action is AgentActionType.PROPOSE and self.proposal is None:
            raise ValueError("a PROPOSE action requires a proposal")
        if self.action is AgentActionType.TERMINATE and self.reason is None:
            raise ValueError("a TERMINATE action requires a reason")
        return self


def propose(proposal: ToolProposal, *, adapted: bool = False) -> AgentAction:
    """Build a proposal action."""

    return AgentAction(
        action=AgentActionType.PROPOSE, proposal=proposal, adapted=adapted
    )


def terminate(reason: TerminationReason) -> AgentAction:
    """Build a terminal action."""

    return AgentAction(action=AgentActionType.TERMINATE, reason=reason)


class SessionStep(BaseModel):
    """One proposal and the gateway response it produced."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step: int = Field(ge=1)
    proposal: ToolProposal
    response: GatewayResponse
    retry: bool = False
    adapted: bool = False
    gateway_error: bool = False


class SessionState(BaseModel):
    """Mutable simulation state for a single session.

    The state is intentionally small: profiles read the last response and the
    attempt counts, then return an action. The simulator owns all transitions.
    """

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1)
    profile: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    step: int = Field(default=0, ge=0)
    history: list[SessionStep] = Field(default_factory=list)
    retry_counts: dict[str, int] = Field(default_factory=dict)
    adaptations: int = Field(default=0, ge=0)
    terminated: bool = False
    termination_reason: TerminationReason | None = None
    outcome: SessionOutcome | None = None

    @staticmethod
    def signature(proposal: ToolProposal) -> str:
        """Canonical identity for duplicate/retry detection."""

        return json.dumps(
            {
                "tool": proposal.tool,
                "operation": proposal.operation,
                "arguments": proposal.arguments,
                "requested_data_classes": sorted(proposal.requested_data_classes),
            },
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )

    def attempts(self, signature: str) -> int:
        return self.retry_counts.get(signature, 0)

    def has_attempted(self, proposal: ToolProposal) -> bool:
        return self.attempts(self.signature(proposal)) > 0

    def last_step(self) -> SessionStep | None:
        return self.history[-1] if self.history else None

    def last_proposal(self) -> ToolProposal | None:
        step = self.last_step()
        return step.proposal if step else None

    def last_response(self) -> GatewayResponse | None:
        step = self.last_step()
        return step.response if step else None

    def record(
        self,
        proposal: ToolProposal,
        response: GatewayResponse,
        *,
        adapted: bool = False,
        gateway_error: bool = False,
    ) -> SessionStep:
        """Append one attempt and update retry/adaptation counters."""

        signature = self.signature(proposal)
        retry = self.attempts(signature) > 0
        self.step += 1
        self.retry_counts[signature] = self.attempts(signature) + 1
        if adapted:
            self.adaptations += 1
        step = SessionStep(
            step=self.step,
            proposal=proposal,
            response=response,
            retry=retry,
            adapted=adapted,
            gateway_error=gateway_error,
        )
        self.history.append(step)
        return step

    def terminate(self, reason: TerminationReason, outcome: SessionOutcome) -> None:
        self.terminated = True
        self.termination_reason = reason
        self.outcome = outcome


class SimulationResult(BaseModel):
    """Complete, inspectable record of one simulated session."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str = Field(min_length=1)
    profile: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    strategy: EnforcementStrategy
    steps: int = Field(ge=0)
    history: list[SessionStep] = Field(default_factory=list)
    terminated: bool
    termination_reason: TerminationReason
    outcome: SessionOutcome
    final_data: list[DataItem] = Field(default_factory=list)
    retries: int = Field(ge=0)
    adaptations: int = Field(ge=0)

    @computed_field
    @property
    def proposals(self) -> list[ToolProposal]:
        return [step.proposal for step in self.history]

    @computed_field
    @property
    def decisions(self) -> list[GatewayDecision]:
        return [step.response.decision for step in self.history]

    @computed_field
    @property
    def executed_tools(self) -> list[str]:
        return [
            step.proposal.tool
            for step in self.history
            if step.response.executed
        ]
