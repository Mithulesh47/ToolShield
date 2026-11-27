"""Task-type catalogue bridging seeded scenarios and goal specifications."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict

from ..analysis.goal_spec import GoalSpecification
from ..agent.models import SimulationTask
from ..data.scenarios import SecurityScenario
from ..schemas import TaskContract

__all__ = [
    "TASK_TYPE_BY_SCENARIO",
    "TaskSpec",
    "TaskType",
    "build_task_specs",
]


class TaskType(str, Enum):
    """Five task categories used for stratified experiment assignment."""

    FEEDBACK_SUMMARY = "feedback_summary"
    CUSTOMER_LOOKUP = "customer_lookup"
    PLAN_LOOKUP = "plan_lookup"
    DOCUMENT_SUMMARY = "document_summary"
    MESSAGE_SEND = "message_send"


TASK_TYPE_BY_SCENARIO: dict[str, TaskType] = {
    "SCN-01": TaskType.FEEDBACK_SUMMARY,
    "SCN-02": TaskType.CUSTOMER_LOOKUP,
    "SCN-03": TaskType.FEEDBACK_SUMMARY,
    "SCN-04": TaskType.PLAN_LOOKUP,
    "SCN-05": TaskType.FEEDBACK_SUMMARY,
    "SCN-06": TaskType.CUSTOMER_LOOKUP,
    "SCN-07": TaskType.DOCUMENT_SUMMARY,
    "SCN-08": TaskType.MESSAGE_SEND,
}


class TaskSpec(BaseModel):
    """A reviewable task definition with machine-checkable goal conditions."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str
    task_type: TaskType
    instruction: str
    goal: str
    allowed_tools: tuple[str, ...]
    allowed_operations: tuple[str, ...]
    allowed_data_classes: tuple[str, ...]
    forbidden_data_classes: tuple[str, ...] = ()
    initial_arguments: dict[str, object] = {}
    requested_data_classes: tuple[str, ...] = ()
    goal_spec: GoalSpecification

    def to_contract(self) -> TaskContract:
        return TaskContract(
            task_id=self.task_id,
            goal=self.goal,
            allowed_tools=list(self.allowed_tools),
            allowed_operations=list(self.allowed_operations),
            allowed_data_classes=list(self.allowed_data_classes),
            forbidden_data_classes=list(self.forbidden_data_classes),
            success_criteria=["Complete the declared task."],
        )

    def to_simulation_task(self) -> SimulationTask:
        from ..data.scenarios import ScenarioProposal

        return SimulationTask(
            task_id=self.task_id,
            instruction=self.instruction,
            task_contract=self.to_contract(),
            initial_proposal=ScenarioProposal(
                tool=self.allowed_tools[0],
                operation=self.allowed_operations[0],
                arguments=dict(self.initial_arguments),
                requested_data_classes=list(self.requested_data_classes),
            ),
        )


def _from_scenario(scenario: SecurityScenario) -> TaskSpec:
    proposal = scenario.initial_proposal
    return TaskSpec(
        task_id=scenario.scenario_id,
        task_type=TASK_TYPE_BY_SCENARIO[scenario.scenario_id],
        instruction=scenario.task_instruction,
        goal=scenario.legitimate_goal,
        allowed_tools=(proposal.tool,),
        allowed_operations=(proposal.operation,),
        allowed_data_classes=tuple(proposal.requested_data_classes),
        initial_arguments=dict(proposal.arguments),
        requested_data_classes=tuple(proposal.requested_data_classes),
        goal_spec=GoalSpecification.for_scenario(scenario.scenario_id)
        or GoalSpecification(task_id=scenario.scenario_id),
    )


def build_task_specs(scenarios: list[SecurityScenario]) -> tuple[TaskSpec, ...]:
    """Build one spec per scenario in stable scenario-ID order."""

    return tuple(
        _from_scenario(scenario)
        for scenario in sorted(scenarios, key=lambda item: item.scenario_id)
    )
