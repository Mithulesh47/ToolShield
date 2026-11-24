"""Shared fixtures for the experiment test package.

The runner fixture lives here rather than in a single test module so that the
matrix, runner, and aggregation modules can all use the same real, injected
experiment stack.
"""

from __future__ import annotations

import pytest

from backend.app.agent import AgentSimulator, catalog_from_descriptions
from backend.app.experiment import ExperimentRunner
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context


@pytest.fixture()
def runner(dataset, registry) -> ExperimentRunner:
    """A runner wired to the real dataset, registry, pipeline, and simulator."""

    pipeline = GatewayExecutionPipeline(registry)
    catalog = catalog_from_descriptions(registry.describe())
    simulator = AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8)
    return ExperimentRunner(
        pipeline=pipeline,
        registry=registry,
        catalog=catalog,
        simulator=simulator,
        dataset=dataset,
        security_context=synthetic_security_context(dataset),
    )
