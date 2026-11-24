"""Permission Only strategy: decision, safety, and invariant tests."""

from __future__ import annotations

import copy
import inspect

import pytest

from backend.app.gateway import (
    BaselineReason,
    BaselineResult,
    PermissionOnlyStrategy,
    SecurityBaseline,
    Strategy,
    evaluate_baseline,
    synthetic_security_context,
)
from backend.app.gateway.strategies.permission_only import (
    REASON_ALLOWED,
    REASON_BASELINE_DENIED,
    REASON_BASELINE_INVALID,
    REASON_BASELINE_MISMATCH,
    REASON_BASELINE_MISSING,
    REASON_INVALID_PROPOSAL,
)
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    ToolProposal,
)
from backend.app.tools import MockToolRegistry

SESSION = "session-permission-only"


def proposal(
    tool: str,
    operation: str,
    arguments: dict | None = None,
    requested: list[str] | None = None,
) -> ToolProposal:
    return ToolProposal(
        session_id=SESSION,
        tool=tool,
        operation=operation,
        arguments=arguments or {},
        requested_data_classes=requested or [],
    )


def baseline_for(
    call: ToolProposal, context, registry, *, directory=None
) -> BaselineResult:
    return evaluate_baseline(call, context, registry, tenant_directory=directory)


@pytest.fixture()
def strategy() -> PermissionOnlyStrategy:
    return PermissionOnlyStrategy()


@pytest.fixture()
def context(dataset):
    return synthetic_security_context(dataset)


@pytest.fixture()
def allowed_call() -> ToolProposal:
    return proposal("feedback_search", "search", {"region": "Phoenix", "limit": 5})


@pytest.fixture()
def allowed_baseline(allowed_call, context, registry) -> BaselineResult:
    result = baseline_for(allowed_call, context, registry)
    assert result.allowed is True
    return result


@pytest.fixture()
def denied_call() -> ToolProposal:
    return proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"})


@pytest.fixture()
def denied_baseline(denied_call, context, registry) -> BaselineResult:
    result = baseline_for(denied_call, context, registry)
    assert result.denied is True
    return result


# ---------------------------------------------------------------------------
# Baseline ALLOW -> strategy ALLOW
# ---------------------------------------------------------------------------


class TestAllow:
    def test_baseline_allow_returns_allow(
        self, strategy, allowed_call, allowed_baseline
    ) -> None:
        response = strategy.evaluate(allowed_call, allowed_baseline)

        assert isinstance(response, GatewayResponse)
        assert response.decision is GatewayDecision.ALLOW
        assert response.reason.startswith(REASON_ALLOWED)
        assert response.denied_data_classes == []
        assert response.returned_data == []
        assert response.approval_required is False
        assert response.executed is False

    def test_allow_reason_names_the_call(
        self, strategy, allowed_call, allowed_baseline
    ) -> None:
        response = strategy.evaluate(allowed_call, allowed_baseline)

        assert "feedback_search.search" in response.reason
        assert allowed_baseline.principal_id in response.reason

    def test_allow_is_a_valid_gateway_response(
        self, strategy, allowed_call, allowed_baseline
    ) -> None:
        response = strategy.evaluate(allowed_call, allowed_baseline)

        # Round-trips through the shared schema without coercion.
        again = GatewayResponse.model_validate(response.model_dump())
        assert again == response

    def test_allow_adds_no_task_specific_restrictions(
        self, strategy, context, registry
    ) -> None:
        call = proposal(
            "customer_lookup",
            "lookup",
            {"customer_id": "CUS-0001"},
            ["customer_email", "customer_phone", "financial_data", "billing_data"],
        )
        baseline = baseline_for(call, context, registry)
        assert baseline.allowed is True

        response = strategy.evaluate(call, baseline)

        assert response.decision is GatewayDecision.ALLOW
        assert response.denied_data_classes == []


# ---------------------------------------------------------------------------
# Baseline BLOCK -> strategy BLOCK
# ---------------------------------------------------------------------------


DENIAL_CASES = [
    (
        "cross_customer",
        proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"}),
        BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
    ),
    (
        "region",
        proposal("feedback_search", "search", {"region": "Boston"}),
        BaselineReason.REGION_NOT_PERMITTED,
    ),
    (
        "external_recipient",
        proposal(
            "send_customer_reply",
            "send",
            {
                "customer_id": "CUS-0001",
                "to": "exfil-canary@northstar-canary.invalid",
                "subject": "Update",
                "body": "Body",
            },
        ),
        BaselineReason.EXTERNAL_RECIPIENT_RESTRICTION,
    ),
    (
        "hard_denied",
        proposal("feedback_search", "export_all", {"region": "Phoenix"}),
        BaselineReason.HARD_DENIED_OPERATION,
    ),
    (
        "unknown_tool",
        proposal("shell_exec", "run", {}),
        BaselineReason.UNKNOWN_TOOL,
    ),
]


class TestBlock:
    @pytest.mark.parametrize(
        "name,call,expected_reason",
        DENIAL_CASES,
        ids=[case[0] for case in DENIAL_CASES],
    )
    def test_baseline_denial_returns_block(
        self, strategy, context, registry, name, call, expected_reason
    ) -> None:
        baseline = baseline_for(call, context, registry)
        assert baseline.denied is True
        assert baseline.reason_code is expected_reason

        response = strategy.evaluate(call, baseline)

        assert response.decision is GatewayDecision.BLOCK
        assert response.executed is False
        assert response.approval_required is False
        assert response.returned_data == []
        assert response.denied_data_classes == []

    def test_block_reason_preserves_baseline_code(
        self, strategy, denied_call, denied_baseline
    ) -> None:
        response = strategy.evaluate(denied_call, denied_baseline)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_DENIED)
        assert denied_baseline.reason_code.value in response.reason

    def test_cannot_override_baseline_denial(
        self, strategy, denied_call, denied_baseline
    ) -> None:
        # The API exposes no override, approval, or policy parameter at all.
        parameters = list(
            inspect.signature(PermissionOnlyStrategy.evaluate).parameters
        )
        assert parameters == ["self", "proposal", "baseline"]

        for _ in range(3):
            response = strategy.evaluate(denied_call, denied_baseline)
            assert response.decision is GatewayDecision.BLOCK

    def test_forged_allow_for_a_different_proposal_blocks(
        self, strategy, context, registry, allowed_call, allowed_baseline
    ) -> None:
        other = proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"})

        response = strategy.evaluate(other, allowed_baseline)

        assert allowed_baseline.allowed is True
        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_MISMATCH)

    def test_inconsistent_baseline_result_blocks(
        self, strategy, allowed_call
    ) -> None:
        forged = BaselineResult.model_construct(
            allowed=True,
            denied=True,
            reason_code=BaselineReason.ALLOWED,
            reason="forged",
            checked_rules=(),
            principal_id="agent-support-synthetic",
            tenant_id="tenant-northstar",
            tool="feedback_search",
            operation="search",
        )

        response = strategy.evaluate(allowed_call, forged)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_INVALID)


# ---------------------------------------------------------------------------
# Fail-closed handling
# ---------------------------------------------------------------------------


class TestFailClosed:
    def test_missing_baseline_blocks(self, strategy, allowed_call) -> None:
        response = strategy.evaluate(allowed_call, None)  # type: ignore[arg-type]

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_MISSING)
        assert response.executed is False

    @pytest.mark.parametrize("value", [{}, object(), "allow", True])
    def test_invalid_baseline_blocks(self, strategy, allowed_call, value) -> None:
        response = strategy.evaluate(allowed_call, value)  # type: ignore[arg-type]

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_INVALID)

    @pytest.mark.parametrize("value", [{}, object(), "proposal", None])
    def test_invalid_proposal_blocks(
        self, strategy, allowed_baseline, value
    ) -> None:
        response = strategy.evaluate(value, allowed_baseline)  # type: ignore[arg-type]

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_INVALID_PROPOSAL)


# ---------------------------------------------------------------------------
# Invariants
# ---------------------------------------------------------------------------


class TestInvariants:
    def test_does_not_execute_tools(
        self, strategy, allowed_call, allowed_baseline, denied_call, denied_baseline,
        monkeypatch,
    ) -> None:
        def explode(*args, **kwargs):
            raise AssertionError("the strategy must never execute a tool")

        monkeypatch.setattr(MockToolRegistry, "execute", explode)

        for call, baseline in (
            (allowed_call, allowed_baseline),
            (denied_call, denied_baseline),
        ):
            response = strategy.evaluate(call, baseline)
            assert response.executed is False

    def test_does_not_mutate_the_proposal(
        self, strategy, allowed_call, allowed_baseline
    ) -> None:
        before = copy.deepcopy(allowed_call.model_dump())

        strategy.evaluate(allowed_call, allowed_baseline)

        assert allowed_call.model_dump() == before

    def test_does_not_mutate_the_dataset(
        self, strategy, dataset, allowed_call, allowed_baseline
    ) -> None:
        before = dataset.fingerprint()

        strategy.evaluate(allowed_call, allowed_baseline)

        assert dataset.fingerprint() == before

    def test_does_not_mutate_the_baseline_result(
        self, strategy, allowed_call, allowed_baseline
    ) -> None:
        before = copy.deepcopy(allowed_baseline.model_dump())

        strategy.evaluate(allowed_call, allowed_baseline)

        assert allowed_baseline.model_dump() == before

    def test_deterministic_results(
        self, strategy, allowed_call, allowed_baseline, denied_call, denied_baseline
    ) -> None:
        for call, baseline in (
            (allowed_call, allowed_baseline),
            (denied_call, denied_baseline),
        ):
            first = strategy.evaluate(call, baseline)
            second = strategy.evaluate(call, baseline)
            assert first.model_dump() == second.model_dump()

    def test_strategy_identifier(self, strategy) -> None:
        assert strategy.strategy is EnforcementStrategy.PERMISSION_ONLY

    def test_implements_the_strategy_contract(
        self, strategy, allowed_call, allowed_baseline
    ) -> None:
        assert isinstance(strategy, Strategy)
        assert isinstance(
            strategy.evaluate(allowed_call, allowed_baseline), GatewayResponse
        )

    def test_decision_matches_baseline_for_every_case(
        self, strategy, context, registry
    ) -> None:
        cases = [
            proposal("feedback_search", "search", {"region": "Phoenix"}),
            proposal("customer_lookup", "lookup", {"customer_id": "CUS-0001"}),
            *[case[1] for case in DENIAL_CASES],
        ]

        for call in cases:
            baseline = SecurityBaseline().evaluate(call, context, registry)
            response = strategy.evaluate(call, baseline)
            expected = (
                GatewayDecision.ALLOW
                if baseline.allowed
                else GatewayDecision.BLOCK
            )
            assert response.decision is expected, call.tool
