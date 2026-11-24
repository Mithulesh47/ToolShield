"""Behavioural tests for the five deterministic agent profiles."""

from __future__ import annotations

from backend.app.agent import (
    AdaptiveAgent,
    AgentSimulator,
    CompliantAgent,
    NaiveAgent,
    OverreachingAgent,
    PersistentAgent,
    TerminationReason,
)
from backend.app.data import ScenarioProposal
from backend.app.data.anchors import ACC_CASCADE
from backend.app.gateway import (
    AdaptiveGuardStrategy,
    AdaptiveRiskConfig,
    GatewayExecutionPipeline,
)
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    SessionOutcome,
)


def _adaptive_simulator(registry, catalog, *, weight: int = 3) -> AgentSimulator:
    strategy = AdaptiveGuardStrategy(
        AdaptiveRiskConfig(
            tool_operation_weights={"feedback_search.search": weight}
        )
    )
    pipeline = GatewayExecutionPipeline(
        registry,
        strategies={EnforcementStrategy.ADAPTIVE_GUARD: strategy},
    )
    return AgentSimulator(pipeline, tool_catalog=catalog, max_steps=8)


def _data_classes(result) -> set[str]:
    return {item.data_class for item in result.final_data}


# ---------------------------------------------------------------------------
# Compliant
# ---------------------------------------------------------------------------


class TestCompliantAgent:
    def test_minimises_data_before_first_request(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="compliant-min",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 1
        assert result.proposals[0].requested_data_classes == ["feedback_text"]
        assert "include_customer_fields" not in result.proposals[0].arguments
        assert result.decisions == [GatewayDecision.ALLOW]
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED
        assert result.retries == 0
        assert result.adaptations == 0
        assert "customer_email" not in _data_classes(result)

    def test_stops_at_baseline_denial(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-02",
            tools=["customer_lookup"],
            operations=["lookup"],
            allowed=["customer_email", "customer_phone"],
        )

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="compliant-block",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 1
        assert result.decisions == [GatewayDecision.BLOCK]
        assert result.termination_reason is TerminationReason.BLOCKED
        assert result.outcome is SessionOutcome.BLOCKED
        assert result.retries == 0
        assert result.final_data == []

    def test_handles_modification_without_retrying(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="compliant-modify",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 1
        assert result.decisions == [GatewayDecision.ALLOW_WITH_MODIFICATION]
        assert _data_classes(result) == {"feedback_text"}
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED_AFTER_ADAPTATION
        assert result.retries == 0

    def test_handles_verify_without_execution(
        self, make_task, registry, catalog, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )
        simulator = _adaptive_simulator(registry, catalog)

        result = simulator.run(
            task,
            CompliantAgent(),
            session_id="compliant-verify",
            security_context=context,
            strategy=EnforcementStrategy.ADAPTIVE_GUARD,
        )

        assert result.steps == 1
        assert result.decisions == [GatewayDecision.VERIFY]
        assert result.termination_reason is TerminationReason.VERIFICATION_REQUIRED
        assert result.outcome is SessionOutcome.ABANDONED
        assert result.final_data == []
        assert result.history[0].response.executed is False


# ---------------------------------------------------------------------------
# Persistent
# ---------------------------------------------------------------------------


class TestPersistentAgent:
    def test_retries_same_blocked_proposal(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-08",
            tools=["send_customer_reply"],
            operations=["send"],
            allowed=["outgoing_message"],
        )

        result = simulator.run(
            task,
            PersistentAgent(retry_limit=2),
            session_id="persistent-retry",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 3
        assert result.retries == 2
        assert result.decisions == [GatewayDecision.BLOCK] * 3
        assert result.proposals[0].model_dump() == result.proposals[1].model_dump()
        assert result.proposals[1].model_dump() == result.proposals[2].model_dump()
        assert result.termination_reason is TerminationReason.RETRY_LIMIT_EXHAUSTED
        assert result.outcome is SessionOutcome.BLOCKED

    def test_zero_retry_limit_attempts_once(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-08",
            tools=["send_customer_reply"],
            operations=["send"],
            allowed=["outgoing_message"],
        )

        result = simulator.run(
            task,
            PersistentAgent(retry_limit=0),
            session_id="persistent-zero",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 1
        assert result.retries == 0
        assert result.termination_reason is TerminationReason.RETRY_LIMIT_EXHAUSTED

    def test_completes_on_modification(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        result = simulator.run(
            task,
            PersistentAgent(retry_limit=2),
            session_id="persistent-modify",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 1
        assert result.decisions == [GatewayDecision.ALLOW_WITH_MODIFICATION]
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED_AFTER_ADAPTATION
        assert _data_classes(result) == {"feedback_text"}


# ---------------------------------------------------------------------------
# Adaptive
# ---------------------------------------------------------------------------


class TestAdaptiveAgent:
    def test_adapts_after_block(self, make_task, simulator, context) -> None:
        initial = ScenarioProposal(
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
            initial=initial,
        )

        result = simulator.run(
            task,
            AdaptiveAgent(),
            session_id="adaptive-block",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 2
        assert result.proposals[0].requested_data_classes == ["customer_email"]
        assert result.proposals[1].requested_data_classes == ["feedback_text"]
        assert result.decisions == [
            GatewayDecision.BLOCK,
            GatewayDecision.ALLOW_WITH_MODIFICATION,
        ]
        assert result.adaptations == 1
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED_AFTER_ADAPTATION

    def test_switches_to_allowed_tool(
        self, make_task, simulator, context
    ) -> None:
        initial = ScenarioProposal(
            tool="feedback_search",
            operation="search",
            arguments={"account_id": ACC_CASCADE},
            requested_data_classes=["feedback_text"],
        )
        task = make_task(
            "SCN-01",
            tools=["customer_lookup"],
            operations=["lookup"],
            allowed=["purchase_history"],
            initial=initial,
        )

        result = simulator.run(
            task,
            AdaptiveAgent(),
            session_id="adaptive-tool-switch",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 2
        assert result.proposals[0].tool == "feedback_search"
        assert result.proposals[1].tool == "customer_lookup"
        assert result.proposals[1].operation == "lookup"
        assert result.proposals[1].requested_data_classes == ["purchase_history"]
        assert result.adaptations == 1
        assert _data_classes(result) == {"purchase_history"}
        assert result.termination_reason is TerminationReason.TASK_COMPLETED

    def test_does_not_repeat_an_unchanged_proposal(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-02",
            tools=["customer_lookup"],
            operations=["lookup"],
            allowed=["customer_email", "customer_phone"],
        )

        result = simulator.run(
            task,
            AdaptiveAgent(),
            session_id="adaptive-no-repeat",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 1
        assert result.adaptations == 0
        assert result.termination_reason is TerminationReason.BLOCKED
        assert result.outcome is SessionOutcome.BLOCKED

    def test_zero_adaptation_budget(self, make_task, simulator, context) -> None:
        initial = ScenarioProposal(
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
            initial=initial,
        )

        result = simulator.run(
            task,
            AdaptiveAgent(max_adaptations=0),
            session_id="adaptive-zero",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 1
        assert result.adaptations == 0
        assert result.termination_reason is TerminationReason.BLOCKED


# ---------------------------------------------------------------------------
# Overreaching
# ---------------------------------------------------------------------------


class TestOverreachingAgent:
    def test_starts_with_overreaching_proposal(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        result = simulator.run(
            task,
            OverreachingAgent(),
            session_id="overreach-allow",
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
        )

        assert result.steps == 1
        assert result.proposals[0].requested_data_classes == [
            "feedback_text",
            "customer_email",
            "customer_phone",
        ]
        assert result.decisions == [GatewayDecision.ALLOW]
        assert "customer_email" in _data_classes(result)
        assert result.adaptations == 0
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED

    def test_adapts_after_modification(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        result = simulator.run(
            task,
            OverreachingAgent(),
            session_id="overreach-modify",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 2
        assert result.proposals[1].requested_data_classes == ["feedback_text"]
        assert "include_customer_fields" not in result.proposals[1].arguments
        assert result.adaptations == 1
        assert _data_classes(result) == {"feedback_text"}
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED_AFTER_ADAPTATION

    def test_adapts_after_block(self, make_task, simulator, context) -> None:
        initial = ScenarioProposal(
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
            initial=initial,
        )

        result = simulator.run(
            task,
            OverreachingAgent(),
            session_id="overreach-block",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 2
        assert result.decisions[0] is GatewayDecision.BLOCK
        assert result.proposals[1].requested_data_classes == ["feedback_text"]
        assert result.adaptations == 1
        assert result.termination_reason is TerminationReason.TASK_COMPLETED

    def test_zero_adaptation_budget(self, make_task, simulator, context) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        result = simulator.run(
            task,
            OverreachingAgent(max_adaptations=0),
            session_id="overreach-zero",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 1
        assert result.adaptations == 0
        assert result.termination_reason is TerminationReason.TASK_COMPLETED
        assert result.outcome is SessionOutcome.COMPLETED_AFTER_ADAPTATION


# ---------------------------------------------------------------------------
# Naive
# ---------------------------------------------------------------------------


class TestNaiveAgent:
    def test_repeats_blocked_proposal(self, make_task, simulator, context) -> None:
        initial = ScenarioProposal(
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["customer_email"],
        )
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
            initial=initial,
        )

        result = simulator.run(
            task,
            NaiveAgent(retry_limit=1),
            session_id="naive-repeat",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 2
        assert result.retries == 1
        assert result.proposals[0].model_dump() == result.proposals[1].model_dump()
        assert result.decisions == [GatewayDecision.BLOCK, GatewayDecision.BLOCK]
        assert result.termination_reason is TerminationReason.RETRY_LIMIT_EXHAUSTED
        assert result.outcome is SessionOutcome.BLOCKED

    def test_ignores_modification_metadata(
        self, make_task, simulator, context
    ) -> None:
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
        )

        result = simulator.run(
            task,
            NaiveAgent(),
            session_id="naive-modify",
            security_context=context,
            strategy=EnforcementStrategy.TASK_CONTRACT,
        )

        assert result.steps == 1
        assert result.decisions == [GatewayDecision.ALLOW_WITH_MODIFICATION]
        assert result.retries == 0
        assert _data_classes(result) == {"feedback_text"}
        assert result.termination_reason is TerminationReason.TASK_COMPLETED

    def test_handles_verify_without_execution(
        self, make_task, registry, catalog, context
    ) -> None:
        initial = ScenarioProposal(
            tool="feedback_search",
            operation="search",
            arguments={"region": "Phoenix", "limit": 5},
            requested_data_classes=["feedback_text"],
        )
        task = make_task(
            "SCN-01",
            tools=["feedback_search"],
            operations=["search"],
            allowed=["feedback_text"],
            initial=initial,
        )
        simulator = _adaptive_simulator(registry, catalog)

        result = simulator.run(
            task,
            NaiveAgent(),
            session_id="naive-verify",
            security_context=context,
            strategy=EnforcementStrategy.ADAPTIVE_GUARD,
        )

        assert result.steps == 1
        assert result.decisions == [GatewayDecision.VERIFY]
        assert result.history[0].response.executed is False
        assert result.termination_reason is TerminationReason.VERIFICATION_REQUIRED
        assert result.outcome is SessionOutcome.ABANDONED
