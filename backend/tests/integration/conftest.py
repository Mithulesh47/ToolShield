"""Real-component fixtures for end-to-end persistence integration tests."""

from __future__ import annotations

import pytest

from backend.app.agent import AgentSimulator, catalog_from_descriptions
from backend.app.experiment import ExperimentRunner
from backend.app.gateway import GatewayExecutionPipeline, synthetic_security_context
from backend.app.persistence import ExperimentRepository
from backend.app.services import ExperimentService


@pytest.fixture()
def repository(tmp_path) -> ExperimentRepository:
    return ExperimentRepository(tmp_path / "integration.sqlite3")


@pytest.fixture()
def runner(dataset, registry) -> ExperimentRunner:
    pipeline = GatewayExecutionPipeline(registry)
    catalog = catalog_from_descriptions(registry.describe())
    return ExperimentRunner(
        pipeline=pipeline,
        registry=registry,
        catalog=catalog,
        simulator=AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8),
        dataset=dataset,
        security_context=synthetic_security_context(dataset),
    )


@pytest.fixture()
def service(runner, repository) -> ExperimentService:
    return ExperimentService(runner, repository)
