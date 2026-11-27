"""Reproducibility records for the Phase 2 experiment pipeline."""

from __future__ import annotations

import asyncio

from backend.app.agent.prompt import AGENT_PROMPT_VERSION, prompt_fingerprint
from backend.app.analysis.goal_spec import GOAL_SPEC_VERSION
from backend.app.experiment import BatchConfig, BatchMode, build_batch_runner
from backend.app.experiment.tasks import build_task_specs
from backend.app.data import build_scenarios
from backend.app.platform.database import create_platform_engine, init_database


def test_manifest_records_all_reproducibility_inputs(dataset):
    tasks = build_task_specs(build_scenarios(dataset))
    config = BatchConfig(
        experiment_id="repro-metadata",
        mode=BatchMode.PILOT,
        task_count=6,
        seed=77,
    )
    assert config.seed == 77
    assert config.prompt_version == AGENT_PROMPT_VERSION
    assert all(item.goal_spec.version == GOAL_SPEC_VERSION for item in tasks)
    assert all(item.goal_spec.fingerprint().startswith("sha256:") for item in tasks)
    assert prompt_fingerprint(config.agent_profiles[0]).startswith("sha256:")
    assert config.fingerprint().startswith("sha256:")
    assert config.balancer_config().fingerprint().startswith("sha256:")


def test_deterministic_run_records_inputs_on_every_session(dataset):
    engine = create_platform_engine(":memory:")
    init_database(engine)
    runner = build_batch_runner(engine=engine)
    config = BatchConfig(experiment_id="repro-session", task_count=6, seed=7, requests_per_minute=600)
    run = runner.create(config)
    asyncio.run(runner.run(run.run_id))
    results = runner.results(run.run_id)
    assert len(results) == 6
    for item in results:
        assert item.prompt_version == AGENT_PROMPT_VERSION
        assert item.goal_spec_fingerprint.startswith("sha256:")
        assert item.assignment_id
        assert item.strategy == item.variant
        assert item.llm_trace is None
    engine.dispose()


def test_llm_trace_preserves_configuration_not_bit_for_bit_claim():
    from backend.app.agent.llm_agent import LLMRunTrace
    from backend.app.llm import LLMConfig

    trace = LLMRunTrace(
        session_id="s", task_id="t", profile="compliant", strategy="task_contract",
        prompt_version=AGENT_PROMPT_VERSION, prompt_fingerprint=prompt_fingerprint("compliant"),
        provider_config={"provider": "openai_compatible", "model": "test-model"},
        termination_reason="task_completed", outcome="COMPLETED",
    )
    payload = trace.model_dump(mode="json")
    assert payload["provider_config"]["model"] == "test-model"
    assert payload["execution_mode"] == "llm"
    assert LLMConfig(provider="openai_compatible", model="test-model").model == "test-model"
