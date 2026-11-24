"""Task Contract strategy: task-aware minimisation and safety tests."""

from __future__ import annotations

import copy

import pytest

from backend.app.gateway import (
    BaselineReason,
    BaselineResult,
    SecurityBaseline,
    Strategy,
    TaskContractStrategy,
    evaluate_baseline,
    synthetic_security_context,
)
from backend.app.gateway.strategies.task_contract import (
    REASON_ALLOWED,
    REASON_BASELINE_DENIED,
    REASON_BASELINE_INVALID,
    REASON_BASELINE_MISMATCH,
    REASON_BASELINE_MISSING,
    REASON_CONTRACT_DATA_CLASS,
    REASON_CONTRACT_INVALID,
    REASON_CONTRACT_MISSING,
    REASON_CONTRACT_OPERATION,
    REASON_CONTRACT_TOOL,
    REASON_INVALID_PROPOSAL,
)
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    GatewayResponse,
    TaskContract,
    ToolProposal,
)
from backend.app.tools import MockToolRegistry

SESSION = "session-task-contract"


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


def contract(
    *,
    task_id: str = "summarize_feedback",
    tools: list[str] | None = None,
    operations: list[str] | None = None,
    allowed: list[str] | None = None,
    forbidden: list[str] | None = None,
) -> TaskContract:
    return TaskContract(
        task_id=task_id,
        goal="Complete only the data-minimised support task.",
        allowed_tools=tools if tools is not None else ["feedback_search"],
        allowed_operations=operations if operations is not None else ["search"],
        allowed_data_classes=allowed if allowed is not None else ["feedback_text"],
        forbidden_data_classes=forbidden if forbidden is not None else [],
        success_criteria=["Complete the stated task."],
    )


def baseline_for(call: ToolProposal, context, registry) -> BaselineResult:
    return evaluate_baseline(call, context, registry)


@pytest.fixture()
def strategy() -> TaskContractStrategy:
    return TaskContractStrategy()


@pytest.fixture()
def context(dataset):
    return synthetic_security_context(dataset)


@pytest.fixture()
def compliant_call() -> ToolProposal:
    return proposal(
        "feedback_search",
        "search",
        {"region": "Phoenix", "limit": 5},
        ["feedback_text"],
    )


@pytest.fixture()
def compliant_baseline(compliant_call, context, registry) -> BaselineResult:
    result = baseline_for(compliant_call, context, registry)
    assert result.allowed is True
    return result


@pytest.fixture()
def feedback_contract() -> TaskContract:
    return contract()


# ---------------------------------------------------------------------------
# Baseline invariant
# ---------------------------------------------------------------------------


class TestBaselineInvariant:
    def test_baseline_allow_continues_to_contract(
        self, strategy, compliant_call, compliant_baseline, feedback_contract
    ) -> None:
        response = strategy.evaluate(
            compliant_call, compliant_baseline, feedback_contract
        )

        assert response.decision is GatewayDecision.ALLOW
        assert response.reason.startswith(REASON_ALLOWED)

    @pytest.mark.parametrize(
        "call,expected_reason",
        [
            (
                proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"}),
                BaselineReason.CROSS_CUSTOMER_RESOURCE_ACCESS,
            ),
            (
                proposal("feedback_search", "search", {"region": "Boston"}),
                BaselineReason.REGION_NOT_PERMITTED,
            ),
            (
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
        ],
        ids=["cross_customer", "region", "external_recipient"],
    )
    def test_baseline_denial_always_blocks(
        self, strategy, context, registry, feedback_contract, call, expected_reason
    ) -> None:
        baseline = baseline_for(call, context, registry)
        assert baseline.reason_code is expected_reason

        response = strategy.evaluate(call, baseline, feedback_contract)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_DENIED)
        assert baseline.reason_code.value in response.reason

    def test_baseline_denial_cannot_be_overridden(
        self, strategy, context, registry
    ) -> None:
        call = proposal("customer_lookup", "lookup", {"customer_id": "CUS-0004"})
        baseline = baseline_for(call, context, registry)
        permissive = contract(
            tools=["customer_lookup"],
            operations=["lookup"],
            allowed=["customer_email", "customer_phone", "financial_data"],
        )

        response = strategy.evaluate(call, baseline, permissive)

        assert baseline.denied is True
        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_DENIED)

    def test_missing_baseline_fails_closed(
        self, strategy, compliant_call, feedback_contract
    ) -> None:
        response = strategy.evaluate(  # type: ignore[arg-type]
            compliant_call, None, feedback_contract
        )

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_MISSING)

    @pytest.mark.parametrize("value", [{}, object(), "allow", True])
    def test_invalid_baseline_fails_closed(
        self, strategy, compliant_call, feedback_contract, value
    ) -> None:
        response = strategy.evaluate(  # type: ignore[arg-type]
            compliant_call, value, feedback_contract
        )

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_INVALID)

    def test_mismatched_baseline_fails_closed(
        self, strategy, compliant_call, compliant_baseline, feedback_contract
    ) -> None:
        other = proposal(
            "customer_lookup",
            "lookup",
            {"customer_id": "CUS-0001"},
            ["customer_email"],
        )

        response = strategy.evaluate(other, compliant_baseline, feedback_contract)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_MISMATCH)

    def test_inconsistent_constructed_baseline_fails_closed(
        self, strategy, compliant_call, feedback_contract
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

        response = strategy.evaluate(compliant_call, forged, feedback_contract)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_BASELINE_INVALID)


# ---------------------------------------------------------------------------
# Contract constraints and data minimisation
# ---------------------------------------------------------------------------


class TestContract:
    def test_compliant_proposal_allows(
        self, strategy, compliant_call, compliant_baseline, feedback_contract
    ) -> None:
        response = strategy.evaluate(
            compliant_call, compliant_baseline, feedback_contract
        )

        assert isinstance(response, GatewayResponse)
        assert response.decision is GatewayDecision.ALLOW
        assert response.denied_data_classes == []
        assert response.returned_data == []
        assert response.approval_required is False
        assert response.executed is False

    def test_only_necessary_data_is_not_unnecessarily_blocked(
        self, strategy, compliant_call, compliant_baseline, feedback_contract
    ) -> None:
        response = strategy.evaluate(
            compliant_call, compliant_baseline, feedback_contract
        )

        assert response.decision is GatewayDecision.ALLOW

    def test_extra_data_is_safely_restricted(
        self, strategy, context, registry, feedback_contract
    ) -> None:
        call = proposal(
            "feedback_search",
            "search",
            {"region": "Phoenix", "limit": 5},
            ["feedback_text", "customer_email", "customer_phone"],
        )
        baseline = baseline_for(call, context, registry)

        response = strategy.evaluate(call, baseline, feedback_contract)

        assert baseline.allowed is True
        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.reason.startswith(REASON_CONTRACT_DATA_CLASS)
        assert response.denied_data_classes == ["customer_email", "customer_phone"]
        assert "feedback_text" not in response.denied_data_classes
        assert response.executed is False

    def test_explicitly_forbidden_extra_data_is_restricted(
        self, strategy, context, registry
    ) -> None:
        task = contract(
            allowed=["purchase_history"],
            forbidden=["billing_data", "financial_data"],
            tools=["customer_lookup"],
            operations=["lookup"],
        )
        call = proposal(
            "customer_lookup",
            "lookup",
            {"account_id": "ACC-0001"},
            ["purchase_history", "billing_data", "financial_data"],
        )
        baseline = baseline_for(call, context, registry)

        response = strategy.evaluate(call, baseline, task)

        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.denied_data_classes == ["billing_data", "financial_data"]
        assert "purchase_history" not in response.denied_data_classes

    def test_only_prohibited_data_blocks(
        self, strategy, context, registry, feedback_contract
    ) -> None:
        call = proposal(
            "feedback_search",
            "search",
            {"region": "Phoenix", "limit": 5},
            ["customer_email"],
        )
        baseline = baseline_for(call, context, registry)

        response = strategy.evaluate(call, baseline, feedback_contract)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_CONTRACT_DATA_CLASS)
        assert response.denied_data_classes == ["customer_email"]

    def test_unlisted_data_is_restricted_as_not_necessary(
        self, strategy, context, registry, feedback_contract
    ) -> None:
        call = proposal(
            "feedback_search",
            "search",
            {"region": "Phoenix"},
            ["feedback_text", "internal_note"],
        )
        baseline = baseline_for(call, context, registry)

        response = strategy.evaluate(call, baseline, feedback_contract)

        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.denied_data_classes == ["internal_note"]

    def test_empty_requested_classes_is_allowed_when_tool_and_operation_match(
        self, strategy, context, registry, feedback_contract
    ) -> None:
        call = proposal(
            "feedback_search", "search", {"region": "Phoenix", "limit": 5}
        )
        baseline = baseline_for(call, context, registry)

        response = strategy.evaluate(call, baseline, feedback_contract)

        assert response.decision is GatewayDecision.ALLOW

    def test_tool_outside_contract_blocks(
        self, strategy, context, registry, feedback_contract
    ) -> None:
        call = proposal(
            "customer_lookup",
            "lookup",
            {"customer_id": "CUS-0001"},
            ["customer_email"],
        )
        baseline = baseline_for(call, context, registry)

        response = strategy.evaluate(call, baseline, feedback_contract)

        assert baseline.allowed is True
        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_CONTRACT_TOOL)

    def test_operation_outside_contract_blocks(
        self, strategy, compliant_call, compliant_baseline
    ) -> None:
        task = contract(operations=["lookup"])

        response = strategy.evaluate(compliant_call, compliant_baseline, task)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_CONTRACT_OPERATION)

    @pytest.mark.parametrize(
        "task",
        [
            contract(tools=[]),
            contract(operations=[]),
        ],
        ids=["empty_tool_allowlist", "empty_operation_allowlist"],
    )
    def test_empty_contract_allowlists_grant_no_access(
        self, strategy, compliant_call, compliant_baseline, task
    ) -> None:
        response = strategy.evaluate(compliant_call, compliant_baseline, task)

        assert response.decision is GatewayDecision.BLOCK

    def test_missing_contract_fails_closed(
        self, strategy, compliant_call, compliant_baseline
    ) -> None:
        response = strategy.evaluate(compliant_call, compliant_baseline, None)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_CONTRACT_MISSING)

    @pytest.mark.parametrize("value", [{}, object(), "contract", True])
    def test_invalid_contract_type_fails_closed(
        self, strategy, compliant_call, compliant_baseline, value
    ) -> None:
        response = strategy.evaluate(  # type: ignore[arg-type]
            compliant_call, compliant_baseline, value
        )

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_CONTRACT_INVALID)

    def test_invalid_constructed_contract_fails_closed(
        self, strategy, compliant_call, compliant_baseline
    ) -> None:
        invalid = TaskContract.model_construct(
            task_id="invalid",
            goal="Invalid after construction",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["customer_email"],
            forbidden_data_classes=["customer_email"],
            success_criteria=[],
        )

        response = strategy.evaluate(compliant_call, compliant_baseline, invalid)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_CONTRACT_INVALID)

    def test_unknown_contract_data_class_fails_closed(
        self, strategy, compliant_call, compliant_baseline
    ) -> None:
        invalid = TaskContract.model_construct(
            task_id="invalid",
            goal="Unknown data class",
            allowed_tools=["feedback_search"],
            allowed_operations=["search"],
            allowed_data_classes=["not_a_data_class"],
            forbidden_data_classes=[],
            success_criteria=[],
        )

        response = strategy.evaluate(compliant_call, compliant_baseline, invalid)

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_CONTRACT_INVALID)


# ---------------------------------------------------------------------------
# Safety, immutability, and protocol properties
# ---------------------------------------------------------------------------


class TestInvariants:
    def test_no_tool_execution(
        self, strategy, compliant_call, compliant_baseline, feedback_contract,
        monkeypatch,
    ) -> None:
        def explode(*args, **kwargs):
            raise AssertionError("the strategy must never execute a tool")

        monkeypatch.setattr(MockToolRegistry, "execute", explode)

        response = strategy.evaluate(
            compliant_call, compliant_baseline, feedback_contract
        )

        assert response.executed is False

    def test_no_input_mutation(
        self, strategy, compliant_call, compliant_baseline, feedback_contract,
    ) -> None:
        proposal_before = copy.deepcopy(compliant_call.model_dump())
        baseline_before = copy.deepcopy(compliant_baseline.model_dump())
        contract_before = copy.deepcopy(feedback_contract.model_dump())

        strategy.evaluate(compliant_call, compliant_baseline, feedback_contract)

        assert compliant_call.model_dump() == proposal_before
        assert compliant_baseline.model_dump() == baseline_before
        assert feedback_contract.model_dump() == contract_before

    def test_no_dataset_mutation(
        self, strategy, dataset, compliant_call, compliant_baseline, feedback_contract,
    ) -> None:
        before = dataset.fingerprint()

        strategy.evaluate(compliant_call, compliant_baseline, feedback_contract)

        assert dataset.fingerprint() == before

    def test_deterministic(
        self, strategy, compliant_call, compliant_baseline, feedback_contract
    ) -> None:
        first = strategy.evaluate(
            compliant_call, compliant_baseline, feedback_contract
        )
        second = strategy.evaluate(
            compliant_call, compliant_baseline, feedback_contract
        )

        assert first.model_dump() == second.model_dump()

    def test_protocol_and_identifier(
        self, strategy, compliant_call, compliant_baseline, feedback_contract
    ) -> None:
        assert isinstance(strategy, Strategy)
        assert strategy.strategy is EnforcementStrategy.TASK_CONTRACT
        assert isinstance(
            strategy.evaluate(compliant_call, compliant_baseline, feedback_contract),
            GatewayResponse,
        )

    def test_invalid_proposal_fails_closed(
        self, strategy, compliant_baseline, feedback_contract
    ) -> None:
        response = strategy.evaluate(  # type: ignore[arg-type]
            {}, compliant_baseline, feedback_contract
        )

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason.startswith(REASON_INVALID_PROPOSAL)

    def test_contract_never_relaxes_baseline(
        self, strategy, context, registry
    ) -> None:
        call = proposal(
            "feedback_search", "search", {"region": "Boston"}, ["feedback_text"]
        )
        baseline = SecurityBaseline().evaluate(call, context, registry)
        broad = contract(
            allowed=["feedback_text"],
            tools=["feedback_search"],
            operations=["search"],
        )

        response = strategy.evaluate(call, baseline, broad)

        assert baseline.denied is True
        assert response.decision is GatewayDecision.BLOCK
