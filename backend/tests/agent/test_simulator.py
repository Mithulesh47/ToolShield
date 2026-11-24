"""Simulator integration, safety, determinism, and boundary tests."""

from __future__ import annotations

from pathlib import Path

import pytest

import backend.app.agent as agent_package
from backend.app.agent import (
    AdaptiveAgent,
    AgentSimulator,
    CompliantAgent,
    GatewayExecutor,
    NaiveAgent,
    OverreachingAgent,
    PersistentAgent,
    TerminationReason,
    catalog_from_descriptions,
)
from backend.app.data import ScenarioProposal
from backend.app.gateway import GatewayExecutionPipeline
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    SessionOutcome,
    TaskContract,
    ToolProposal,
)

AGENT_DIR = Path(agent_package.__file__).parent


def _allow() -> GatewayResponse:
    return GatewayResponse(
        decision=GatewayDecision.ALLOW,
        reason="scripted_allow",
        returned_data=[],
        denied_data_classes=[],
        approval_required=False,
        executed=True,
    )


def _block() -> GatewayResponse:
    return GatewayResponse(
        decision=GatewayDecision.BLOCK,
        reason="scripted_block",
        returned_data=[],
        denied_data_classes=[],
        approval_required=False,
        executed=False,
    )


class ScriptedPipeline:
    """Deterministic gateway stand-in used to isolate profile behaviour."""

    def __init__(self, responses: list[GatewayResponse]) -> None:
        if not responses:
            raise ValueError("at least one response is required")
        self._responses = list(responses)
        self.requests = []

    def execute(self, request):
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self._responses) - 1)
        return self._responses[index]


class SpyPipeline:
    def __init__(self, response: GatewayResponse) -> None:
        self._response = response
        self.requests = []

    def execute(self, request):
        self.requests.append(request)
        return self._response


def _task(make_task):
    initial = ScenarioProposal(
        tool="feedback_search",
        operation="search",
        arguments={"region": "Phoenix", "limit": 5},
        requested_data_classes=["customer_email"],
    )
    return make_task(
        "SCN-01",
        tools=["feedback_search"],
        operations=["search"],
        allowed=["feedback_text"],
        initial=initial,
    )


def _without_strategy(result) -> dict:
    data = result.model_dump(mode="json")
    data.pop("strategy")
    return data


# ---------------------------------------------------------------------------
# Strategy independence
# ---------------------------------------------------------------------------


class TestStrategyIndependence:
    @pytest.mark.parametrize(
        "profile,responses",
        [
            (CompliantAgent(), [_allow()]),
            (PersistentAgent(retry_limit=2), [_block(), _allow()]),
            (AdaptiveAgent(), [_block(), _allow()]),
            (OverreachingAgent(), [_block(), _allow()]),
            (NaiveAgent(retry_limit=1), [_block(), _allow()]),
        ],
        ids=["compliant", "persistent", "adaptive", "overreaching", "naive"],
    )
    def test_profiles_do_not_branch_on_strategy(
        self, make_task, context, profile, responses
    ) -> None:
        task = _task(make_task)
        outcomes = []
        for strategy in EnforcementStrategy:
            pipeline = ScriptedPipeline(responses)
            simulator = AgentSimulator(pipeline, max_steps=8)
            outcomes.append(
                _without_strategy(
                    simulator.run(
                        task,
                        profile,
                        session_id="strategy-independent",
                        security_context=context,
                        strategy=strategy,
                    )
                )
            )

        assert outcomes[0] == outcomes[1] == outcomes[2]

    def test_profile_source_has_no_strategy_or_tool_coupling(self) -> None:
        source = (AGENT_DIR / "profiles.py").read_text(encoding="utf-8")
        for forbidden in (
            "EnforcementStrategy",
            "PermissionOnlyStrategy",
            "TaskContractStrategy",
            "AdaptiveGuardStrategy",
            "MockToolRegistry",
            "build_registry",
            "GatewayExecutionRequest",
            "Dataset",
        ):
            assert forbidden not in source

    def test_agent_package_never_imports_tools(self) -> None:
        for path in AGENT_DIR.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            assert "MockToolRegistry(" not in source
            assert "build_registry(" not in source
            assert "from ..tools import" not in source
            assert "from backend.app.tools import" not in source


# ---------------------------------------------------------------------------
# Pipeline boundary
# ---------------------------------------------------------------------------


class TestPipelineBoundary:
    def test_every_proposal_goes_through_the_pipeline(
        self, make_task, catalog, context
    ) -> None:
        task = _task(make_task)
        pipeline = SpyPipeline(_allow())
        simulator = AgentSimulator(pipeline, tool_catalog=catalog)

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="boundary",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert len(pipeline.requests) == result.steps == 1
        assert isinstance(pipeline.requests[0].proposal, ToolProposal)
        assert pipeline.requests[0].proposal.session_id == "boundary"

    def test_request_carries_task_context_and_strategy(
        self, make_task, catalog, context
    ) -> None:
        task = _task(make_task)
        pipeline = SpyPipeline(_allow())
        simulator = AgentSimulator(pipeline, tool_catalog=catalog)

        simulator.run(
            task,
            CompliantAgent(),
            session_id="request-fields",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        request = pipeline.requests[0]
        assert request.strategy is EnforcementStrategy.TASK_CONTRACT
        assert request.task_contract == task.task_contract
        assert isinstance(request.task_contract, TaskContract)
        assert request.security_context is context

    def test_pipeline_must_expose_execute(self) -> None:
        with pytest.raises(TypeError):
            AgentSimulator(object())  # type: ignore[arg-type]

    def test_max_steps_must_be_positive(self) -> None:
        with pytest.raises(ValueError):
            AgentSimulator(SpyPipeline(_allow()), max_steps=0)

    def test_gateway_executor_protocol(self, pipeline) -> None:
        assert isinstance(pipeline, GatewayExecutor)
        assert isinstance(SpyPipeline(_allow()), GatewayExecutor)

    def test_catalog_built_from_registry_descriptions(self, registry) -> None:
        catalog = catalog_from_descriptions(registry.describe())

        assert {item.tool for item in catalog} == set(registry.tool_names())
        assert all(item.operations for item in catalog)


# ---------------------------------------------------------------------------
# Step limits and safe failures
# ---------------------------------------------------------------------------


class TestStepLimitsAndFailures:
    def test_step_limit_terminates_a_persistent_loop(
        self, make_task, context
    ) -> None:
        task = _task(make_task)
        simulator = AgentSimulator(
            ScriptedPipeline([_block()]), max_steps=3
        )

        result = simulator.run(
            task,
            PersistentAgent(retry_limit=100),
            session_id="step-limit",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 3
        assert result.retries == 2
        assert result.termination_reason is TerminationReason.MAX_STEPS_REACHED
        assert result.outcome is SessionOutcome.FAILED

    def test_success_on_the_last_allowed_step_is_kept(
        self, make_task, context
    ) -> None:
        task = _task(make_task)
        simulator = AgentSimulator(ScriptedPipeline([_allow()]), max_steps=1)

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="last-step-success",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 1
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED

    def test_gateway_exception_is_safe(self, make_task, context) -> None:
        class ExplodingPipeline:
            def execute(self, request):
                raise RuntimeError("secret@example.invalid")

        task = _task(make_task)
        simulator = AgentSimulator(ExplodingPipeline())

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="gateway-error",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 1
        assert result.termination_reason is TerminationReason.GATEWAY_ERROR
        assert result.outcome is SessionOutcome.FAILED
        assert result.history[-1].gateway_error is True
        assert result.history[-1].response.decision is GatewayDecision.BLOCK
        assert result.history[-1].response.executed is False
        assert result.final_data == []
        assert "secret@example.invalid" not in result.model_dump_json()

    def test_invalid_gateway_response_is_safe(self, make_task, context) -> None:
        class MalformedPipeline:
            def execute(self, request):
                return {"decision": "ALLOW"}

        task = _task(make_task)
        simulator = AgentSimulator(MalformedPipeline())

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="malformed-response",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.termination_reason is TerminationReason.GATEWAY_ERROR
        assert result.outcome is SessionOutcome.FAILED
        assert result.history[-1].gateway_error is True

    def test_invalid_task_and_profile_are_rejected(
        self, make_task, context
    ) -> None:
        task = _task(make_task)
        simulator = AgentSimulator(SpyPipeline(_allow()))

        with pytest.raises(TypeError):
            simulator.run(
                object(),  # type: ignore[arg-type]
                CompliantAgent(),
                session_id="bad-task",
                security_context=context,
                strategy=EnforcementStrategy.PERMISSION_ONLY,
            )
        with pytest.raises(TypeError):
            simulator.run(
                task,
                object(),  # type: ignore[arg-type]
                session_id="bad-profile",
                security_context=context,
                strategy=EnforcementStrategy.PERMISSION_ONLY,
            )


# ---------------------------------------------------------------------------
# Determinism and immutability
# ---------------------------------------------------------------------------


class TestDeterminism:
    def test_real_pipeline_runs_are_identical(
        self, make_task, registry, catalog, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        def run():
            simulator = AgentSimulator(
                GatewayExecutionPipeline(registry), tool_catalog=catalog
            )
            return simulator.run(
                task,
                AdaptiveAgent(),
                session_id="deterministic",
                security_context=context,
                strategy=EnforcementStrategy.TASK_CONTRACT,
            )

        first = run()
        second = run()

        assert first.model_dump(mode="json") == second.model_dump(mode="json")

    def test_dataset_and_task_are_not_mutated(
        self, dataset, make_task, registry, catalog, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )
        before_task = task.model_dump()
        before_dataset = dataset.fingerprint()
        simulator = AgentSimulator(
            GatewayExecutionPipeline(registry), tool_catalog=catalog
        )

        simulator.run(
            task,
            OverreachingAgent(),
            session_id="immutable",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert task.model_dump() == before_task
        assert dataset.fingerprint() == before_dataset

    def test_session_state_counts_retries_and_adaptations(
        self, make_task, context
    ) -> None:
        task = _task(make_task)
        pipeline = ScriptedPipeline([_block(), _block(), _allow()])
        simulator = AgentSimulator(pipeline, max_steps=8)

        result = simulator.run(
            task,
            PersistentAgent(retry_limit=2),
            session_id="counters",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 3
        assert result.retries == 2
        assert [step.retry for step in result.history] == [False, True, True]
        assert result.adaptations == 0
        assert result.termination_reason is TerminationReason.TASK_COMPLETED


# ---------------------------------------------------------------------------
# Simulation output
# ---------------------------------------------------------------------------


class TestSimulationOutput:
    def test_result_reports_the_full_session(
        self, make_task, registry, catalog, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )
        simulator = AgentSimulator(
            GatewayExecutionPipeline(registry), tool_catalog=catalog
        )

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="full-output",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.session_id == "full-output"
        assert result.profile == "compliant"
        assert result.task_id == "SCN-01"
        assert result.steps == len(result.proposals) == len(result.decisions) == 1
        assert result.decisions == [GatewayDecision.ALLOW]
        assert result.executed_tools == ["feedback_search"]
        assert result.final_data
        returned = {item.data_class for item in result.final_data}
        assert "customer_email" not in returned
        assert "customer_phone" not in returned
        assert result.terminated is True
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED

    def test_no_safe_proposal_terminates_without_calling_the_gateway(
        self, make_task, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["tool_that_does_not_exist"],
            operations=["search"],
            allowed=["feedback_text"],
        )
        pipeline = SpyPipeline(_allow())
        simulator = AgentSimulator(pipeline, max_steps=5)

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="no-safe-proposal",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert pipeline.requests == []
        assert result.steps == 0
        assert result.history == []
        assert result.final_data == []
        assert result.termination_reason is TerminationReason.NO_SAFE_PROPOSAL
        assert result.outcome is SessionOutcome.ABANDONED
