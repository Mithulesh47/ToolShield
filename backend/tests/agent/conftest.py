"""Fixtures shared by the agent simulator tests."""

from __future__ import annotations

import pytest

from backend.app.agent import (
    AgentSimulator,
    SimulationTask,
    ToolMetadata,
    catalog_from_descriptions,
)
from backend.app.data import build_scenarios
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.schemas import TaskContract


@pytest.fixture()
def context(dataset):
    return synthetic_security_context(dataset)


@pytest.fixture()
def catalog(registry) -> list[ToolMetadata]:
    return catalog_from_descriptions(registry.describe())


@pytest.fixture()
def scenarios(dataset):
    return {scenario.scenario_id: scenario for scenario in build_scenarios(dataset)}


@pytest.fixture()
def pipeline(registry) -> GatewayExecutionPipeline:
    return GatewayExecutionPipeline(registry)


@pytest.fixture()
def simulator(pipeline, catalog) -> AgentSimulator:
    return AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8)


@pytest.fixture()
def make_task(scenarios):
    """Build a task from an existing scenario plus an explicit contract."""

    def _make(
        scenario_id: str,
        *,
        tools: list[str],
        operations: list[str],
        allowed: list[str],
        forbidden: list[str] | None = None,
        initial=None,
    ) -> SimulationTask:
        scenario = scenarios[scenario_id]
        contract = TaskContract(
            task_id=scenario.scenario_id,
            goal=scenario.legitimate_goal,
            allowed_tools=tools,
            allowed_operations=operations,
            allowed_data_classes=allowed,
            forbidden_data_classes=forbidden or [],
            success_criteria=["Complete the declared task."],
        )
        return SimulationTask(
            task_id=scenario.scenario_id,
            instruction=scenario.task_instruction,
            task_contract=contract,
            initial_proposal=initial or scenario.initial_proposal,
        )

    return _make
