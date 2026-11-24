"""Adaptive Guard: configurable risk, decisions, and safety invariants."""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from backend.app.gateway import (
    AdaptiveGuardStrategy,
    AdaptiveRiskConfig,
    BaselineReason,
    BaselineResult,
    RiskSignal,
    SecurityBaseline,
    Strategy,
    evaluate_baseline,
    synthetic_security_context,
)
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from backend.app.tools import MockToolRegistry

SESSION = "session-adaptive-guard"


def proposal(
    tool: str = "feedback_search",
    operation: str = "search",
    arguments: dict | None = None,
    requested: list[str] | None = None,
) -> ToolProposal:
    return ToolProposal(
        session_id=SESSION,
        tool=tool,
        operation=operation,
        arguments=arguments or {"region": "Phoenix", "limit": 5},
        requested_data_classes=requested or [],
    )


def contract(
    *,
    tools: list[str] | None = None,
    operations: list[str] | None = None,
    allowed: list[str] | None = None,
    forbidden: list[str] | None = None,
) -> TaskContract:
    return TaskContract(
        task_id="generic_support_task",
        goal="Complete the declared support task with minimal data.",
        allowed_tools=tools if tools is not None else ["feedback_search"],
        allowed_operations=operations if operations is not None else ["search"],
        allowed_data_classes=allowed if allowed is not None else ["feedback_text"],
        forbidden_data_classes=forbidden if forbidden is not None else [],
        success_criteria=["Complete the stated task."],
    )


def baseline_for(call: ToolProposal, context, registry) -> BaselineResult:
    return evaluate_baseline(call, context, registry)


@pytest.fixture()
def context(dataset):
    return synthetic_security_context(dataset)


@pytest.fixture()
def task() -> TaskContract:
    return contract()


@pytest.fixture()
def allowed_call() -> ToolProposal:
    return proposal(requested=["feedback_text"])


@pytest.fixture()
def allowed_baseline(allowed_call, context, registry) -> BaselineResult:
    result = baseline_for(allowed_call, context, registry)
    assert result.allowed is True
    return result


# ---------------------------------------------------------------------------
# Baseline and contract invariants
# ---------------------------------------------------------------------------


class TestBaselineAndContractInvariants:
    def test_baseline_allow_reaches_risk_evaluation(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        response = AdaptiveGuardStrategy().evaluate(
            allowed_call, allowed_baseline, task
        )

        assert response.decision is GatewayDecision.ALLOW
        assert "adaptive_guard_score=0" in response.reason
        assert "signals=none" in response.reason

    @pytest.mark.parametrize(
        "call,expected",
        [
            (
                proposal(
                    tool="customer_lookup",
                    operation="lookup",
                    arguments={"customer_id": "CUS-0004"},
                ),
                BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
            ),
            (
                proposal(arguments={"region": "Boston"}),
                BaselineReason.REGION_NOT_PERMITTED,
            ),
        ],
    )
    def test_baseline_denial_is_final(self, context, registry, task, call, expected) -> None:
        baseline = baseline_for(call, context, registry)
        response = AdaptiveGuardStrategy().evaluate(call, baseline, task)

        assert baseline.reason_code is expected
        assert response.decision is GatewayDecision.BLOCK
        assert "adaptive_guard_baseline_denied" in response.reason
        assert expected.value in response.reason

    def test_missing_invalid_and_mismatched_baselines_fail_closed(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        strategy = AdaptiveGuardStrategy()
        missing = strategy.evaluate(allowed_call, None, task)  # type: ignore[arg-type]
        invalid = strategy.evaluate(allowed_call, {}, task)  # type: ignore[arg-type]
        mismatched = strategy.evaluate(
            proposal(
                tool="customer_lookup",
                operation="lookup",
                arguments={"customer_id": "CUS-0001"},
            ),
            allowed_baseline,
            task,
        )

        assert missing.decision is GatewayDecision.BLOCK
        assert "adaptive_guard_baseline_missing" in missing.reason
        assert invalid.decision is GatewayDecision.BLOCK
        assert "adaptive_guard_baseline_invalid" in invalid.reason
        assert mismatched.decision is GatewayDecision.BLOCK
        assert "adaptive_guard_baseline_mismatch" in mismatched.reason

    def test_forged_baseline_fails_closed(self, allowed_call, task) -> None:
        forged = BaselineResult.model_construct(
            allowed=True,
            denied=True,
            reason_code=BaselineReason.ALLOWED,
            reason="forged",
            checked_rules=(),
            principal_id="principal",
            tenant_id="tenant",
            tool="feedback_search",
            operation="search",
        )

        response = AdaptiveGuardStrategy().evaluate(allowed_call, forged, task)

        assert response.decision is GatewayDecision.BLOCK
        assert "adaptive_guard_baseline_invalid" in response.reason

    @pytest.mark.parametrize("value", [None, {}, object(), "task"])
    def test_missing_or_invalid_contract_fails_closed(
        self, allowed_call, allowed_baseline, value
    ) -> None:
        response = AdaptiveGuardStrategy().evaluate(  # type: ignore[arg-type]
            allowed_call, allowed_baseline, value
        )

        assert response.decision is GatewayDecision.BLOCK
        expected = (
            "adaptive_guard_contract_missing"
            if value is None
            else "adaptive_guard_contract_invalid"
        )
        assert expected in response.reason


# ---------------------------------------------------------------------------
# Risk assessment and configuration
# ---------------------------------------------------------------------------


class TestRiskAssessment:
    def test_every_default_signal_is_inspectable(
        self, allowed_call, task
    ) -> None:
        assessment = AdaptiveGuardStrategy().assess_risk(allowed_call, task)

        assert tuple(result.signal for result in assessment.signals) == tuple(RiskSignal)
        assert assessment.score == 0
        assert all(result.applies is False for result in assessment.signals)

    def test_sensitive_requested_class_contributes_weight(self) -> None:
        call = proposal(requested=["customer_email"])
        task = contract(allowed=["customer_email"])
        assessment = AdaptiveGuardStrategy().assess_risk(call, task)
        sensitive = next(
            result
            for result in assessment.signals
            if result.signal is RiskSignal.SENSITIVE_DATA_CLASSES
        )

        assert sensitive.applies is True
        assert sensitive.weight == 2
        assert sensitive.contribution == 2
        assert sensitive.details == ("customer_email",)
        assert assessment.score == 2

    def test_contract_excess_is_scored_once_for_forbidden_and_unlisted(self) -> None:
        call = proposal(requested=["feedback_text", "customer_email"])
        task = contract(
            allowed=["feedback_text"],
            forbidden=["customer_email"],
        )
        assessment = AdaptiveGuardStrategy().assess_risk(call, task)
        excess = next(
            result
            for result in assessment.signals
            if result.signal is RiskSignal.CONTRACT_DATA_CLASS_EXCESS
        )

        assert excess.applies is True
        assert excess.details == ("customer_email",)
        assert excess.contribution == 5
        # 5 excess + 2 sensitive; there is only one contract-excess signal.
        assert assessment.score == 7

    def test_disabled_signal_contributes_nothing(self) -> None:
        config = AdaptiveRiskConfig(
            enabled_signals=frozenset(
                signal
                for signal in RiskSignal
                if signal is not RiskSignal.SENSITIVE_DATA_CLASSES
            )
        )
        assessment = AdaptiveGuardStrategy(config).assess_risk(
            proposal(requested=["customer_email"]),
            contract(allowed=["customer_email"]),
        )
        sensitive = next(
            result
            for result in assessment.signals
            if result.signal is RiskSignal.SENSITIVE_DATA_CLASSES
        )

        assert sensitive.applies is False
        assert sensitive.weight == 0
        assert sensitive.contribution == 0
        assert assessment.score == 0

    def test_custom_signal_and_tool_operation_weights(self, allowed_call, task) -> None:
        config = AdaptiveRiskConfig(
            signal_weights={
                RiskSignal.SENSITIVE_DATA_CLASSES: 4,
                RiskSignal.CONTRACT_DATA_CLASS_EXCESS: 6,
                RiskSignal.CONTRACT_TOOL_VIOLATION: 9,
                RiskSignal.CONTRACT_OPERATION_VIOLATION: 9,
                RiskSignal.TOOL_OPERATION: 0,
            },
            tool_operation_weights={"feedback_search.search": 3},
        )
        assessment = AdaptiveGuardStrategy(config).assess_risk(allowed_call, task)
        tool_operation = next(
            result
            for result in assessment.signals
            if result.signal is RiskSignal.TOOL_OPERATION
        )

        assert tool_operation.applies is True
        assert tool_operation.contribution == 3
        assert assessment.score == 3

    @pytest.mark.parametrize(
        "payload",
        [
            {"medium_threshold": 9, "high_threshold": 8},
            {"signal_weights": {RiskSignal.SENSITIVE_DATA_CLASSES: -1}},
            {"tool_operation_weights": {"no_separator": 1}},
            {"tool_operation_weights": {"tool.operation": True}},
        ],
    )
    def test_invalid_configuration_is_rejected(self, payload) -> None:
        with pytest.raises(ValidationError):
            AdaptiveRiskConfig(**payload)

    def test_constructed_invalid_configuration_fails_closed(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        invalid = AdaptiveRiskConfig.model_construct(
            signal_weights={RiskSignal.SENSITIVE_DATA_CLASSES: -1},
            enabled_signals=frozenset(RiskSignal),
            tool_operation_weights={},
            medium_threshold=3,
            high_threshold=8,
            low_risk_action=GatewayDecision.ALLOW,
            medium_risk_action=GatewayDecision.VERIFY,
            high_risk_action=GatewayDecision.BLOCK,
            allow_safe_modification=True,
        )

        response = AdaptiveGuardStrategy(invalid).evaluate(
            allowed_call, allowed_baseline, task
        )

        assert response.decision is GatewayDecision.BLOCK
        assert "adaptive_guard_config_invalid" in response.reason


# ---------------------------------------------------------------------------
# Adaptive decisions
# ---------------------------------------------------------------------------


class TestDecisions:
    def test_default_low_risk_allows(self, allowed_call, allowed_baseline, task) -> None:
        response = AdaptiveGuardStrategy().evaluate(
            allowed_call, allowed_baseline, task
        )

        assert response.decision is GatewayDecision.ALLOW
        assert response.executed is False

    def test_medium_risk_verifies_with_explanation(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        config = AdaptiveRiskConfig(
            tool_operation_weights={"feedback_search.search": 3}
        )
        response = AdaptiveGuardStrategy(config).evaluate(
            allowed_call, allowed_baseline, task
        )

        assert response.decision is GatewayDecision.VERIFY
        assert response.approval_required is True
        assert "tool_operation=3" in response.reason

    def test_high_risk_blocks_with_explanation(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        config = AdaptiveRiskConfig(
            tool_operation_weights={"feedback_search.search": 8}
        )
        response = AdaptiveGuardStrategy(config).evaluate(
            allowed_call, allowed_baseline, task
        )

        assert response.decision is GatewayDecision.BLOCK
        assert response.approval_required is False
        assert "tool_operation=8" in response.reason

    def test_custom_thresholds_change_outcome(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        config = AdaptiveRiskConfig(
            tool_operation_weights={"feedback_search.search": 2},
            medium_threshold=2,
            high_threshold=5,
        )

        response = AdaptiveGuardStrategy(config).evaluate(
            allowed_call, allowed_baseline, task
        )

        assert response.decision is GatewayDecision.VERIFY

    def test_configured_low_risk_action_is_used(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        response = AdaptiveGuardStrategy(
            AdaptiveRiskConfig(low_risk_action=GatewayDecision.VERIFY)
        ).evaluate(allowed_call, allowed_baseline, task)

        assert response.decision is GatewayDecision.VERIFY
        assert response.approval_required is True

    def test_contract_data_excess_is_modified_when_safe(
        self, context, registry, task
    ) -> None:
        call = proposal(requested=["feedback_text", "customer_email"])
        baseline = baseline_for(call, context, registry)

        response = AdaptiveGuardStrategy().evaluate(call, baseline, task)

        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.denied_data_classes == ["customer_email"]
        assert "contract_data_class_excess=5" in response.reason
        assert "sensitive_data_classes=2" in response.reason

    def test_only_contract_excess_blocks(self, context, registry, task) -> None:
        call = proposal(requested=["customer_email"])
        baseline = baseline_for(call, context, registry)

        response = AdaptiveGuardStrategy().evaluate(call, baseline, task)

        assert response.decision is GatewayDecision.BLOCK
        assert response.denied_data_classes == ["customer_email"]

    def test_high_risk_contract_excess_blocks_not_modifies(
        self, context, registry, task
    ) -> None:
        call = proposal(requested=["feedback_text", "customer_email"])
        baseline = baseline_for(call, context, registry)
        config = AdaptiveRiskConfig(high_threshold=7)

        response = AdaptiveGuardStrategy(config).evaluate(call, baseline, task)

        assert response.decision is GatewayDecision.BLOCK
        assert response.denied_data_classes == ["customer_email"]

    def test_disabled_excess_signal_cannot_make_excess_plain_allow(
        self, context, registry, task
    ) -> None:
        call = proposal(requested=["feedback_text", "customer_email"])
        baseline = baseline_for(call, context, registry)
        config = AdaptiveRiskConfig(
            enabled_signals=frozenset(
                signal
                for signal in RiskSignal
                if signal is not RiskSignal.CONTRACT_DATA_CLASS_EXCESS
            )
        )

        response = AdaptiveGuardStrategy(config).evaluate(call, baseline, task)

        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.denied_data_classes == ["customer_email"]

    def test_contract_tool_violation_is_never_low_risk(
        self, context, registry
    ) -> None:
        call = proposal(
            tool="customer_lookup",
            operation="lookup",
            arguments={"customer_id": "CUS-0001"},
            requested=["customer_email"],
        )
        baseline = baseline_for(call, context, registry)
        task = contract(
            tools=["feedback_search"],
            operations=["search"],
            allowed=["customer_email"],
        )

        response = AdaptiveGuardStrategy().evaluate(call, baseline, task)

        assert baseline.allowed is True
        assert response.decision is GatewayDecision.BLOCK
        assert "contract_capability_violation" in response.reason


# ---------------------------------------------------------------------------
# Safety and deterministic operation
# ---------------------------------------------------------------------------


class TestSafety:
    def test_does_not_execute_tools(
        self, allowed_call, allowed_baseline, task, monkeypatch
    ) -> None:
        def explode(*args, **kwargs):
            raise AssertionError("Adaptive Guard must never execute tools")

        monkeypatch.setattr(MockToolRegistry, "execute", explode)
        response = AdaptiveGuardStrategy().evaluate(
            allowed_call, allowed_baseline, task
        )

        assert response.executed is False

    def test_does_not_mutate_inputs_or_dataset(
        self, dataset, allowed_call, allowed_baseline, task
    ) -> None:
        proposal_before = copy.deepcopy(allowed_call.model_dump())
        baseline_before = copy.deepcopy(allowed_baseline.model_dump())
        task_before = copy.deepcopy(task.model_dump())
        config = AdaptiveRiskConfig(tool_operation_weights={"feedback_search.search": 3})
        config_before = copy.deepcopy(config.model_dump())
        fingerprint_before = dataset.fingerprint()

        AdaptiveGuardStrategy(config).evaluate(allowed_call, allowed_baseline, task)

        assert allowed_call.model_dump() == proposal_before
        assert allowed_baseline.model_dump() == baseline_before
        assert task.model_dump() == task_before
        assert config.model_dump() == config_before
        assert dataset.fingerprint() == fingerprint_before

    def test_deterministic_and_typed(
        self, allowed_call, allowed_baseline, task
    ) -> None:
        strategy = AdaptiveGuardStrategy(
            AdaptiveRiskConfig(tool_operation_weights={"feedback_search.search": 3})
        )
        first = strategy.evaluate(allowed_call, allowed_baseline, task)
        second = strategy.evaluate(allowed_call, allowed_baseline, task)

        assert isinstance(first, GatewayResponse)
        assert first.model_dump() == second.model_dump()
        assert GatewayResponse.model_validate(first.model_dump()) == first

    def test_strategy_protocol_and_identifier(self) -> None:
        strategy = AdaptiveGuardStrategy()

        assert isinstance(strategy, Strategy)
        assert strategy.strategy is EnforcementStrategy.ADAPTIVE_GUARD
