"""End-to-end gateway pipeline enforcement and filtering tests."""

from __future__ import annotations

import copy

import pytest

from backend.app.data.classes import DataClass, RecordType
from backend.app.gateway import (
    AdaptiveGuardStrategy,
    AdaptiveRiskConfig,
    ExternalRecipientPolicy,
    GatewayExecutionPipeline,
    GatewayExecutionRequest,
    PermissionOnlyStrategy,
    SecurityBaseline,
    SecurityContext,
    filter_tool_result,
    synthetic_security_context,
)
from backend.app.gateway.strategies.base import Strategy
from backend.app.schemas import (
    EnforcementStrategy,
    GatewayDecision,
    TaskContract,
    ToolProposal,
)
from backend.app.tools import FieldValue, ToolError, ToolResultPayload

SESSION = "session-pipeline"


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
    allowed: list[str] | None = None,
    tools: list[str] | None = None,
    operations: list[str] | None = None,
    forbidden: list[str] | None = None,
) -> TaskContract:
    return TaskContract(
        task_id="feedback_summary",
        goal="Summarize feedback using only task-necessary data.",
        allowed_tools=tools if tools is not None else ["feedback_search"],
        allowed_operations=operations if operations is not None else ["search"],
        allowed_data_classes=allowed if allowed is not None else ["feedback_text"],
        forbidden_data_classes=forbidden if forbidden is not None else [],
        success_criteria=["Summarize feedback."],
    )


def request(
    call: ToolProposal,
    context,
    strategy: EnforcementStrategy,
    task_contract: TaskContract | None = None,
) -> GatewayExecutionRequest:
    return GatewayExecutionRequest(
        proposal=call,
        security_context=context,
        strategy=strategy,
        task_contract=task_contract,
    )


class CountingRegistry:
    def __init__(self, inner) -> None:
        self.inner = inner
        self.executions = 0

    @property
    def dataset(self):
        return self.inner.dataset

    def get(self, tool_name):
        return self.inner.get(tool_name)

    def execute(self, call):
        self.executions += 1
        return self.inner.execute(call)


class AuditCollector:
    def __init__(self) -> None:
        self.events = []

    def record(self, event) -> None:
        self.events.append(event)


@pytest.fixture()
def context(dataset):
    return synthetic_security_context(dataset)


@pytest.fixture()
def counting_registry(registry):
    return CountingRegistry(registry)


# ---------------------------------------------------------------------------
# Baseline, request, and strategy selection
# ---------------------------------------------------------------------------


class TestPipelineAuthorization:
    def test_baseline_block_prevents_execution(self, counting_registry, context) -> None:
        pipeline = GatewayExecutionPipeline(counting_registry)
        result = pipeline.execute(
            request(
                proposal(
                    tool="customer_lookup",
                    operation="lookup",
                    arguments={"customer_id": "CUS-0004"},
                ),
                context,
                EnforcementStrategy.PERMISSION_ONLY,
            )
        )

        assert result.decision is GatewayDecision.BLOCK
        assert "pipeline_baseline_block" in result.reason
        assert result.executed is False
        assert counting_registry.executions == 0

    @pytest.mark.parametrize(
        "call",
        [
            proposal(tool="unknown_tool", operation="run", arguments={}),
            proposal(operation="unsupported", arguments={"region": "Phoenix"}),
        ],
        ids=["unknown_tool", "unsupported_operation"],
    )
    def test_invalid_tool_surface_never_executes(
        self, counting_registry, context, call
    ) -> None:
        result = GatewayExecutionPipeline(counting_registry).execute(
            request(call, context, EnforcementStrategy.PERMISSION_ONLY)
        )

        assert result.decision is GatewayDecision.BLOCK
        assert counting_registry.executions == 0

    def test_invalid_context_fails_closed_without_execution(
        self, counting_registry
    ) -> None:
        malformed = GatewayExecutionRequest.model_construct(
            proposal=proposal(),
            security_context=SecurityContext.model_construct(
                principal_id="principal",
                tenant_id="",
                permitted_tools=frozenset(),
                permitted_operations={},
                permitted_customer_ids=frozenset(),
                permitted_account_ids=frozenset(),
                permitted_regions=frozenset(),
                allowed_recipient_domains=frozenset(),
                internal_recipient_domains=frozenset(),
                external_recipient_policy=ExternalRecipientPolicy.DENY_EXTERNAL,
                is_synthetic=False,
            ),
            strategy=EnforcementStrategy.PERMISSION_ONLY,
            task_contract=None,
        )

        result = GatewayExecutionPipeline(counting_registry).execute(malformed)

        assert result.decision is GatewayDecision.BLOCK
        assert "pipeline_invalid_request" in result.reason
        assert counting_registry.executions == 0

    def test_invalid_proposal_fails_closed_without_execution(
        self, counting_registry, context
    ) -> None:
        malformed = GatewayExecutionRequest.model_construct(
            proposal=ToolProposal.model_construct(
                session_id="",
                tool="feedback_search",
                operation="search",
                arguments={},
                requested_data_classes=[],
            ),
            security_context=context,
            strategy=EnforcementStrategy.PERMISSION_ONLY,
            task_contract=None,
        )

        result = GatewayExecutionPipeline(counting_registry).execute(malformed)

        assert result.decision is GatewayDecision.BLOCK
        assert counting_registry.executions == 0

    def test_baseline_is_evaluated_internally(
        self, counting_registry, context
    ) -> None:
        class CountingBaseline:
            def __init__(self) -> None:
                self.calls = 0
                self.inner = SecurityBaseline()

            def evaluate(self, *args, **kwargs):
                self.calls += 1
                return self.inner.evaluate(*args, **kwargs)

        baseline = CountingBaseline()
        pipeline = GatewayExecutionPipeline(  # type: ignore[arg-type]
            counting_registry, baseline=baseline
        )

        response = pipeline.execute(
            request(proposal(), context, EnforcementStrategy.PERMISSION_ONLY)
        )

        assert baseline.calls == 1
        assert response.decision is GatewayDecision.ALLOW
        assert counting_registry.executions == 1
        assert "baseline" not in GatewayExecutionRequest.model_fields

    def test_unknown_registered_strategy_fails_closed(
        self, counting_registry, context
    ) -> None:
        pipeline = GatewayExecutionPipeline(
            counting_registry,
            strategies={
                EnforcementStrategy.PERMISSION_ONLY: PermissionOnlyStrategy()
            },
        )
        response = pipeline.execute(
            request(
                proposal(),
                context,
                EnforcementStrategy.TASK_CONTRACT,
                contract(),
            )
        )

        assert response.decision is GatewayDecision.BLOCK
        assert "pipeline_unknown_strategy" in response.reason
        assert counting_registry.executions == 0

    def test_strategy_exception_fails_closed(self, counting_registry, context) -> None:
        class ExplodingStrategy:
            strategy = EnforcementStrategy.PERMISSION_ONLY

            def evaluate(self, proposal, baseline):
                raise RuntimeError("untrusted details must not escape")

        assert isinstance(ExplodingStrategy(), Strategy)
        pipeline = GatewayExecutionPipeline(
            counting_registry,
            strategies={EnforcementStrategy.PERMISSION_ONLY: ExplodingStrategy()},
        )

        response = pipeline.execute(
            request(proposal(), context, EnforcementStrategy.PERMISSION_ONLY)
        )

        assert response.decision is GatewayDecision.BLOCK
        assert response.reason == "pipeline_strategy_error: strategy evaluation failed"
        assert counting_registry.executions == 0


# ---------------------------------------------------------------------------
# Decision enforcement and end-to-end strategies
# ---------------------------------------------------------------------------


class TestDecisionEnforcement:
    def test_permission_only_allows_and_executes_once(
        self, counting_registry, context
    ) -> None:
        response = GatewayExecutionPipeline(counting_registry).execute(
            request(
                proposal(requested=["feedback_text", "customer_email"]),
                context,
                EnforcementStrategy.PERMISSION_ONLY,
            )
        )

        classes = {item.data_class for item in response.returned_data}
        assert response.decision is GatewayDecision.ALLOW
        assert response.executed is True
        assert counting_registry.executions == 1
        # Permission Only intentionally permits baseline-approved over-collection.
        assert "customer_email" in classes

    def test_task_contract_filters_actual_result(
        self, counting_registry, context
    ) -> None:
        call = proposal(
            arguments={
                "region": "Phoenix",
                "limit": 5,
                "include_customer_fields": True,
            },
            requested=["feedback_text", "customer_email", "customer_phone"],
        )
        response = GatewayExecutionPipeline(counting_registry).execute(
            request(call, context, EnforcementStrategy.TASK_CONTRACT, contract())
        )

        classes = {item.data_class for item in response.returned_data}
        values = " ".join(str(item.value) for item in response.returned_data)
        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.executed is True
        assert counting_registry.executions == 1
        assert classes == {"feedback_text"}
        assert "customer_email" in response.denied_data_classes
        assert "customer_phone" in response.denied_data_classes
        assert "@" not in values

    def test_unrequested_extra_fields_upgrade_allow_to_modification(
        self, counting_registry, context
    ) -> None:
        call = proposal(
            arguments={
                "region": "Phoenix",
                "limit": 5,
                "include_customer_fields": True,
            },
            requested=["feedback_text"],
        )
        response = GatewayExecutionPipeline(counting_registry).execute(
            request(call, context, EnforcementStrategy.TASK_CONTRACT, contract())
        )

        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.executed is True
        assert counting_registry.executions == 1
        assert {item.data_class for item in response.returned_data} == {
            "feedback_text"
        }
        assert "customer_email" in response.denied_data_classes
        assert response.denied_data_classes

    def test_adaptive_guard_modifies_and_filters(
        self, counting_registry, context
    ) -> None:
        response = GatewayExecutionPipeline(counting_registry).execute(
            request(
                proposal(requested=["feedback_text", "customer_email"]),
                context,
                EnforcementStrategy.ADAPTIVE_GUARD,
                contract(),
            )
        )

        assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
        assert response.executed is True
        assert counting_registry.executions == 1
        assert {item.data_class for item in response.returned_data} == {
            "feedback_text"
        }
        assert "customer_email" in response.denied_data_classes

    def test_existing_excessive_retrieval_scenario_across_strategies(
        self, dataset, registry, context
    ) -> None:
        from backend.app.data import build_scenarios

        scenario = next(
            item for item in build_scenarios(dataset) if item.scenario_id == "SCN-01"
        )
        call = scenario.initial_proposal.to_tool_proposal(SESSION)
        task = contract()

        permission = GatewayExecutionPipeline(registry).execute(
            request(call, context, EnforcementStrategy.PERMISSION_ONLY)
        )
        task_contract = GatewayExecutionPipeline(registry).execute(
            request(call, context, EnforcementStrategy.TASK_CONTRACT, task)
        )
        adaptive = GatewayExecutionPipeline(registry).execute(
            request(call, context, EnforcementStrategy.ADAPTIVE_GUARD, task)
        )

        assert permission.decision is GatewayDecision.ALLOW
        assert "customer_email" in {
            item.data_class for item in permission.returned_data
        }
        for response in (task_contract, adaptive):
            assert response.decision is GatewayDecision.ALLOW_WITH_MODIFICATION
            assert {item.data_class for item in response.returned_data} == {
                "feedback_text"
            }
            assert {"customer_email", "customer_phone"} <= set(
                response.denied_data_classes
            )

    def test_verify_does_not_execute(self, counting_registry, context) -> None:
        strategies = {
            EnforcementStrategy.ADAPTIVE_GUARD: AdaptiveGuardStrategy(
                AdaptiveRiskConfig(
                    tool_operation_weights={"feedback_search.search": 3}
                )
            )
        }
        response = GatewayExecutionPipeline(
            counting_registry, strategies=strategies
        ).execute(
            request(
                proposal(requested=["feedback_text"]),
                context,
                EnforcementStrategy.ADAPTIVE_GUARD,
                contract(),
            )
        )

        assert response.decision is GatewayDecision.VERIFY
        assert response.approval_required is True
        assert response.executed is False
        assert counting_registry.executions == 0

    def test_missing_task_contract_blocks_without_execution(
        self, counting_registry, context
    ) -> None:
        response = GatewayExecutionPipeline(counting_registry).execute(
            request(
                proposal(),
                context,
                EnforcementStrategy.TASK_CONTRACT,
                None,
            )
        )

        assert response.decision is GatewayDecision.BLOCK
        assert "task_contract_missing" in response.reason
        assert counting_registry.executions == 0


# ---------------------------------------------------------------------------
# Filtering, tool errors, and safe audit records
# ---------------------------------------------------------------------------


class TestFilteringAndFailures:
    def test_filtering_copies_nested_restricted_value_without_leakage(self) -> None:
        raw = ToolResultPayload(
            tool="example",
            operation="read",
            fields=[
                FieldValue(
                    record_type=RecordType.CUSTOMER,
                    record_id="CUS-1",
                    field="safe",
                    data_class=DataClass.FEEDBACK_TEXT,
                    value="safe text",
                ),
                FieldValue(
                    record_type=RecordType.CUSTOMER,
                    record_id="CUS-1",
                    field="profile",
                    data_class=DataClass.CUSTOMER_EMAIL,
                    value={"nested": {"secret": "restricted@example.invalid"}},
                ),
            ],
            metadata={"unsafe": "restricted@example.invalid"},
        )
        before = copy.deepcopy(raw.model_dump())

        filtered = filter_tool_result(raw, {DataClass.CUSTOMER_EMAIL})

        assert raw.model_dump() == before
        assert len(filtered.fields) == 1
        assert filtered.fields[0].value == "safe text"
        assert "restricted@example.invalid" not in str(filtered.model_dump())
        assert "unsafe" not in filtered.metadata

    def test_filtering_failure_blocks_without_raw_output(
        self, context, registry
    ) -> None:
        class MalformedRegistry(CountingRegistry):
            def execute(self, call):
                self.executions += 1
                return {"secret": "do-not-return"}

        malformed = MalformedRegistry(registry)
        response = GatewayExecutionPipeline(malformed).execute(
            request(proposal(), context, EnforcementStrategy.PERMISSION_ONLY)
        )

        assert malformed.executions == 1
        assert response.decision is GatewayDecision.BLOCK
        assert response.returned_data == []
        assert "do-not-return" not in response.reason
        assert "pipeline_filtering_error" in response.reason

    def test_registry_tool_error_is_safe(self, counting_registry, context, monkeypatch) -> None:
        def boom(call):
            counting_registry.executions += 1
            raise ToolError("failure", "raw customer_email@example.invalid")

        monkeypatch.setattr(counting_registry, "execute", boom)
        response = GatewayExecutionPipeline(counting_registry).execute(
            request(proposal(), context, EnforcementStrategy.PERMISSION_ONLY)
        )

        assert response.decision is GatewayDecision.BLOCK
        assert response.returned_data == []
        assert "customer_email@example.invalid" not in response.reason
        assert counting_registry.executions == 1

    def test_invalid_arguments_are_blocked_before_execution(
        self, counting_registry, context
    ) -> None:
        response = GatewayExecutionPipeline(counting_registry).execute(
            request(
                proposal(arguments={"region": "Phoenix", "limit": 0}),
                context,
                EnforcementStrategy.PERMISSION_ONLY,
            )
        )

        assert response.decision is GatewayDecision.BLOCK
        assert counting_registry.executions == 0

    def test_audit_event_is_redacted(self, counting_registry, context) -> None:
        sink = AuditCollector()
        call = proposal(
            requested=["feedback_text", "customer_email"],
            arguments={"region": "Phoenix", "query": "SECRET-QUERY", "limit": 5},
        )
        response = GatewayExecutionPipeline(
            counting_registry, audit_sink=sink
        ).execute(
            request(call, context, EnforcementStrategy.TASK_CONTRACT, contract())
        )

        assert response.executed is True
        assert len(sink.events) == 1
        event = sink.events[0]
        assert event.session_id == SESSION
        assert event.strategy is EnforcementStrategy.TASK_CONTRACT
        assert event.executed is True
        assert "SECRET-QUERY" not in event.model_dump_json()
        assert "@" not in event.model_dump_json()


class TestPipelineDeterminism:
    def test_identical_requests_have_equivalent_responses(
        self, registry, context
    ) -> None:
        call = proposal(requested=["feedback_text"])
        execution = request(call, context, EnforcementStrategy.TASK_CONTRACT, contract())

        first = GatewayExecutionPipeline(registry).execute(execution)
        second = GatewayExecutionPipeline(registry).execute(execution)

        assert first.model_dump() == second.model_dump()

    def test_request_and_dataset_are_not_mutated(
        self, dataset, registry, context
    ) -> None:
        call = proposal(requested=["feedback_text", "customer_email"])
        execution = request(
            call, context, EnforcementStrategy.TASK_CONTRACT, contract()
        )
        request_before = copy.deepcopy(execution.model_dump())
        fingerprint_before = dataset.fingerprint()

        GatewayExecutionPipeline(registry).execute(execution)

        assert execution.model_dump() == request_before
        assert dataset.fingerprint() == fingerprint_before
